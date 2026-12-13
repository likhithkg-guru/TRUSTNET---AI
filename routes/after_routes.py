import io
import json
import os
from datetime import datetime, timedelta

from flask import (Blueprint, abort, current_app, jsonify, render_template, request, send_file,
                   send_from_directory)

from database.db import db
from database.models import (Incident, Evidence, AnalysisResult, CaseNote, CasePackage, IncidentIdentifier, audit,
                             utcnow)
from modules import incident_analyzer as ia, risk_analyzer as risk, gemini_client
from modules.identifier_extractor import contains_secret, normalize, redact_secrets
from modules.media_processor import find_ffmpeg, whisper_available
from modules.ocr_engine import (EvidenceError, validate_evidence, store_file, process_file, tesseract_status)
from modules.package_builder import build_package, sha256_bytes, sha256_file
from modules.relationship_graph import case_graph_summary
from modules.report_generator import generate_pdf
from .helpers import sid, get_incident_or_404, json_body

bp = Blueprint("after", __name__)

CATEGORIES = ["UPI fraud", "Phishing", "Fake customer-care fraud", "Digital arrest scam", "Investment fraud",
              "Job fraud", "Online shopping fraud", "Loan fraud", "QR code fraud", "Impersonation fraud",
              "Social engineering", "Other financial fraud"]
PAYMENT_METHODS = ["UPI", "Debit card", "Credit card", "Net banking", "Wallet", "Cash / other", "Not applicable"]
PASTE_KINDS = {"whatsapp": "WhatsApp conversation", "sms": "SMS conversation", "email": "Email content",
               "call_notes": "Call notes", "other": "Other text"}
SUSPECT_FIELDS = (("suspected_phone", "phone"), ("suspected_upi", "upi"), ("suspected_url", "url"))


def _bad(msg, code=400):
    return jsonify(ok=False, error=msg), code


def _dt(value, field):
    v = (value or "").strip()
    if not v:
        return None
    try:
        dt = datetime.fromisoformat(v)
    except ValueError:
        raise ValueError(f"{field} is not a valid date/time.")
    if dt.year < 2000 or dt > datetime.now() + timedelta(days=366):
        raise ValueError(f"{field} is outside the accepted range.")
    return dt.replace(tzinfo=None)


def _ctx(inc, ev=None):
    cfg = current_app.config
    return {"ffmpeg_cmd": cfg.get("FFMPEG_CMD"), "whisper_model": cfg.get("WHISPER_MODEL"),
            "preview_dir": os.path.join(cfg["UPLOAD_FOLDER"], str(inc.id), "previews"),
            "evidence_id": ev.id if ev else 0}


