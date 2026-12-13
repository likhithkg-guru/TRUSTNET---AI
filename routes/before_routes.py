from flask import Blueprint, current_app, jsonify, render_template, request

from database.db import db
from database.models import audit
from modules import qr_scanner, risk_analyzer as risk, gemini_client
from modules.intel_sources import check_url_reputation, source_catalog
from modules.identifier_extractor import extract_identifiers
from modules.message_analyzer import analyze_message
from modules.url_analyzer import analyze_url
from .helpers import sid, json_body

bp = Blueprint("before", __name__)


def _bad(msg, code=400):
    return jsonify(ok=False, error=msg), code


def _log(action):
    audit(action)  # never store the checked value
    db.session.commit()


@bp.get("/before-fraud")
def before_fraud():
    return render_template("before_fraud.html", page="before")


@bp.post("/api/check-upi")
def check_upi():
    raw = str(json_body().get("upi_id", "")).strip()
    if not raw:
        return _bad("Please enter a UPI ID.")
    try:
        result = risk.assess("upi", raw, sid())
    except ValueError as e:
        return _bad(str(e))
    _log("check_upi")
    return jsonify(ok=True, assessment=result)


@bp.post("/api/check-phone")
def check_phone():
    raw = str(json_body().get("phone", "")).strip()
    if not raw:
        return _bad("Please enter a phone number.")
    try:
        result = risk.assess("phone", raw, sid())
    except ValueError as e:
        return _bad(str(e))
    result["limitations"].append("Phone numbers can be reassigned. A report does not mean the current subscriber is responsible.")
    _log("check_phone")
    return jsonify(ok=True, assessment=result)


@bp.post("/api/check-url")
def check_url():
    raw = str(json_body().get("url", "")).strip()
    if not raw:
        return _bad("Please enter a URL.")
    try:
        ua = analyze_url(raw)
        result = risk.assess("url", raw, sid(), indicators=ua["indicators"])
    except ValueError as e:
        return _bad(str(e))
    result["limitations"].append("The URL was analysed as text only. It was never opened, fetched or executed.")
    rep = check_url_reputation(raw, current_app.config)
    result["external_reputation"] = rep   # separate provenance: never merged into the local score
    _log("check_url")
    return jsonify(ok=True, assessment=result)


@bp.post("/api/analyze-message")
def analyze_msg():
    text = str(json_body().get("message", ""))
    try:
        res = analyze_message(text)
    except ValueError as e:
        return _bad(str(e))
    hist = []
    for t in ("upi", "phone", "url"):
        for v in res["identifiers"][t][:5]:
            try:
                a = risk.assess(t, v, sid())
            except ValueError:
                continue
            hist.append({"type_label": a["type_label"], "value": a["normalized"], "score": a["score"],
                         "band": a["band"], "match_count": a["match_count"],
                         "matches": [m["reference"] for m in a["matches"]]})
    top_hist = max([h["score"] for h in hist], default=0)
    score = min(100, res["rule_score"] + round(top_hist * 0.5))
    reasons = [f"{f['name']}: {f['explanation']}" for f in res["findings"]]
    if top_hist:
        reasons.append("An identifier in the message matches stored reports (half of its history score is added).")
    band = risk.band_for(score)
    _log("analyze_message")
    return jsonify(ok=True, assessment={
        "type": "message", "type_label": "Message", "input": text[:300], "normalized": None,
        "score": score, "band": band, "reasons": reasons or ["No suspicious patterns detected by the rule set."],
        "findings": res["findings"], "identifiers_found": hist, "match_count": sum(h["match_count"] for h in hist),
        "matches": [], "related_identifiers": [], "sources": [],
        "limitations": ["Rule-based text analysis: scammers can use wording these rules do not cover, and genuine "
                        "messages can trigger rules. Links in the message were not opened."] + risk.LIMITATIONS[:1],
        "recommendations": risk._recommendations(band, "message"),
        "no_match_message": None if hist and top_hist else
        "No matching reports found in the available sources checked for identifiers in this message. "
        "This does not guarantee that the message is safe."})


@bp.post("/api/scan-qr")
def scan_qr():
    f = request.files.get("file")
    if not f or not f.filename:
        return _bad("Please choose a QR image to upload.")
    ext = f.filename.rsplit(".", 1)[-1].lower() if "." in f.filename else ""
    if ext not in current_app.config["ALLOWED_QR_EXT"]:
        return _bad("Unsupported file type. Upload a PNG, JPG, BMP or WEBP image.")
    limit = current_app.config["MAX_QR_IMAGE_BYTES"]
    data = f.read(limit + 1)
    if len(data) > limit:
        return _bad(f"Image is larger than {limit // (1024 * 1024)} MB.", 413)
    try:
        payload = qr_scanner.decode_qr_bytes(data)
    except qr_scanner.QRError as e:
        return _bad(str(e), 422)
    parsed = qr_scanner.parse_payload(payload)
    assessment = None
    notes = list(parsed["warnings"])
    if parsed["upi_id"]:
        try:
            assessment = risk.assess("upi", parsed["upi_id"], sid())
        except ValueError:
            notes.append("The payee UPI ID in this QR is not in a valid format.")
    elif parsed["kind"] == "url":
        try:
            ua = analyze_url(parsed["raw"])
            assessment = risk.assess("url", parsed["raw"], sid(), indicators=ua["indicators"])
        except ValueError:
            notes.append("The link in this QR could not be analysed (malformed).")
    ids = extract_identifiers(parsed["raw"]) if parsed["kind"] == "text" else {}
    reputation = None
    if parsed["kind"] == "url":
        reputation = check_url_reputation(parsed["raw"], current_app.config)
    _log("scan_qr")
    return jsonify(ok=True, qr={"kind": parsed["kind"], "raw_payload": parsed["raw"], "fields": parsed["fields"],
                                "notes": notes, "text_identifiers": ids,
                                "disclaimer": "Decoding a QR code does not prove the recipient is safe or fraudulent. "
                                              "Nothing was opened or paid."},
                   assessment=assessment, external_reputation=reputation)


@bp.post("/api/ai/explain")
def ai_explain():
    """Optional Gemini explanation of a message. Only runs when the user presses the button; the text is redacted."""
    from modules.identifier_extractor import redact_secrets
    text = str(json_body().get("message", "")).strip()
    try:
        res = analyze_message(text)
    except ValueError as e:
        return _bad(str(e))
    local = ("Rule-based explanation: " + "; ".join(f"{f['name']} ({f['explanation']})" for f in res["findings"])
             if res["findings"] else "Rule-based explanation: no known scam patterns were matched by the rule set.")
    g = gemini_client.generate(gemini_client.build_message_prompt(redact_secrets(text), res["findings"]),
                               current_app.config)
    _log("ai_summary")
    return jsonify(ok=True, local_explanation={"label": "Rule-based finding", "text": local},
                   ai={"label": "AI-generated interpretation (Gemini). Not verified; may be wrong.",
                       "available": gemini_client.available(current_app.config), **g})
