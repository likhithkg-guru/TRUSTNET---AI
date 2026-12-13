"""Incident registration helpers and case intelligence (identifiers, correlation, timeline, leads, matches)."""
import json
from collections import defaultdict

from database.db import db
from database.models import (Incident, Identifier, IncidentIdentifier, HistoricalMatch, Relationship,
                             AnalysisResult, CasePackage, utcnow, iso)
from .identifier_extractor import (normalize, extract_identifiers, extract_dates, extract_amounts,
                                   redact_secrets, TYPE_LABELS)
from .message_analyzer import analyze_message
from . import risk_analyzer as risk

CASE_STATUSES = {"draft": "Draft", "registered": "Registered", "evidence_uploaded": "Evidence uploaded",
                 "analysis_completed": "Analysis completed", "report_generated": "Report generated",
                 "ready_for_external_reporting": "Ready for external reporting"}


# ------------------------------------------------------------------ storing identifiers
def get_or_create_identifier(id_type, raw):
    value = normalize(id_type, raw)
    ident = Identifier.query.filter_by(identifier_type=id_type, normalized_value=value).first()
    if not ident:
        ident = Identifier(identifier_type=id_type, normalized_value=value)
        db.session.add(ident)
        db.session.flush()
    return ident


def link_identifier(incident, id_type, raw, source_type, verification_status, evidence_id=None):
    """Attach an identifier to an incident once per (source, evidence). Returns the link or None if invalid."""
    try:
        ident = get_or_create_identifier(id_type, raw)
    except ValueError:
        return None
    link = IncidentIdentifier.query.filter_by(incident_id=incident.id, identifier_id=ident.id,
                                              source_type=source_type, evidence_id=evidence_id).first()
    if not link:
        link = IncidentIdentifier(incident_id=incident.id, identifier_id=ident.id, evidence_id=evidence_id,
                                  source_type=source_type, verification_status=verification_status)
        db.session.add(link)
        db.session.flush()
    return link


def update_relationships(incident):
    """Create HistoricalMatch / Relationship rows for identifiers this incident shares with other (non-draft) incidents."""
    db.session.flush()
    if incident.is_draft:
        return
    for link in IncidentIdentifier.query.filter_by(incident_id=incident.id).all():
        ident = link.identifier
        other_ids = {l.incident_id for l in ident.incident_links if l.incident_id != incident.id
                     and not db.session.get(Incident, l.incident_id).is_draft}
        for oid in other_ids:
            mt = "shared_" + ident.identifier_type
            if not HistoricalMatch.query.filter_by(incident_id=incident.id, identifier_id=ident.id,
                                                   matched_incident_id=oid).first():
                db.session.add(HistoricalMatch(incident_id=incident.id, identifier_id=ident.id,
                                               matched_incident_id=oid, match_type=mt))
            a, b = sorted((incident.id, oid))
            if not Relationship.query.filter_by(source_incident_id=a, target_incident_id=b,
                                                shared_identifier_id=ident.id).first():
                db.session.add(Relationship(source_incident_id=a, target_incident_id=b,
                                            shared_identifier_id=ident.id, relationship_type=mt))


def sync_user_identifiers(incident, suspects, txn_ref):
    """Replace the identifiers the user typed into the form (used by create + draft update)."""
    for l in IncidentIdentifier.query.filter_by(incident_id=incident.id, source_type="user_input").all():
        db.session.delete(l)
    db.session.flush()
    for id_type, raw in suspects:
        link_identifier(incident, id_type, raw, "user_input", "user_reported")
    if txn_ref:
        link_identifier(incident, "txn_ref", txn_ref, "user_input", "user_reported")
    update_relationships(incident)


def evidence_source_type(ev):
    if ev.pasted_kind:
        return "evidence_text"
    return "evidence_transcript" if ev.file_type == "audio" else "evidence_ocr"


def register_evidence_identifiers(incident, evidence, replace=True):
    """(Re)store identifiers found in an evidence file's effective text (OCR/transcript/pasted/corrected).
    Every link keeps evidence_id so each identifier traces back to its source file."""
    if replace:
        for l in IncidentIdentifier.query.filter_by(incident_id=incident.id, evidence_id=evidence.id).all():
            db.session.delete(l)
        db.session.flush()
    found = extract_identifiers(evidence.effective_text or "")
    src = evidence_source_type(evidence)
    n = 0
    for id_type, values in found.items():
        if id_type == "qr":
            continue
        for v in values:
            if link_identifier(incident, id_type, v, src, "extracted_unreviewed", evidence.id):
                n += 1
    update_relationships(incident)
    return n


