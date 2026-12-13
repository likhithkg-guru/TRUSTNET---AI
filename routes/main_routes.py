import os
import shutil
from collections import Counter
from datetime import datetime, timedelta

from flask import Blueprint, current_app, jsonify, redirect, render_template, request, url_for

from database.db import db
from database.models import (Incident, Identifier, IncidentIdentifier, HistoricalMatch, Relationship, Evidence,
                             AuditLog, CasePackage, audit, utcnow)
from modules import risk_analyzer as risk
from modules.identifier_extractor import TYPE_LABELS
from modules.incident_analyzer import CASE_STATUSES
from modules.intel_sources import source_catalog
from modules.media_processor import find_ffmpeg, whisper_available
from modules.ocr_engine import tesseract_status
from .helpers import sid

bp = Blueprint("main", __name__)
CHECK_ACTIONS = ("check_upi", "check_phone", "check_url", "analyze_message", "scan_qr")
ACTION_LABELS = {"check_upi": "UPI ID checked", "check_phone": "Phone number checked", "check_url": "URL analysed",
                 "analyze_message": "Message analysed", "scan_qr": "QR code scanned", "create_incident": "Case created",
                 "save_draft": "Draft saved", "upload_evidence": "Evidence added", "analyze_incident": "Case analysed",
                 "generate_report": "PDF report generated", "generate_package": "Evidence package generated",
                 "deepfake_analysis": "Media authenticity analysis run", "delete_incident": "Case deleted",
                 "ai_summary": "AI summary requested", "add_note": "Note added", "seed_demo_data": "Demo data seeded"}


def _dashboard_stats(s):
    visible = Incident.query.filter(risk.visible_filter(s))
    ids = [i.id for i in visible.with_entities(Incident.id).all()]
    stats = {"total_incidents": len(ids), "unique_identifiers": 0, "historical_matches": 0, "shared_identifiers": 0,
             "categories": [], "bands": {"Low": 0, "Moderate": 0, "High": 0, "Very High": 0}, "top_shared": [],
             "before_checks": AuditLog.query.filter(AuditLog.action.in_(CHECK_ACTIONS)).count(),
             "my_cases": Incident.query.filter_by(owner_sid=s, is_demo=False, is_draft=False).count(),
             "evidence_processed": 0, "evidence_total": 0, "alerts": [], "activity": []}
    if ids:
        ev = Evidence.query.filter(Evidence.incident_id.in_(ids))
        stats["evidence_total"] = ev.count()
        stats["evidence_processed"] = ev.filter(Evidence.processing_status == "processed").count()
        rows = (db.session.query(Identifier, IncidentIdentifier.incident_id)
                .join(IncidentIdentifier, IncidentIdentifier.identifier_id == Identifier.id)
                .filter(IncidentIdentifier.incident_id.in_(ids)).all())
        per = {}
        for ident, inc_id in rows:
            per.setdefault(ident.id, (ident, set()))[1].add(inc_id)
        stats["unique_identifiers"] = len(per)
        stats["shared_identifiers"] = sum(1 for _, s_ in per.values() if len(s_) >= 2)
        stats["historical_matches"] = (db.session.query(HistoricalMatch)
                                       .filter(HistoricalMatch.incident_id.in_(ids)).count())
        for ident, incs in per.values():
            if ident.identifier_type in ("txn_ref", "qr"):
                continue
            score, _ = risk.score_matches(risk.find_matches(ident.identifier_type, ident.normalized_value, s))
            stats["bands"][risk.band_for(score)] += 1
            if len(incs) >= 2:
                stats["top_shared"].append({"type": TYPE_LABELS[ident.identifier_type], "value": ident.normalized_value,
                                            "incidents": len(incs), "score": score, "band": risk.band_for(score)})
                if len(incs) >= 3:
                    stats["alerts"].append(f"{TYPE_LABELS[ident.identifier_type]} {ident.normalized_value} appears in "
                                           f"{len(incs)} reports.")
        stats["top_shared"].sort(key=lambda x: (-x["incidents"], -x["score"]))
        stats["top_shared"] = stats["top_shared"][:5]
        stats["categories"] = Counter(i.category for i in visible.all()).most_common()
    pending = Evidence.query.join(Incident).filter(Incident.owner_sid == s, Incident.is_demo.is_(False),
                                                   Evidence.processing_status.in_(
                                                       ("pending", "failed", "ocr_unavailable", "transcription_unavailable"))).count()
    if pending:
        stats["alerts"].append(f"{pending} of your evidence file(s) are not fully processed (OCR / transcription).")
    drafts = Incident.query.filter_by(owner_sid=s, is_draft=True).count()
    if drafts:
        stats["alerts"].append(f"You have {drafts} draft case(s) waiting to be completed.")
    for a in AuditLog.query.order_by(AuditLog.timestamp.desc()).limit(8).all():
        stats["activity"].append({"label": ACTION_LABELS.get(a.action, a.action.replace("_", " ").capitalize()),
                                  "time": a.timestamp.strftime("%Y-%m-%d %H:%M"), "entity": a.entity_type, "id": a.entity_id})
    return stats