def _parse_incident(d, draft):
    """Validate form data. Returns (fields dict, suspects list, txn_ref). Raises ValueError with a user message."""
    title = str(d.get("title", "")).strip()
    desc = str(d.get("description", "")).strip()
    cat = str(d.get("category", "")).strip()
    if not title or len(title) > 200:
        raise ValueError("Incident title is required (max 200 characters).")
    if not draft:
        if not desc:
            raise ValueError("Please describe what happened.")
        if cat not in CATEGORIES:
            raise ValueError("Please choose a valid incident category.")
    if len(desc) > 5000:
        raise ValueError("Description is too long (max 5000 characters).")
    if cat and cat not in CATEGORIES:
        raise ValueError("Please choose a valid incident category.")
    method = str(d.get("payment_method", "")).strip() or None
    if method and method not in PAYMENT_METHODS:
        raise ValueError("Invalid payment method.")
    texts = {k: str(d.get(k, "")).strip() for k in ("other_details", "bank_name", "victim_label", "contact_info",
                                                    "suspected_fraudster_info")}
    caps = {"other_details": 3000, "bank_name": 120, "victim_label": 120, "contact_info": 200,
            "suspected_fraudster_info": 1500}
    for k, v in texts.items():
        texts[k] = v[:caps[k]] or None
    for label, text in (("title", title), ("description", desc), *[(k.replace("_", " "), v or "") for k, v in texts.items()]):
        if contains_secret(text):
            raise ValueError(f"The {label} appears to contain an OTP, PIN, CVV, password or card number. "
                             "TRUSTNET AI never needs these. Please remove them and try again.")
    amount = None
    if str(d.get("amount", "")).strip():
        try:
            amount = float(str(d["amount"]).replace(",", ""))
            if amount < 0 or amount > 1e9:
                raise ValueError
        except ValueError:
            raise ValueError("Financial loss amount must be a positive number.")
    inc_dt, tx_dt = _dt(d.get("incident_date"), "Incident date"), _dt(d.get("transaction_date"), "Transaction date")
    txn_ref = str(d.get("transaction_reference", "")).strip() or None
    if txn_ref:
        txn_ref = normalize("txn_ref", txn_ref)
    suspects = []
    for field, id_type in SUSPECT_FIELDS:
        raw = str(d.get(field, "")).strip()
        if raw:
            try:
                normalize(id_type, raw)
            except ValueError as e:
                raise ValueError(f"{field.replace('_', ' ').capitalize()}: {e}")
            suspects.append((id_type, raw))
    fields = dict(title=title, description=desc or "(draft - not yet described)", category=cat or "Other financial fraud",
                  incident_date=inc_dt, transaction_date=tx_dt, amount=amount, payment_method=method,
                  transaction_reference=txn_ref, **texts)
    return fields, suspects, txn_ref


# ---------------------------------------------------------------- pages
@bp.get("/after-fraud")
def after_fraud():
    mine = (Incident.query.filter_by(owner_sid=sid(), is_demo=False)
            .order_by(Incident.updated_at.desc().nullslast(), Incident.created_at.desc()).limit(20).all())
    return render_template("after_fraud.html", page="after", categories=CATEGORIES, methods=PAYMENT_METHODS,
                           drafts=[i for i in mine if i.is_draft], mine=[i for i in mine if not i.is_draft])


@bp.get("/incidents/<int:incident_id>")
def incident_page(incident_id):
    inc = get_incident_or_404(incident_id)
    cfg = current_app.config
    ok, info = tesseract_status(cfg.get("TESSERACT_CMD"))
    from modules.incident_analyzer import CASE_STATUSES
    return render_template("incident_details.html", page="cases", incident=inc, can_edit=not inc.is_demo,
                           tesseract_ok=ok, tesseract_info=info, paste_kinds=PASTE_KINDS, statuses=CASE_STATUSES,
                           ffmpeg=bool(find_ffmpeg(cfg.get("FFMPEG_CMD"))), whisper=whisper_available(),
                           ai_available=gemini_client.available(cfg), categories=CATEGORIES, methods=PAYMENT_METHODS)


# ---------------------------------------------------------------- create / update / list / details
@bp.post("/api/incidents")
def create_incident():
    d = json_body() if request.is_json else request.form.to_dict()
    draft = bool(d.get("draft"))
    try:
        fields, suspects, txn_ref = _parse_incident(d, draft)
    except ValueError as e:
        return _bad(str(e))
    inc = Incident(owner_sid=sid(), is_demo=False, is_draft=draft, **fields)
    db.session.add(inc)
    db.session.flush()
    ia.sync_user_identifiers(inc, suspects, txn_ref)
    ia.refresh_case_status(inc)
    audit("save_draft" if draft else "create_incident", "incident", inc.id)
    db.session.commit()
    return jsonify(ok=True, incident=inc.to_dict(), url=f"/incidents/{inc.id}"), 201


