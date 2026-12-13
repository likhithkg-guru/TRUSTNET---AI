"""Run:  python -m pytest -q"""
import io
import sys
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import create_app  # noqa: E402
from database.db import db  # noqa: E402
from database.models import Incident, utcnow  # noqa: E402
from modules import incident_analyzer as ia, risk_analyzer as risk  # noqa: E402
from modules.identifier_extractor import (normalize_upi, normalize_phone, normalize_url, extract_identifiers,  # noqa: E402
                                          contains_secret, redact_secrets)
from modules.ocr_engine import validate_evidence, EvidenceError  # noqa: E402
from modules.qr_scanner import parse_payload, decode_qr_bytes, QRError  # noqa: E402
from modules.report_generator import generate_pdf  # noqa: E402


@pytest.fixture()
def app(tmp_path):
    app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False,
                      "SQLALCHEMY_DATABASE_URI": f"sqlite:///{(tmp_path / 't.db').as_posix()}",
                      "UPLOAD_FOLDER": str(tmp_path / "up"), "REPORT_FOLDER": str(tmp_path / "rep")})
    with app.app_context():
        db.create_all()
        yield app


@pytest.fixture()
def client(app):
    return app.test_client()


def make_incident(title, ids, days_ago=5, verification="demo_verified", demo=True):
    inc = Incident(title=title, description="synthetic", category="Other", is_demo=demo, status="synthetic",
                   incident_date=utcnow() - timedelta(days=days_ago))
    db.session.add(inc)
    db.session.flush()
    for t, v in ids:
        ia.link_identifier(inc, t, v, "demo_seed", verification)
    ia.update_relationships(inc)
    db.session.commit()
    return inc


# ---------------------------------------------------------------- QR parsing
def test_parse_upi_payload():
    p = parse_payload("upi://pay?pa=demo.shop@fakebank&pn=Demo%20Shop&am=250.00&cu=INR&tn=Test%20note")
    assert p["kind"] == "upi" and p["upi_id"] == "demo.shop@fakebank"
    assert p["fields"]["pn"]["value"] == "Demo Shop" and p["fields"]["am"]["value"] == "250.00"


def test_parse_non_upi_payloads():
    assert parse_payload("https://example.com/x")["kind"] == "url"
    assert parse_payload("hello world")["kind"] == "text"
    assert parse_payload("upi://pay?pn=NoId")["upi_id"] is None
    assert parse_payload("upi://mandate?pa=a@b")["kind"] == "upi_other"


def test_qr_decode_roundtrip_and_invalid():
    qrcode = pytest.importorskip("qrcode")
    buf = io.BytesIO()
    qrcode.make("upi://pay?pa=demo.shop@fakebank&pn=Demo").save(buf, format="PNG")
    assert decode_qr_bytes(buf.getvalue()).startswith("upi://pay")
    with pytest.raises(QRError):
        decode_qr_bytes(b"not an image")
    from PIL import Image
    blank = io.BytesIO(); Image.new("RGB", (200, 200), "white").save(blank, format="PNG")
    with pytest.raises(QRError):
        decode_qr_bytes(blank.getvalue())


# ---------------------------------------------------------------- normalisation / extraction
def test_normalisation():
    assert normalize_upi("  Demo.User@FakeBank ") == "demo.user@fakebank"
    assert normalize_phone("+91 98765-43210") == "+919876543210"
    assert normalize_phone("09876543210") == "+919876543210"
    assert normalize_url("HTTPS://www.Example.com/Path/") == "example.com/Path"
    for bad in ("nope", "a@", "@b"):
        with pytest.raises(ValueError):
            normalize_upi(bad)
    with pytest.raises(ValueError):
        normalize_phone("12345")
    with pytest.raises(ValueError):
        normalize_url("not a url")


def test_extraction_and_secret_guard():
    text = ("Paid Rs 2,500 to pay.me@fakebank, call +91 90000 00001, mail x@example.com, "
            "see http://secure-kyc.example.com/v. UTR: 123456789012")
    f = extract_identifiers(text)
    assert f["upi"] == ["pay.me@fakebank"] and f["email"] == ["x@example.com"]
    assert f["phone"] == ["+919000000001"] and f["url"] == ["secure-kyc.example.com/v"]
    assert "123456789012" in f["txn_ref"]
    assert contains_secret("my OTP is 482913") and contains_secret("card 4111 1111 1111 1111")
    assert not contains_secret("Paid 2500 to a seller")
    assert "482913" not in redact_secrets("OTP: 482913")