@bp.get("/")
def dashboard():
    s = sid()
    recent = (Incident.query.filter(risk.visible_filter(s)).order_by(Incident.created_at.desc()).limit(6).all())
    return render_template("index.html", page="dashboard", stats=_dashboard_stats(s), recent=recent,
                           statuses=CASE_STATUSES)


@bp.get("/history")
def history():
    q = (request.args.get("q") or "").strip()[:100]
    cat = (request.args.get("category") or "").strip()
    query = Incident.query.filter(risk.visible_filter(sid()))
    if cat:
        query = query.filter(Incident.category == cat)
    if q:
        like = f"%{q}%"
        query = query.filter(db.or_(Incident.title.ilike(like), Incident.description.ilike(like)))
    incidents = query.order_by(Incident.created_at.desc()).limit(300).all()
    cats = [c[0] for c in db.session.query(Incident.category).filter(risk.visible_filter(sid())).distinct()]
    acts = AuditLog.query.order_by(AuditLog.timestamp.desc()).limit(25).all()
    return render_template("history.html", page="history", incidents=incidents, q=q, category=cat, categories=cats,
                           activity=[(ACTION_LABELS.get(a.action, a.action), a.timestamp.strftime("%Y-%m-%d %H:%M")) for a in acts])


@bp.get("/cases")
def cases():
    s = sid()
    q = (request.args.get("q") or "").strip()[:100]
    cat = (request.args.get("category") or "").strip()
    status = (request.args.get("status") or "").strip()
    d_from, d_to = request.args.get("from", ""), request.args.get("to", "")
    include_demo = request.args.get("demo") == "1"
    query = Incident.query.filter(Incident.owner_sid == s, Incident.is_demo.is_(False))
    if include_demo:
        query = Incident.query.filter(db.or_(Incident.owner_sid == s, Incident.is_demo.is_(True)))
    if cat:
        query = query.filter(Incident.category == cat)
    if status:
        query = query.filter(Incident.case_status == status)
    if q:
        like = f"%{q}%"
        query = query.filter(db.or_(Incident.title.ilike(like), Incident.description.ilike(like)))
    for val, op in ((d_from, ">="), (d_to, "<=")):
        if val:
            try:
                dt = datetime.fromisoformat(val)
                query = query.filter(Incident.created_at >= dt) if op == ">=" else \
                    query.filter(Incident.created_at < dt + timedelta(days=1))
            except ValueError:
                pass
    items = query.order_by(Incident.updated_at.desc().nullslast(), Incident.created_at.desc()).limit(300).all()
    from routes.after_routes import CATEGORIES
    counts = Counter(i.case_status for i in items)
    return render_template("cases.html", page="cases", cases=items, statuses=CASE_STATUSES, categories=CATEGORIES,
                           q=q, category=cat, status=status, d_from=d_from, d_to=d_to, include_demo=include_demo,
                           counts=counts)