@bp.put("/api/incidents/<int:incident_id>")
def update_incident(incident_id):
    inc = get_incident_or_404(incident_id, write=True)
    d = json_body()
    draft = bool(d.get("draft")) if inc.is_draft else False   # a submitted case cannot go back to draft
    try:
        fields, suspects, txn_ref = _parse_incident(d, draft)
    except ValueError as e:
        return _bad(str(e))
    for k, v in fields.items():
        setattr(inc, k, v)
    inc.is_draft = draft
    ia.sync_user_identifiers(inc, suspects, txn_ref)
    ia.refresh_case_status(inc)
    audit("save_draft" if draft else "create_incident", "incident", inc.id)
    db.session.commit()
    return jsonify(ok=True, incident=inc.to_dict(), url=f"/incidents/{inc.id}")


@bp.get("/api/incidents")
def list_incidents():
    q = Incident.query.filter(risk.visible_filter(sid())).order_by(Incident.created_at.desc()).limit(300)
    return jsonify(ok=True, incidents=[i.to_dict() for i in q.all()])


@bp.get("/api/incidents/<int:incident_id>")
def incident_details(incident_id):
    inc = get_incident_or_404(incident_id)
    d = inc.to_dict()
    suspects = {}
    for l in IncidentIdentifier.query.filter_by(incident_id=inc.id, source_type="user_input").all():
        suspects.setdefault(l.identifier.identifier_type, l.identifier.normalized_value)
    d.update({"suspected_phone": suspects.get("phone"), "suspected_upi": suspects.get("upi"),
              "suspected_url": suspects.get("url")})
    if inc.is_demo:
        d["victim_label"] = d["contact_info"] = None
    return jsonify(ok=True, incident=d, can_edit=not inc.is_demo, evidence=[e.to_dict() for e in inc.evidence])


@bp.delete("/api/incidents/<int:incident_id>")
def delete_incident(incident_id):
    from routes.main_routes import _delete_incidents
    inc = get_incident_or_404(incident_id, write=True)
    _delete_incidents([inc])
    audit("delete_incident", "incident", incident_id)
    db.session.commit()
    return jsonify(ok=True)


@bp.patch("/api/incidents/<int:incident_id>/status")
def set_status(incident_id):
    inc = get_incident_or_404(incident_id, write=True)
    status = str(json_body().get("case_status", ""))
    if status not in ia.CASE_STATUSES or status == "draft":
        return _bad("Invalid status.")
    if inc.is_draft:
        return _bad("Finish and submit the draft first.")
    inc.case_status = status
    db.session.commit()
    return jsonify(ok=True, case_status=status, note="Case-preparation status only; not an official police status.")


@bp.post("/api/incidents/<int:incident_id>/notes")
def add_note(incident_id):
    inc = get_incident_or_404(incident_id, write=True)
    note = str(json_body().get("note", "")).strip()
    if not note or len(note) > 2000:
        return _bad("Note is required (max 2000 characters).")
    if contains_secret(note):
        return _bad("The note appears to contain an OTP, PIN, CVV, password or card number. Please remove it.")
    db.session.add(CaseNote(incident_id=inc.id, note=note))
    audit("add_note", "incident", inc.id)
    db.session.commit()
    return jsonify(ok=True, notes=[{"id": n.id, "note": n.note, "created_at": n.created_at.isoformat(timespec="minutes")}
                                   for n in inc.notes])


@bp.delete("/api/incidents/<int:incident_id>/notes/<int:note_id>")
def delete_note(incident_id, note_id):
    inc = get_incident_or_404(incident_id, write=True)
    n = CaseNote.query.filter_by(id=note_id, incident_id=inc.id).first_or_404()
    db.session.delete(n)
    db.session.commit()
    return jsonify(ok=True)


# ---------------------------------------------------------------- evidence
def _ingest(inc, safe, ext, kind, data, pasted_kind=None):
    cfg = current_app.config
    stored, path = store_file(cfg["UPLOAD_FOLDER"], inc.id, data, ext)
    ev = Evidence(incident_id=inc.id, original_filename=safe, stored_filename=stored, file_type=kind, file_path=path,
                  size_bytes=len(data), processing_status="pending", sha256=sha256_bytes(data), pasted_kind=pasted_kind)
    db.session.add(ev)
    db.session.flush()
    ia.apply_evidence_result(ev, process_file(path, kind, cfg.get("TESSERACT_CMD"), _ctx(inc, ev)))
    n = ia.register_evidence_identifiers(inc, ev) if ev.effective_text else 0
    qr = ia.register_qr_from_image(inc, ev, data) if kind == "image" else None
    if qr and ev.processing_status == "no_text":
        ev.processing_status, ev.processing_error = "processed", "QR code decoded (no other readable text)."
    ia.update_relationships(inc)
    audit("upload_evidence", "evidence", ev.id)
    return ev, n, qr