def register_qr_from_image(incident, evidence, data):
    """If an image evidence file contains a QR code, store its payload (+ UPI ID) linked to that file."""
    from .qr_scanner import decode_qr_bytes, parse_payload, QRError
    try:
        payload = decode_qr_bytes(data)
    except QRError:
        return None
    parsed = parse_payload(payload)
    link_identifier(incident, "qr", payload[:1500], "evidence_qr", "extracted_unreviewed", evidence.id)
    if parsed["upi_id"]:
        link_identifier(incident, "upi", parsed["upi_id"], "evidence_qr", "extracted_unreviewed", evidence.id)
    db.session.add(AnalysisResult(incident_id=incident.id, evidence_id=evidence.id, kind="qr_decode",
                                  method="OpenCV QR decoder", provenance="rule_based",
                                  result_json=json.dumps({"kind": parsed["kind"], "fields": parsed["fields"],
                                                          "warnings": parsed["warnings"]})))
    update_relationships(incident)
    return parsed


def apply_evidence_result(evidence, result):
    evidence.processing_status = result["status"]
    evidence.processing_error = result.get("error")
    evidence.processing_method = result.get("method")
    evidence.ocr_confidence = result.get("confidence")
    evidence.extracted_text = redact_secrets(result.get("text") or "") or None
    extra = result.get("extra")
    if extra:
        old = AnalysisResult.query.filter_by(evidence_id=evidence.id, kind="media_processing").all()
        for o in old:
            db.session.delete(o)
        db.session.add(AnalysisResult(incident_id=evidence.incident_id, evidence_id=evidence.id,
                                      kind="media_processing", method=result.get("method"),
                                      provenance="rule_based", result_json=json.dumps(extra)))


def refresh_case_status(incident):
    """Case-preparation status (NOT an official police status)."""
    if incident.is_draft:
        incident.case_status = "draft"
    elif incident.case_status == "ready_for_external_reporting":
        pass  # set manually by the user
    elif CasePackage.query.filter_by(incident_id=incident.id).count():
        incident.case_status = "report_generated"
    elif AnalysisResult.query.filter_by(incident_id=incident.id, kind="local_summary").first():
        incident.case_status = "analysis_completed"
    elif incident.evidence:
        incident.case_status = "evidence_uploaded"
    else:
        incident.case_status = "registered"
    incident.updated_at = utcnow()


# ------------------------------------------------------------------ analysis
def _timeline(incident):
    ev = []
    if incident.incident_date:
        ev.append({"time": incident.incident_date, "event": "Incident occurred (as entered)",
                   "source": "User-provided statement", "reliability": "Entered by user"})
    if incident.transaction_date:
        ev.append({"time": incident.transaction_date, "event": "Transaction made (as entered)",
                   "source": "User-provided statement", "reliability": "Entered by user"})
    ev.append({"time": incident.created_at, "event": "Case registered in TRUSTNET AI",
               "source": "System record", "reliability": "System timestamp (UTC)"})
    for e in incident.evidence:
        ev.append({"time": e.uploaded_at, "event": f"Evidence added: {e.original_filename}",
                   "source": "System record", "reliability": "System timestamp (UTC)"})
        for d in extract_dates(e.effective_text or "")[:5]:
            ev.append({"time": d["datetime"],
                       "event": f"Date/time text found in {e.original_filename}: \"{d['text']}\"",
                       "source": "OCR / transcription result" if not e.pasted_kind else "User-provided statement",
                       "reliability": "Unverified; day-first format assumed" + ("" if d["has_time"] else "; no time found")})
    ev.sort(key=lambda x: x["time"])
    return [{"time": iso(x["time"]), "event": x["event"], "source": x["source"],
             "reliability": x["reliability"]} for x in ev]