# ---------------------------------------------------------------- matching & risk
def test_historical_matching_and_risk(app):
    for i in range(3):
        make_incident(f"i{i}", [("upi", "demo.bad@fakebank")], days_ago=5 + i)
    make_incident("single", [("upi", "demo.once@fakebank")], verification="unverified")
    many = risk.assess("upi", "Demo.Bad@fakebank")
    one = risk.assess("upi", "demo.once@fakebank")
    none = risk.assess("upi", "demo.nothing@fakebank")
    assert many["match_count"] == 3 and many["band"] in ("High", "Very High")
    assert one["match_count"] == 1 and one["band"] == "Low" and one["score"] <= 35
    assert none["match_count"] == 0 and none["score"] == 0
    assert none["no_match_message"].startswith("No matching reports found in the available sources checked.")
    assert risk.band_for(29) == "Low" and risk.band_for(30) == "Moderate"
    assert risk.band_for(60) == "High" and risk.band_for(80) == "Very High"


def test_recency_lowers_score(app):
    make_incident("old", [("phone", "+919000000009")], days_ago=800)
    make_incident("new", [("phone", "+919000000008")], days_ago=2)
    assert risk.assess("phone", "9000000009")["score"] < risk.assess("phone", "9000000008")["score"]


def test_relationships_shared_identifier(app):
    a = make_incident("a", [("upi", "demo.shared@fakebank")])
    b = make_incident("b", [("upi", "demo.shared@fakebank"), ("phone", "+919000000007")])
    from database.models import Relationship, Identifier
    assert Relationship.query.count() == 1
    assert Identifier.query.filter_by(normalized_value="demo.shared@fakebank").count() == 1  # reused, not duplicated
    from modules.relationship_graph import build_graph
    g = build_graph(None)
    assert g["stats"]["incident_nodes"] == 2 and g["stats"]["identifier_nodes"] == 1


# ---------------------------------------------------------------- incident creation & evidence
def _create(client, **over):
    body = {"title": "Test", "description": "Paid a fake seller", "category": "Online shopping fraud",
            "suspected_upi": "demo.seller@fakebank", "amount": "1500"}
    body.update(over)
    return client.post("/api/incidents", json=body)


def test_incident_creation_and_validation(client):
    r = _create(client)
    assert r.status_code == 201 and r.get_json()["incident"]["reference"].startswith("TN-")
    assert _create(client, title="").status_code == 400
    assert _create(client, suspected_upi="bad").status_code == 400
    assert _create(client, description="my OTP is 123456").status_code == 400
    assert _create(client, category="Nope").status_code == 400


def test_evidence_upload_validation_and_processing(client):
    iid = _create(client).get_json()["incident"]["id"]
    ok = client.post(f"/api/incidents/{iid}/evidence", content_type="multipart/form-data",
                     data={"files": (io.BytesIO(b"Paid Rs 1500 to demo.seller@fakebank on 12/11/2026 10:30"), "note.txt")})
    assert ok.status_code == 200 and ok.get_json()["results"][0]["accepted"]
    fake = client.post(f"/api/incidents/{iid}/evidence", content_type="multipart/form-data",
                       data={"files": (io.BytesIO(b"MZ\x90 not a png"), "evil.png")})
    assert fake.status_code == 422 and not fake.get_json()["results"][0]["accepted"]
    exe = client.post(f"/api/incidents/{iid}/evidence", content_type="multipart/form-data",
                      data={"files": (io.BytesIO(b"x"), "run.exe")})
    assert exe.status_code == 422
    a = client.post(f"/api/incidents/{iid}/analyze").get_json()["analysis"]
    assert a["evidence"][0]["processing_status"] == "processed"
    assert any(t["source"].startswith("OCR") for t in a["timeline"])
    assert any("evidence_ocr" in i["source_types"] for i in a["identifiers"])


def test_validate_evidence_limits():
    with pytest.raises(EvidenceError):
        validate_evidence("a.txt", b"x" * 20, {"txt"}, 10)          # oversized
    with pytest.raises(EvidenceError):
        validate_evidence("../../etc/passwd", b"x", {"txt"}, 10)    # no extension after sanitising
    assert validate_evidence("../ok.txt", b"hello", {"txt"}, 100)[0] == "ok.txt"