@bp.post("/api/incidents/<int:incident_id>/evidence")
def upload_evidence(incident_id):
    inc = get_incident_or_404(incident_id, write=True)
    files = [f for f in request.files.getlist("files") if f and f.filename]
    cfg = current_app.config
    if not files:
        return _bad("No files were selected.")
    if len(files) > cfg["MAX_FILES_PER_UPLOAD"]:
        return _bad(f"Upload at most {cfg['MAX_FILES_PER_UPLOAD']} files at a time.")
    by_kind = {"audio": cfg["MAX_AUDIO_BYTES"], "video": cfg["MAX_VIDEO_BYTES"]}
    results = []
    for f in files:
        data = f.read(cfg["MAX_VIDEO_BYTES"] + 1)
        try:
            safe, ext, kind = validate_evidence(f.filename, data, cfg["ALLOWED_EVIDENCE_EXT"],
                                                cfg["MAX_EVIDENCE_FILE_BYTES"], by_kind)
        except EvidenceError as e:
            results.append({"filename": f.filename[:120], "accepted": False, "error": str(e)})
            continue
        ev, n, qr = _ingest(inc, safe, ext, kind, data)
        results.append({"filename": safe, "accepted": True, "evidence": ev.to_dict(), "identifiers_found": n,
                        "qr_found": bool(qr)})
    ia.refresh_case_status(inc)
    db.session.commit()
    ok_count = sum(1 for r in results if r["accepted"])
    return jsonify(ok=ok_count > 0, results=results,
                   error=None if ok_count else "None of the files could be accepted."), (200 if ok_count else 422)


@bp.post("/api/incidents/<int:incident_id>/evidence/text")
def paste_evidence(incident_id):
    """Pasted WhatsApp / SMS / email / call-note text. The user supplies it; no private chats are accessed."""
    inc = get_incident_or_404(incident_id, write=True)
    d = json_body()
    kind = str(d.get("kind", "other"))
    text = str(d.get("content", "")).strip()
    if kind not in PASTE_KINDS:
        return _bad("Invalid text type.")
    if not text:
        return _bad("Please paste some text.")
    if len(text) > current_app.config["MAX_PASTED_TEXT_CHARS"]:
        return _bad("Text is too long.")
    text = redact_secrets(text)
    name = (str(d.get("title", "")).strip()[:60] or PASTE_KINDS[kind]).replace("/", "-")
    safe = (name + ".txt")
    ev, n, _ = _ingest(inc, safe, "txt", "text", text.encode("utf-8"), pasted_kind=kind)
    ia.refresh_case_status(inc)
    db.session.commit()
    return jsonify(ok=True, evidence=ev.to_dict(), identifiers_found=n)


@bp.patch("/api/incidents/<int:incident_id>/evidence/<int:evidence_id>/text")
def correct_text(incident_id, evidence_id):
    """User correction of OCR/transcript text. The machine text and the original file are left untouched."""
    inc = get_incident_or_404(incident_id, write=True)
    ev = Evidence.query.filter_by(id=evidence_id, incident_id=inc.id).first_or_404()
    text = str(json_body().get("text", ""))
    if len(text) > 100_000:
        return _bad("Text is too long.")
    ev.corrected_text = redact_secrets(text)
    n = ia.register_evidence_identifiers(inc, ev)
    audit("correct_text", "evidence", ev.id)
    db.session.commit()
    return jsonify(ok=True, identifiers_found=n, evidence=ev.to_dict(include_text=True))