def _missing(incident, links):
    missing = []
    if not incident.evidence:
        missing.append("No evidence added yet (screenshots, bank SMS/statement, chat export, recordings).")
    elif not any(e.file_type in ("image", "pdf") for e in incident.evidence):
        missing.append("No screenshot or PDF (e.g. transaction screenshot or bank statement) added.")
    for e in incident.evidence:
        if e.processing_status in ("pending", "failed", "ocr_unavailable", "transcription_unavailable"):
            missing.append(f"Evidence '{e.original_filename}' is not fully processed ({e.processing_status}).")
        elif e.processing_status == "no_text":
            missing.append(f"No text could be read from '{e.original_filename}'.")
    if not incident.transaction_reference and not any(l.identifier.identifier_type == "txn_ref" for l in links):
        missing.append("Transaction reference / UTR number not provided or found.")
    if not incident.transaction_date:
        missing.append("Transaction date not provided.")
    if not incident.amount:
        missing.append("Financial loss amount not provided.")
    if not any(l.identifier.identifier_type in ("upi", "phone", "url", "email", "qr") for l in links):
        missing.append("No suspected UPI ID, phone number, URL, email or QR payload recorded.")
    return missing


def _media_results(incident):
    out = []
    for a in AnalysisResult.query.filter_by(incident_id=incident.id).order_by(AnalysisResult.created_at).all():
        if a.kind in ("media_processing", "deepfake", "qr_decode"):
            try:
                data = json.loads(a.result_json)
            except ValueError:
                continue
            if a.kind == "deepfake":
                data = {k: v for k, v in data.items() if k != "thumbnails"}
            out.append({"id": a.id, "kind": a.kind, "evidence_id": a.evidence_id, "method": a.method,
                        "provenance": a.provenance, "created_at": iso(a.created_at), "data": data})
    return out


def local_summary(a):
    """Deterministic, rule-based case summary (clearly labelled; no AI model involved)."""
    inc = a["incident"]
    idn = a["identifiers"]
    parts = [f"{inc['reference']} is a {inc['category'].lower()} report registered {inc['created_at']} UTC."]
    t = a["transaction"]
    if t["amount"]:
        parts.append(f"The user reports a loss of {t['currency']} {t['amount']:,.2f}"
                     + (f" via {t['payment_method']}." if t["payment_method"] else "."))
    parts.append(f"{len(idn)} identifier(s) are recorded from {a['summary']['evidence_count']} evidence item(s) "
                 "and the user's statement.")
    n_match = a["summary"]["historical_match_count"]
    parts.append(f"{n_match} identifier(s) also appear in other reports in the available database."
                 if n_match else "No identifier matched another report in the available database "
                                 "(this does not mean none exist elsewhere).")
    if a["summary"]["missing_count"]:
        parts.append(f"{a['summary']['missing_count']} item(s) of information or evidence are still missing.")
    return " ".join(parts)


def leads(a):
    out = []
    for i in a["identifiers"]:
        if i["matches"]:
            out.append({"lead": f"{i['type_label']} {i['value']} also appears in "
                                f"{', '.join(m['reference'] for m in i['matches'])}.",
                        "basis": "Database match", "note": "A shared identifier is an investigative lead, not proof "
                                                            "that the same person or group is responsible."})
    for i in a["identifiers"]:
        if i["corroboration"] >= 2:
            out.append({"lead": f"{i['type_label']} {i['value']} is supported by {i['corroboration']} separate "
                                "sources within this case (e.g. your statement and an evidence file).",
                        "basis": "Cross-evidence correlation", "note": "Corroboration within the case; the extracted "
                                                                         "values are still unverified."})
    for i in a["identifiers"]:
        if "user_input" not in i["source_types"] and i["type"] in ("upi", "phone", "url"):
            out.append({"lead": f"{i['type_label']} {i['value']} was found only in evidence "
                                f"({', '.join(i['evidence_files']) or 'uploaded file'}), not in your form. "
                                "Check it and add it to the case if relevant.",
                        "basis": "OCR / transcription result", "note": "Extracted text may contain errors."})
    return out


