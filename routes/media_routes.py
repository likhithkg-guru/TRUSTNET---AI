import os
import tempfile

from flask import Blueprint, current_app, jsonify, render_template, request

from database.db import db
from database.models import AnalysisResult, Incident, Evidence, audit
from modules.deepfake_analyzer import analyze_video
from modules.media_processor import find_ffmpeg
from modules.ocr_engine import EvidenceError, validate_evidence, store_file
from modules.package_builder import sha256_bytes
from modules import incident_analyzer as ia
from .helpers import sid, get_incident_or_404
import json

bp = Blueprint("media", __name__)
VIDEO_EXT = {"mp4", "mov", "webm"}


@bp.get("/deepfake")
def deepfake_page():
    mine = (Incident.query.filter_by(owner_sid=sid(), is_demo=False, is_draft=False)
            .order_by(Incident.created_at.desc()).limit(50).all())
    return render_template("deepfake.html", page="deepfake", cases=mine,
                           ffmpeg=bool(find_ffmpeg(current_app.config.get("FFMPEG_CMD"))))


@bp.post("/api/deepfake/analyze")
def deepfake_analyze():
    """Preliminary authenticity screening of an uploaded video. Without a case the file is analysed from a temp
    file and deleted; with a case the original is stored as evidence and the result is saved to the case."""
    cfg = current_app.config
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify(ok=False, error="Please choose a video file."), 400
    data = f.read(cfg["MAX_VIDEO_BYTES"] + 1)
    try:
        safe, ext, kind = validate_evidence(f.filename, data, VIDEO_EXT, cfg["MAX_VIDEO_BYTES"],
                                            {"video": cfg["MAX_VIDEO_BYTES"]})
    except EvidenceError as e:
        return jsonify(ok=False, error=str(e)), 422
    inc = None
    case_id = request.form.get("incident_id", "").strip()
    if case_id.isdigit():
        inc = get_incident_or_404(int(case_id), write=True)
    ev = None
    if inc:
        stored, path = store_file(cfg["UPLOAD_FOLDER"], inc.id, data, ext)
        ev = Evidence(incident_id=inc.id, original_filename=safe, stored_filename=stored, file_type="video",
                      file_path=path, size_bytes=len(data), processing_status="processed", sha256=sha256_bytes(data),
                      processing_method="Media authenticity analysis (see analysis results)")
        db.session.add(ev)
        db.session.flush()
        work, cleanup = path, None
    else:
        fd, work = tempfile.mkstemp(suffix="." + ext, prefix="tn_df_")
        os.write(fd, data)
        os.close(fd)
        cleanup = work
    try:
        res = analyze_video(work, cfg.get("FFMPEG_CMD"))
    finally:
        if cleanup:
            os.remove(cleanup)
    if not res.get("ok"):
        db.session.rollback()
        return jsonify(ok=False, error=res.get("error", "Analysis failed.")), 422
    res["filename"] = safe
    res["stored_to_case"] = inc.reference if inc else None
    if inc:
        db.session.add(AnalysisResult(incident_id=inc.id, evidence_id=ev.id, kind="deepfake",
                                      method="heuristic media authenticity pipeline", provenance="rule_based",
                                      result_json=json.dumps(res)))
        ia.refresh_case_status(inc)
    audit("deepfake_analysis", "incident" if inc else None, inc.id if inc else None)
    db.session.commit()
    return jsonify(ok=True, result=res)