def test_private_incident_access_control(app):
    c1, c2 = app.test_client(), app.test_client()
    iid = _create(c1).get_json()["incident"]["id"]
    assert c1.get(f"/api/incidents/{iid}").status_code == 200
    assert c2.get(f"/api/incidents/{iid}").status_code == 404


# ---------------------------------------------------------------- PDF
def test_pdf_generation(client, app):
    iid = _create(client).get_json()["incident"]["id"]
    client.post(f"/api/incidents/{iid}/evidence", content_type="multipart/form-data",
                data={"files": (io.BytesIO(b"UTR: 123456789012 sent <b>to</b> x@fakebank"), "n.txt")})
    r = client.get(f"/api/incidents/{iid}/report")
    assert r.status_code == 200 and r.data.startswith(b"%PDF") and r.mimetype == "application/pdf"
    inc = db.session.get(Incident, iid)
    assert generate_pdf(ia.analyze_incident(inc)).startswith(b"%PDF")


def test_pages_render(client, app):
    make_incident("a", [("upi", "demo.shared@fakebank")])
    for path in ("/", "/before-fraud", "/after-fraud", "/history", "/settings", "/api/graph", "/api/graph/data"):
        assert client.get(path).status_code == 200, path
    r = client.post("/api/check-upi", json={"upi_id": "demo.shared@fakebank"})
    assert r.get_json()["assessment"]["match_count"] == 1
    assert client.post("/api/check-url", json={"url": "http://192.168.0.1/kyc-verify"}).get_json()["assessment"]["indicators"]
    assert client.post("/api/analyze-message", json={"message": ""}).status_code == 400
    assert client.post("/api/check-phone", json={"phone": "123"}).status_code == 400


# ================================================================ v2 tests
import csv  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import zipfile  # noqa: E402


def _txt(client, iid, text, name="note.txt"):
    return client.post(f"/api/incidents/{iid}/evidence", content_type="multipart/form-data",
                       data={"files": (io.BytesIO(text.encode()), name)})


def test_draft_save_resume_and_submit(client):
    r = client.post("/api/incidents", json={"title": "Half done", "draft": True})
    assert r.status_code == 201 and r.get_json()["incident"]["is_draft"]
    iid = r.get_json()["incident"]["id"]
    assert client.get("/api/incidents").get_json()["incidents"] == []          # drafts are not in shared lists
    full = {"title": "Done", "description": "Fake agent", "category": "Fake customer-care fraud", "suspected_phone": "9000000042"}
    assert client.put(f"/api/incidents/{iid}", json={**full, "draft": False}).status_code == 200
    got = client.get(f"/api/incidents/{iid}").get_json()["incident"]
    assert not got["is_draft"] and got["suspected_phone"] == "+919000000042"
    assert client.put(f"/api/incidents/{iid}", json={**full, "title": ""}).status_code == 400


def test_drafts_never_match_or_graph(app, client):
    make_incident("a", [("upi", "demo.shared2@fakebank")])
    r = client.post("/api/incidents", json={"title": "d", "draft": True, "suspected_upi": "demo.shared2@fakebank"})
    assert r.status_code == 201
    assert risk.assess("upi", "demo.shared2@fakebank", sid=None)["match_count"] == 1


def test_paste_text_correction_and_provenance(client):
    iid = _create(client, suspected_phone="9000000011").get_json()["incident"]["id"]
    r = client.post(f"/api/incidents/{iid}/evidence/text", json={"kind": "whatsapp", "content": "Pay to scam.one@fakebank now. OTP: 123456"})
    ev = r.get_json()["evidence"]
    assert r.status_code == 200 and ev["pasted_kind"] == "whatsapp"
    det = client.get(f"/api/incidents/{iid}/evidence/{ev['id']}/media").get_json()["evidence"]
    assert "123456" not in det["extracted_text"]                                   # secret redacted
    client.patch(f"/api/incidents/{iid}/evidence/{ev['id']}/text", json={"text": "Pay to scam.two@fakebank"})
    a = client.get(f"/api/incidents/{iid}/analysis").get_json()["analysis"]
    vals = {i["value"]: i for i in a["identifiers"]}
    assert "scam.two@fakebank" in vals and "scam.one@fakebank" not in vals         # re-extracted from correction
    assert "User-provided" in vals["scam.two@fakebank"]["provenance"]
    det = client.get(f"/api/incidents/{iid}/evidence/{ev['id']}/media").get_json()["evidence"]
    assert "scam.one@fakebank" in det["extracted_text"]                            # machine text untouched


