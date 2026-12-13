"""Central, transparent, configurable risk assessment engine.

Scores are prototype display values, NOT statistically validated fraud probabilities.
"""
from datetime import datetime

from sqlalchemy import and_, or_

from database.db import db
from database.models import Incident, Identifier, IncidentIdentifier, utcnow, iso
from .identifier_extractor import normalize, TYPE_LABELS

CONFIG = {
    "base_points_per_incident": 25,
    "verification_weight": {"demo_verified": 1.0, "user_reported": 0.6, "unverified": 0.4,
                            "extracted_unreviewed": 0.3},
    "source_weight": {"demo_seed": 1.0, "user_input": 0.8, "evidence_ocr": 0.5, "evidence_transcript": 0.5,
                      "evidence_text": 0.6, "evidence_qr": 0.7},
    "recency": [(90, 1.0), (365, 0.8), (None, 0.55)],        # (max age in days, weight)
    "repeat_bonus": {2: 10, 3: 10},                           # extra points at >=2 and >=3 distinct incidents
    "unverified_cap": 35,          # score ceiling if every matching report is unverified/extracted only
    "indicator_only_cap": 75,      # structural indicators without any history cannot exceed this
    "bands": [(80, "Very High"), (60, "High"), (30, "Moderate"), (0, "Low")],
}

NO_MATCH_TEXT = ("No matching reports found in the available sources checked. "
                 "This does not guarantee that the identifier is safe.")
VERIFICATION_LABELS = {"demo_verified": "Synthetic record marked verified", "user_reported": "User-reported",
                       "unverified": "Unverified", "extracted_unreviewed": "Extracted from evidence, not reviewed"}
SOURCE_LABELS = {"demo_seed": "Synthetic demo data", "user_input": "User-provided statement",
                 "evidence_ocr": "OCR / text extraction result", "evidence_transcript": "Speech transcription result",
                 "evidence_text": "User-pasted text", "evidence_qr": "Decoded from QR image"}
# provenance categories shown in the case intelligence view
PROVENANCE = {"demo_seed": "Database match (synthetic)", "user_input": "User-provided statement",
              "evidence_ocr": "OCR / transcription result", "evidence_transcript": "OCR / transcription result",
              "evidence_text": "User-provided statement", "evidence_qr": "Direct evidence (QR decode)"}
LIMITATIONS = [
    "Only the records stored in this prototype's local database were checked; no bank, telecom or government data is used.",
    "A match means an identifier appeared in one or more reports. It does not prove that any person is responsible.",
    "The score is a transparent prototype heuristic, not a statistically validated fraud probability.",
]


def band_for(score: int, config=CONFIG) -> str:
    for threshold, name in config["bands"]:
        if score >= threshold:
            return name
    return "Low"


def visible_filter(sid):
    """Incidents visible to this browser session: demo records + the session's own incidents."""
    base = or_(Incident.is_demo.is_(True), Incident.owner_sid == sid) if sid else Incident.is_demo.is_(True)
    return and_(base, Incident.is_draft.is_(False))   # drafts never match or appear in the graph


def find_matches(id_type, normalized, sid=None, exclude_incident_id=None):
    """All incident links for an identifier, grouped per incident (strongest link first)."""
    q = (db.session.query(IncidentIdentifier, Incident)
         .join(Identifier, IncidentIdentifier.identifier_id == Identifier.id)
         .join(Incident, IncidentIdentifier.incident_id == Incident.id)
         .filter(Identifier.identifier_type == id_type, Identifier.normalized_value == normalized,
                 visible_filter(sid)))
    if exclude_incident_id:
        q = q.filter(Incident.id != exclude_incident_id)
    grouped = {}
    for link, inc in q.all():
        w = CONFIG["verification_weight"].get(link.verification_status, 0.3) * \
            CONFIG["source_weight"].get(link.source_type, 0.5)
        g = grouped.setdefault(inc.id, {"incident": inc, "best_w": -1, "best": None, "sources": set()})
        g["sources"].add((link.source_type, link.verification_status))
        if w > g["best_w"]:
            g["best_w"], g["best"] = w, link
    out = []
    for g in grouped.values():
        inc, link = g["incident"], g["best"]
        out.append({
            "incident_id": inc.id, "reference": inc.reference, "title": inc.title, "category": inc.category,
            "reported_at": iso(inc.reported_at), "_reported_dt": inc.reported_at,
            "source_type": link.source_type, "source_label": SOURCE_LABELS.get(link.source_type, link.source_type),
            "verification_status": link.verification_status,
            "verification_label": VERIFICATION_LABELS.get(link.verification_status, link.verification_status),
            "is_demo": inc.is_demo, "_weight": g["best_w"],
            "summary": (inc.description or "")[:200], "amount": inc.amount,
        })
    out.sort(key=lambda m: m["_reported_dt"] or datetime.min, reverse=True)
    return out