@bp.post("/api/incidents/<int:incident_id>/evidence/<int:evidence_id>/reprocess")
def reprocess(incident_id, evidence_id):
    inc = get_incident_or_404(incident_id, write=True)
    ev = Evidence.query.filter_by(id=evidence_id, incident_id=inc.id).first_or_404()
    if ev.pasted_kind or not os.path.exists(ev.file_path):
        return _bad("This item cannot be reprocessed.")
    ia.apply_evidence_result(ev, process_file(ev.file_path, ev.file_type, current_app.config.get("TESSERACT_CMD"),
                                              _ctx(inc, ev)))
    n = ia.register_evidence_identifiers(inc, ev) if ev.effective_text else 0
    db.session.commit()
    return jsonify(ok=True, evidence=ev.to_dict(), identifiers_found=n)


@bp.get("/api/incidents/<int:incident_id>/evidence/<int:evidence_id>/file")
def evidence_file(incident_id, evidence_id):
    """Evidence is served only through this access-checked route, never as a public static URL."""
    inc = get_incident_or_404(incident_id)
    ev = Evidence.query.filter_by(id=evidence_id, incident_id=inc.id).first_or_404()
    resp = send_from_directory(os.path.dirname(ev.file_path), ev.stored_filename, as_attachment=True,
                               download_name=ev.original_filename)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@bp.get("/api/incidents/<int:incident_id>/evidence/<int:evidence_id>/preview/<int:n>")
def evidence_preview(incident_id, evidence_id, n):
    """Generated video-frame previews live separately from the original upload."""
    inc = get_incident_or_404(incident_id)
    Evidence.query.filter_by(id=evidence_id, incident_id=inc.id).first_or_404()
    folder = os.path.join(current_app.config["UPLOAD_FOLDER"], str(inc.id), "previews")
    return send_from_directory(folder, f"{evidence_id}_frame{n}.jpg", mimetype="image/jpeg")


@bp.get("/api/incidents/<int:incident_id>/evidence/<int:evidence_id>/media")
def evidence_media(incident_id, evidence_id):
    inc = get_incident_or_404(incident_id)
    ev = Evidence.query.filter_by(id=evidence_id, incident_id=inc.id).first_or_404()
    a = (AnalysisResult.query.filter_by(evidence_id=ev.id, kind="media_processing")
         .order_by(AnalysisResult.created_at.desc()).first())
    return jsonify(ok=True, media=json.loads(a.result_json) if a else None, evidence=ev.to_dict(include_text=True))


# ---------------------------------------------------------------- analysis / AI / package
@bp.post("/api/incidents/<int:incident_id>/analyze")
def analyze(incident_id):
    inc = get_incident_or_404(incident_id)
    reprocessed = 0
    if not inc.is_demo:
        for ev in inc.evidence:
            if ev.processing_status in ("pending", "failed", "ocr_unavailable", "transcription_unavailable") \
                    and not ev.pasted_kind and os.path.exists(ev.file_path):
                ia.apply_evidence_result(ev, process_file(ev.file_path, ev.file_type,
                                                          current_app.config.get("TESSERACT_CMD"), _ctx(inc, ev)))
                if ev.effective_text:
                    ia.register_evidence_identifiers(inc, ev)
                reprocessed += 1
        analysis = ia.analyze_incident(inc, sid())
        db.session.add(AnalysisResult(incident_id=inc.id, kind="local_summary", method="rule-based",
                                      provenance="rule_based", result_json=json.dumps({"text": analysis["local_summary"]})))
        ia.refresh_case_status(inc)
        audit("analyze_incident", "incident", inc.id)
        db.session.commit()
    return jsonify(ok=True, reprocessed=reprocessed, analysis=ia.analyze_incident(inc, sid()))


@bp.get("/api/incidents/<int:incident_id>/analysis")
def get_analysis(incident_id):
    inc = get_incident_or_404(incident_id)
    return jsonify(ok=True, analysis=ia.analyze_incident(inc, sid()))