def analyze_incident(incident, sid=None):
    links = IncidentIdentifier.query.filter_by(incident_id=incident.id).all()
    by_ident = defaultdict(list)
    for l in links:
        by_ident[l.identifier_id].append(l)
    identifiers, shared = [], []
    for iid, ls in by_ident.items():
        ident = ls[0].identifier
        best = max(ls, key=lambda l: risk.CONFIG["verification_weight"].get(l.verification_status, 0))
        evs = sorted({l.evidence.original_filename for l in ls if l.evidence})
        sources = {l.source_type for l in ls}
        row = {"type": ident.identifier_type, "type_label": TYPE_LABELS.get(ident.identifier_type),
               "value": ident.normalized_value, "source_type": best.source_type,
               "source_types": sorted(sources),
               "source_label": "; ".join(sorted({risk.SOURCE_LABELS.get(s, s) for s in sources})),
               "provenance": "; ".join(sorted({risk.PROVENANCE.get(s, s) for s in sources})),
               "verification_status": best.verification_status,
               "verification_label": risk.VERIFICATION_LABELS.get(best.verification_status, best.verification_status),
               "evidence_file": ", ".join(evs) or None, "evidence_files": evs,
               "evidence_ids": sorted({l.evidence_id for l in ls if l.evidence_id}),
               "corroboration": len(sources) if (len(sources) >= 2 or len(evs) >= 2) else 1,
               "extracted_at": iso(best.extracted_at)}
        if len(evs) >= 2:
            row["corroboration"] = max(row["corroboration"], len(evs) + ("user_input" in sources))
        matches = risk.find_matches(ident.identifier_type, ident.normalized_value, sid, incident.id)
        if ident.identifier_type in ("txn_ref", "qr"):
            row.update(score=None, band=None)
        else:
            score, _ = risk.score_matches(matches)
            row.update(score=score, band=risk.band_for(score))
        row["matches"] = [{k: v for k, v in m.items() if not k.startswith("_")} for m in matches]
        row["match_count"] = len(matches)
        identifiers.append(row)
        if matches:
            shared.append({"type_label": row["type_label"], "value": row["value"],
                           "incidents": [m["reference"] for m in matches]})
    identifiers.sort(key=lambda r: (r["type"], r["value"]))

    texts = [incident.description or "", incident.other_details or ""]
    texts += [e.effective_text or "" for e in incident.evidence if e.effective_text]
    msg = None
    try:
        msg = analyze_message("\n".join(t for t in texts if t)[:5000]) if any(texts) else None
    except ValueError:
        msg = None
    amounts = []
    for e in incident.evidence:
        amounts += extract_amounts(e.effective_text or "")
    missing = _missing(incident, links)
    a = {
        "incident": incident.to_dict(),
        "summary": {"headline": f"{incident.reference}: {incident.title}", "category": incident.category,
                    "status": incident.case_status, "identifier_count": len(identifiers),
                    "evidence_count": len(incident.evidence),
                    "historical_match_count": sum(1 for i in identifiers if i["match_count"]),
                    "missing_count": len(missing)},
        "transaction": {"amount": incident.amount, "currency": incident.currency,
                        "payment_method": incident.payment_method, "bank_name": incident.bank_name,
                        "transaction_reference": incident.transaction_reference,
                        "transaction_date": iso(incident.transaction_date),
                        "amounts_seen_in_evidence": sorted(set(amounts))[:10]},
        "identifiers": identifiers,
        "evidence": [e.to_dict(include_text=True) for e in incident.evidence],
        "media_results": _media_results(incident),
        "message_analysis": msg, "timeline": _timeline(incident), "shared_indicators": shared,
        "missing_evidence": missing,
        "notes": [{"id": n.id, "note": n.note, "created_at": iso(n.created_at)} for n in incident.notes],
        "limitations": risk.LIMITATIONS + [
            "Text extracted by OCR or speech-to-text may contain errors and has not been verified.",
            "Timeline times from evidence are only candidate dates found in text; user-entered times are shown as entered.",
            "Evidence hashes show a file is unchanged since upload; they are not legal chain-of-custody certification."],
    }
    a["leads"] = leads(a)
    a["local_summary"] = local_summary(a)
    ai = (AnalysisResult.query.filter_by(incident_id=incident.id, kind="ai_summary")
          .order_by(AnalysisResult.created_at.desc()).first())
    a["ai_summary"] = ({"text": json.loads(ai.result_json).get("text"), "model": ai.method,
                        "created_at": iso(ai.created_at),
                        "label": "AI-generated interpretation (Gemini). Not a finding and not verified."}
                       if ai else None)
    a["related_cases"] = sorted({m["reference"] for i in identifiers for m in i["matches"]})
    return a