def _recency_weight(dt, now=None):
    now = now or utcnow()
    age = max(0, (now - dt).days) if dt else 9999
    for limit, w in CONFIG["recency"]:
        if limit is None or age <= limit:
            return w, age
    return CONFIG["recency"][-1][1], age


def score_matches(matches, now=None):
    """Return (score, reasons) from grouped matches."""
    reasons = []
    if not matches:
        return 0, reasons
    total = 0.0
    for m in matches:
        rw, _ = _recency_weight(m["_reported_dt"], now)
        total += CONFIG["base_points_per_incident"] * m["_weight"] * rw
    n = len(matches)
    reasons.append(f"Found in {n} distinct incident record{'s' if n != 1 else ''} "
                   f"({', '.join(m['reference'] for m in matches[:6])}{'...' if n > 6 else ''}).")
    bonus = sum(b for k, b in CONFIG["repeat_bonus"].items() if n >= k)
    if bonus:
        total += bonus
        reasons.append(f"Appears across {n} separate incidents (repeat-occurrence bonus +{bonus}).")
    strong = [m for m in matches if m["verification_status"] == "demo_verified"]
    if strong:
        reasons.append(f"{len(strong)} of the matching records are marked verified (full weight).")
    if all(m["verification_status"] in ("unverified", "extracted_unreviewed") for m in matches):
        if total > CONFIG["unverified_cap"]:
            total = CONFIG["unverified_cap"]
        reasons.append("All matching reports are unverified, so the score is capped and kept low.")
    recent = [m for m in matches if _recency_weight(m["_reported_dt"], now)[1] <= 90]
    if recent:
        reasons.append(f"{len(recent)} matching report(s) are from the last 90 days.")
    else:
        reasons.append("Matching reports are older than 90 days, which lowers their weight.")
    return min(100, round(total)), reasons


def related_identifiers(matches, id_type, normalized):
    """Other identifiers that share an incident with the queried one."""
    ids = [m["incident_id"] for m in matches]
    if not ids:
        return []
    rows = (db.session.query(Identifier, IncidentIdentifier.incident_id)
            .join(IncidentIdentifier, IncidentIdentifier.identifier_id == Identifier.id)
            .filter(IncidentIdentifier.incident_id.in_(ids)).all())
    seen, out = set(), []
    for ident, inc_id in rows:
        if ident.identifier_type == id_type and ident.normalized_value == normalized:
            continue
        key = (ident.identifier_type, ident.normalized_value)
        if key in seen:
            continue
        seen.add(key)
        out.append({"type": ident.identifier_type, "type_label": TYPE_LABELS.get(ident.identifier_type),
                    "value": ident.normalized_value})
    return out[:20]


def _recommendations(band, id_type):
    recs = []
    if band in ("High", "Very High"):
        recs.append("Do not proceed with the payment or share any details until you have verified the recipient independently.")
    elif band == "Moderate":
        recs.append("Be cautious: confirm the recipient through an official channel before paying.")
    else:
        recs.append("A low score is not a safety guarantee. Verify the recipient before paying.")
    recs.append("Never share your UPI PIN, OTP, CVV or passwords with anyone. You never need a PIN to receive money.")
    if id_type == "url":
        recs.append("Do not open the link from a message. Type the official website address yourself.")
    if id_type == "phone":
        recs.append("Phone numbers can be reassigned; a past report does not mean the current subscriber is responsible.")
    recs.append("If you were defrauded, call 1930 (India's cyber-crime helpline) and report at cybercrime.gov.in promptly.")
    return recs


def assess(id_type, raw, sid=None, exclude_incident_id=None, indicators=None):
    """Full explainable assessment for one identifier. Raises ValueError for invalid input."""
    normalized = normalize(id_type, raw)
    matches = find_matches(id_type, normalized, sid, exclude_incident_id)
    hist_score, reasons = score_matches(matches)
    indicators = indicators or []
    ind_score = sum(i["points"] for i in indicators)
    score = hist_score + ind_score
    if indicators:
        reasons.extend(f"{i['name']}: {i['explanation']}" for i in indicators)
        if not matches:
            score = min(score, CONFIG["indicator_only_cap"])
    score = max(0, min(100, round(score)))
    band = band_for(score)
    sources = sorted({(m["source_label"], m["verification_label"]) for m in matches})
    result = {
        "input": raw.strip()[:300], "normalized": normalized, "type": id_type, "type_label": TYPE_LABELS[id_type],
        "score": score, "band": band, "reasons": reasons, "indicators": indicators,
        "match_count": len(matches),
        "matches": [{k: v for k, v in m.items() if not k.startswith("_")} for m in matches],
        "related_identifiers": related_identifiers(matches, id_type, normalized),
        "sources": [{"source": s, "verification": v} for s, v in sources],
        "limitations": list(LIMITATIONS),
        "recommendations": _recommendations(band, id_type),
        "no_match_message": NO_MATCH_TEXT if not matches else None,
    }
    if not matches and not indicators:
        result["reasons"] = ["No matching reports in the checked records and no structural indicators."]
    return result