@bp.get("/reports")
def reports():
    mine = (Incident.query.filter_by(owner_sid=sid(), is_demo=False, is_draft=False)
            .order_by(Incident.created_at.desc()).all())
    pk = (CasePackage.query.join(Incident).filter(Incident.owner_sid == sid())
          .order_by(CasePackage.created_at.desc()).limit(50).all())
    return render_template("reports.html", page="reports", cases=mine, packages=pk)


@bp.get("/settings")
def settings():
    cfg = current_app.config
    ok, ver = tesseract_status(cfg.get("TESSERACT_CMD"))
    return render_template("settings.html", page="settings", tesseract_ok=ok, tesseract_info=ver,
                           ffmpeg=bool(find_ffmpeg(cfg.get("FFMPEG_CMD"))), whisper=whisper_available(),
                           sources=source_catalog(cfg), retention=cfg["RETENTION_DAYS"],
                           demo_count=Incident.query.filter_by(is_demo=True).count(),
                           my_count=Incident.query.filter_by(owner_sid=sid(), is_demo=False).count(),
                           external=cfg["EXTERNAL_LOOKUPS"], whisper_model=cfg["WHISPER_MODEL"])


@bp.get("/about")
def about():
    return redirect(url_for("main.settings"))


@bp.post("/api/demo/delete")
def delete_demo():
    n = _delete_incidents(Incident.query.filter_by(is_demo=True).all())
    audit("delete_demo_data", "incident", None)
    db.session.commit()
    return jsonify(ok=True, deleted=n)


@bp.post("/api/my-data/delete")
def delete_mine():
    n = _delete_incidents(Incident.query.filter_by(owner_sid=sid(), is_demo=False).all())
    audit("delete_session_data", "incident", None)
    db.session.commit()
    return jsonify(ok=True, deleted=n)


@bp.post("/api/purge-expired")
def purge_expired():
    """Retention rule: delete private (non-demo) cases older than RETENTION_DAYS (all sessions, local install)."""
    cutoff = utcnow() - timedelta(days=current_app.config["RETENTION_DAYS"])
    n = _delete_incidents(Incident.query.filter(Incident.is_demo.is_(False), Incident.created_at < cutoff).all())
    audit("purge_expired", "incident", None)
    db.session.commit()
    return jsonify(ok=True, deleted=n, retention_days=current_app.config["RETENTION_DAYS"])


def _delete_incidents(incidents):
    from database.models import HistoricalMatch as HM, Relationship as RL, AnalysisResult
    n = 0
    rep = current_app.config["REPORT_FOLDER"]
    for inc in incidents:
        shutil.rmtree(os.path.join(current_app.config["UPLOAD_FOLDER"], str(inc.id)), ignore_errors=True)
        for p in inc.packages:
            try:
                os.remove(os.path.join(rep, p.filename))
            except OSError:
                pass
        for f in os.listdir(rep) if os.path.isdir(rep) else []:
            if f.startswith(f"{inc.reference}_"):
                try:
                    os.remove(os.path.join(rep, f))
                except OSError:
                    pass
        HM.query.filter(db.or_(HM.incident_id == inc.id, HM.matched_incident_id == inc.id)).delete()
        RL.query.filter(db.or_(RL.source_incident_id == inc.id, RL.target_incident_id == inc.id)).delete()
        AnalysisResult.query.filter_by(incident_id=inc.id).delete()
        db.session.delete(inc)
        n += 1
    db.session.flush()
    orphan = (Identifier.query.outerjoin(IncidentIdentifier, IncidentIdentifier.identifier_id == Identifier.id)
              .filter(IncidentIdentifier.id.is_(None)).all())
    for o in orphan:
        db.session.delete(o)
    return n