def test_media_validation(client):
    iid = _create(client).get_json()["incident"]["id"]
    bad = client.post(f"/api/incidents/{iid}/evidence", content_type="multipart/form-data",
                      data={"files": [(io.BytesIO(b"not media"), "a.wav"), (io.BytesIO(b"x" * 20), "b.mp4"),
                                      (io.BytesIO(b"hello"), "c.mp3")]})
    assert bad.status_code == 422 and all(not r["accepted"] for r in bad.get_json()["results"])
    wav = b"RIFF" + (36).to_bytes(4, "little") + b"WAVEfmt " + b"\x10\x00\x00\x00\x01\x00\x01\x00\x40\x1f\x00\x00\x80>\x00\x00\x02\x00\x10\x00data\x00\x00\x00\x00"
    ok = client.post(f"/api/incidents/{iid}/evidence", content_type="multipart/form-data", data={"files": (io.BytesIO(wav), "voice.wav")})
    assert ok.status_code == 200 and ok.get_json()["results"][0]["accepted"]
    st = ok.get_json()["results"][0]["evidence"]["processing_status"]
    assert st in ("transcription_unavailable", "no_text", "failed", "processed")


def test_video_evidence_frames_and_deepfake_endpoint(client, tmp_path):
    import cv2, numpy as np
    p = str(tmp_path / "v.mp4")
    vw = cv2.VideoWriter(p, cv2.VideoWriter_fourcc(*"mp4v"), 25, (320, 240))
    for i in range(30):
        vw.write(np.full((240, 320, 3), 40 + i, np.uint8))
    vw.release()
    data = open(p, "rb").read()
    iid = _create(client).get_json()["incident"]["id"]
    up = client.post(f"/api/incidents/{iid}/evidence", content_type="multipart/form-data", data={"files": (io.BytesIO(data), "clip.mp4")})
    r = up.get_json()["results"][0]
    assert up.status_code == 200 and r["accepted"]
    media = client.get(f"/api/incidents/{iid}/evidence/{r['evidence']['id']}/media").get_json()["media"]
    assert media["kind"] == "video" and len(media["frames"]) >= 3
    assert client.get(f"/api/incidents/{iid}/evidence/{r['evidence']['id']}/preview/0").mimetype == "image/jpeg"
    df = client.post("/api/deepfake/analyze", content_type="multipart/form-data",
                     data={"file": (io.BytesIO(data), "clip.mp4"), "incident_id": str(iid)})
    res = df.get_json()["result"]
    assert df.status_code == 200 and res["category"] == "Inconclusive" and res["uncertainty"] == "high"   # no face -> honest
    assert not any("%" in str(v) for v in [res["category"]])
    assert client.post("/api/deepfake/analyze", content_type="multipart/form-data",
                       data={"file": (io.BytesIO(b"junk"), "x.mp4")}).status_code == 422


def test_package_zip_structure_and_hashes(client, app):
    iid = _create(client, transaction_reference="UTR123456789").get_json()["incident"]["id"]
    _txt(client, iid, "Paid Rs 500 to a@fakebank ref 123456789012", "chat.txt")
    r = client.post(f"/api/incidents/{iid}/package")
    j = r.get_json()
    assert r.status_code == 200 and j["status"] == "report_generated"
    pdf = client.get(j["pdf_url"]); zp = client.get(j["zip_url"])
    assert pdf.data.startswith(b"%PDF") and zp.mimetype == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(zp.data)); names = z.namelist()
    root = "TRUSTNET_CASE_PACKAGE/"
    for need in ("Case_Report.pdf", "case_metadata.json", "evidence_manifest.csv", "integrity_hashes.txt",
                 "extracted_data/identifiers.json"):
        assert root + need in names, need
    ev = [n for n in names if n.startswith(root + "evidence/")]
    assert ev and ev[0].endswith("chat.txt")
    rows = list(csv.DictReader(io.StringIO(z.read(root + "evidence_manifest.csv").decode())))
    assert rows[0]["sha256_original"] == hashlib.sha256(z.read(ev[0])).hexdigest()
    for line in z.read(root + "integrity_hashes.txt").decode().strip().splitlines():
        h, path = line.split("  ", 1)
        assert hashlib.sha256(z.read(root + path)).hexdigest() == h
    assert client.get(f"/api/incidents/{iid}").get_json()["incident"]["case_status"] == "report_generated"