@bp.post("/api/incidents/<int:incident_id>/ai-summary")
def ai_summary(incident_id):
    """Optional Gemini summary. Only on button press; case text is redacted; result stored and labelled as AI output."""
    inc = get_incident_or_404(incident_id, write=True)
    analysis = ia.analyze_incident(inc, sid())
    g = gemini_client.generate(redact_secrets(gemini_client.build_case_prompt(analysis)), current_app.config)
    if g["ok"]:
        db.session.add(AnalysisResult(incident_id=inc.id, kind="ai_summary", method=g["model"],
                                      provenance="model_generated", result_json=json.dumps({"text": g["text"]})))
        audit("ai_summary", "incident", inc.id)
        db.session.commit()
    return jsonify(ok=g["ok"], error=g["error"], text=g["text"], model=g["model"],
                   label="AI-generated interpretation (Gemini). Not a finding and not verified."), (200 if g["ok"] else 503)


@bp.get("/api/incidents/<int:incident_id>/report")
def report(incident_id):
    """Quick PDF download (also recorded as a generated report)."""
    inc = get_incident_or_404(incident_id)
    try:
        pdf = generate_pdf(ia.analyze_incident(inc, sid()), case_graph_summary(inc.id, sid()))
    except Exception as exc:
        current_app.logger.error("PDF generation failed: %s", exc.__class__.__name__)
        return _bad("The PDF report could not be generated.", 500)
    name = f"{inc.reference}_{utcnow().strftime('%Y%m%d_%H%M%S')}_Case_Report.pdf"
    try:
        with open(os.path.join(current_app.config["REPORT_FOLDER"], name), "wb") as fh:
            fh.write(pdf)
        if not inc.is_demo:
            db.session.add(CasePackage(incident_id=inc.id, kind="pdf", filename=name, sha256=sha256_bytes(pdf),
                                       size_bytes=len(pdf)))
            ia.refresh_case_status(inc)
    except OSError:
        pass
    audit("generate_report", "incident", inc.id)
    db.session.commit()
    return send_file(io.BytesIO(pdf), mimetype="application/pdf", as_attachment=True, download_name=name)


@bp.post("/api/incidents/<int:incident_id>/package")
def make_package(incident_id):
    inc = get_incident_or_404(incident_id)
    if inc.is_draft:
        return _bad("Submit the case before generating a package.")
    try:
        res = build_package(inc, sid(), current_app.config["REPORT_FOLDER"])
    except Exception as exc:
        db.session.rollback()
        current_app.logger.error("Package generation failed: %s", exc.__class__.__name__)
        return _bad("The evidence package could not be generated.", 500)
    audit("generate_package", "incident", inc.id)
    db.session.commit()
    pk = {p.filename: p.id for p in CasePackage.query.filter_by(incident_id=inc.id).all()}
    return jsonify(ok=True, pdf_url=f"/api/incidents/{inc.id}/package/{pk[res['pdf_name']]}",
                   zip_url=f"/api/incidents/{inc.id}/package/{pk[res['zip_name']]}",
                   pdf_name=res["pdf_name"], zip_name=res["zip_name"], pdf_sha256=res["pdf_sha256"],
                   zip_sha256=res["zip_sha256"], hash_mismatches=res["hash_mismatches"],
                   status=inc.case_status)


@bp.get("/api/incidents/<int:incident_id>/package/<int:package_id>")
def download_package(incident_id, package_id):
    inc = get_incident_or_404(incident_id)
    pk = CasePackage.query.filter_by(id=package_id, incident_id=inc.id).first_or_404()
    path = os.path.join(current_app.config["REPORT_FOLDER"], pk.filename)
    if not os.path.exists(path):
        abort(404, "File no longer exists.")
    return send_file(path, as_attachment=True, download_name=pk.filename,
                     mimetype="application/pdf" if pk.kind == "pdf" else "application/zip")