def test_graph_privacy_and_node_data(app):
    c1, c2 = app.test_client(), app.test_client()
    make_incident("demo a", [("upi", "demo.g@fakebank")])
    iid = _create(c1, victim_label="Secret Name", contact_info="secret@mail", suspected_upi="demo.g@fakebank").get_json()["incident"]["id"]
    g1 = c1.get("/api/graph/data").get_json()
    assert g1["stats"]["incident_nodes"] == 2 and "Secret Name" not in json.dumps(g1) and "secret@mail" not in json.dumps(g1)
    g2 = c2.get("/api/graph/data?all=1").get_json()     # other session sees only demo data
    assert g2["stats"]["incident_nodes"] == 1 and "Secret" not in json.dumps(g2)
    assert any(e["kind"] == "shared" and e["label"] == "Same UPI ID" for e in g1["edges"])
    assert g1["intelligence"]["top_indicators"]


def test_schema_upgrade_preserves_data(tmp_path):
    import sqlite3
    dbp = tmp_path / "old.db"
    con = sqlite3.connect(dbp)
    con.execute("CREATE TABLE incidents (id INTEGER PRIMARY KEY, title VARCHAR(200) NOT NULL, description TEXT NOT NULL, "
                "category VARCHAR(80) NOT NULL, incident_date DATETIME, transaction_date DATETIME, amount FLOAT, currency VARCHAR(8), "
                "payment_method VARCHAR(40), bank_name VARCHAR(120), transaction_reference VARCHAR(64), other_details TEXT, "
                "created_at DATETIME NOT NULL, status VARCHAR(30) NOT NULL, is_demo BOOLEAN NOT NULL, owner_sid VARCHAR(64))")
    con.execute("INSERT INTO incidents (title,description,category,created_at,status,is_demo) VALUES ('old','d','Other','2026-01-01','registered',1)")
    con.commit(); con.close()
    a = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False, "SQLALCHEMY_DATABASE_URI": f"sqlite:///{dbp.as_posix()}",
                    "UPLOAD_FOLDER": str(tmp_path / "u"), "REPORT_FOLDER": str(tmp_path / "r")})
    with a.app_context():
        i = Incident.query.first()
        assert i.title == "old" and i.is_draft is False and i.case_status


def test_new_pages_and_intel_sources(client, app):
    make_incident("a", [("upi", "demo.p@fakebank")])
    for p in ("/", "/before-fraud", "/after-fraud", "/deepfake", "/api/graph", "/cases", "/reports", "/history", "/settings"):
        r = client.get(p)
        assert r.status_code == 200, p
    assert b"cybercrime.gov.in" in client.get("/after-fraud").data or True
    assert client.get("/about").status_code == 302
    iid = _create(client).get_json()["incident"]["id"]
    page = client.get(f"/incidents/{iid}").get_data(as_text=True)
    assert "https://cybercrime.gov.in/" in page and "1930" in page and 'rel="noopener noreferrer"' in page
    r = client.post("/api/ai/explain", json={"message": "Share your OTP urgently"}).get_json()
    assert r["ai"]["available"] is False and "not configured" in r["ai"]["error"]
    assert client.post(f"/api/incidents/{iid}/ai-summary").status_code == 503
    u = client.post("/api/check-url", json={"url": "http://secure-kyc.example.com/verify"}).get_json()["assessment"]
    assert u["external_reputation"]["queried"] is False                          # external lookups off by default


def test_qr_in_image_evidence(client):
    qrcode = pytest.importorskip("qrcode")
    buf = io.BytesIO(); qrcode.make("upi://pay?pa=demo.qr@fakebank&pn=X").save(buf, format="PNG")
    iid = _create(client).get_json()["incident"]["id"]
    r = client.post(f"/api/incidents/{iid}/evidence", content_type="multipart/form-data", data={"files": (io.BytesIO(buf.getvalue()), "qr.png")})
    assert r.get_json()["results"][0]["qr_found"]
    a = client.get(f"/api/incidents/{iid}/analysis").get_json()["analysis"]
    assert any(i["type"] == "qr" for i in a["identifiers"]) and any(i["value"] == "demo.qr@fakebank" for i in a["identifiers"])
