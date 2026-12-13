"""Builds the downloadable case package: PDF report + evidence ZIP with hashes, manifest and extracted data.

Originals are copied byte-for-byte; SHA-256 values prove a file is unchanged since upload, but this is NOT
legal chain-of-custody certification.
"""
import csv
import hashlib
import io
import json
import os
import zipfile
from pathlib import Path

from database.db import db
from database.models import CasePackage, AnalysisResult, utcnow
from . import incident_analyzer as ia
from .relationship_graph import case_graph_summary
from .report_generator import generate_pdf

ROOT = "TRUSTNET_CASE_PACKAGE"
FOLDER = {"image": "images", "pdf": "documents", "text": "documents", "audio": "audio", "video": "videos"}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe(name):
    return "".join(c if c.isalnum() or c in "._-" else "_" for c in name)[:100]


def build_package(incident, sid, report_dir):
    """Returns dict(pdf_path, zip_path, pdf_name, zip_name). Creates CasePackage rows."""
    analysis = ia.analyze_incident(incident, sid)
    # make sure every evidence row has a hash before we reference it
    for e in incident.evidence:
        if not e.sha256 and os.path.exists(e.file_path):
            e.sha256 = sha256_file(e.file_path)
    analysis = ia.analyze_incident(incident, sid)
    gsum = case_graph_summary(incident.id, sid)
    pdf = generate_pdf(analysis, gsum)
    stamp = utcnow().strftime("%Y%m%d_%H%M%S")
    pdf_name = f"{incident.reference}_{stamp}_Case_Report.pdf"
    zip_name = f"{incident.reference}_{stamp}_Evidence_Package.zip"
    files = {}   # arcname -> bytes
    files[f"{ROOT}/Case_Report.pdf"] = pdf

    manifest = io.StringIO()
    w = csv.writer(manifest)
    w.writerow(["evidence_id", "original_filename", "package_path", "type", "size_bytes", "sha256_original",
                "uploaded_at_utc", "processing_status", "extracted_text_path", "notes"])
    mismatch = []
    for e in incident.evidence:
        folder = FOLDER.get(e.file_type, "documents")
        if e.pasted_kind:
            folder = "text"
        arc = f"{ROOT}/evidence/{folder}/{e.id:03d}_{_safe(e.original_filename)}"
        notes = ""
        if os.path.exists(e.file_path):
            data = Path(e.file_path).read_bytes()
            files[arc] = data
            actual = sha256_bytes(data)
            if e.sha256 and actual != e.sha256:
                notes = "WARNING: hash differs from the value recorded at upload"
                mismatch.append(e.original_filename)
        else:
            arc, notes = "", "original file missing from storage"
        txt_arc = ""
        if e.extracted_text or e.corrected_text:
            sub = "transcripts" if e.file_type == "audio" or "[Audio transcript]" in (e.extracted_text or "") else "ocr_results"
            txt_arc = f"{ROOT}/extracted_data/{sub}/{e.id:03d}_{_safe(e.original_filename)}.txt"
            body = "MACHINE-EXTRACTED TEXT (unverified; original evidence unchanged)\n\n" + (e.extracted_text or "")
            if e.corrected_text is not None:
                body += "\n\n----- USER-CORRECTED VERSION -----\n\n" + e.corrected_text
            files[txt_arc] = body.encode("utf-8")
        w.writerow([e.id, e.original_filename, arc, e.file_type, e.size_bytes, e.sha256 or "", e.uploaded_at.isoformat(),
                    e.processing_status, txt_arc, notes])
    files[f"{ROOT}/evidence_manifest.csv"] = manifest.getvalue().encode("utf-8")

    files[f"{ROOT}/extracted_data/identifiers.json"] = json.dumps(
        [{k: i[k] for k in ("type", "value", "provenance", "source_label", "evidence_files", "verification_label",
                            "matches")} for i in analysis["identifiers"]], indent=2).encode()
    files[f"{ROOT}/extracted_data/timeline.json"] = json.dumps(analysis["timeline"], indent=2).encode()
    analyses = {"local_summary_rule_based": analysis["local_summary"], "leads": analysis["leads"],
                "media_results": analysis["media_results"], "message_analysis": analysis["message_analysis"],
                "missing_evidence": analysis["missing_evidence"], "graph_summary": gsum,
                "ai_summary": analysis["ai_summary"], "limitations": analysis["limitations"]}
    files[f"{ROOT}/extracted_data/analysis_summaries.json"] = json.dumps(analyses, indent=2, default=str).encode()
    files[f"{ROOT}/case_metadata.json"] = json.dumps(
        {"case_reference": incident.reference, "generated_utc": utcnow().isoformat(timespec="seconds"),
         "generator": "TRUSTNET AI", "case": analysis["incident"], "transaction": analysis["transaction"],
         "synthetic_demo_record": incident.is_demo,
         "disclaimer": "Not an official complaint, FIR or police document. Hashes are integrity aids, not legal "
                       "chain-of-custody certification."}, indent=2).encode()
    files[f"{ROOT}/README_PACKAGE.txt"] = (
        "TRUSTNET AI case package\n========================\n"
        "Use this package as supporting material when you report the incident yourself:\n"
        "  - Helpline: 1930   - Portal: https://cybercrime.gov.in/   - Also contact your bank immediately.\n\n"
        "Contents: Case_Report.pdf, evidence/ (original files, unmodified), extracted_data/ (OCR, transcripts, "
        "identifiers, timeline, analysis), case_metadata.json, evidence_manifest.csv, integrity_hashes.txt.\n"
        "Verify integrity with: sha256sum -c integrity_hashes.txt (Linux/Mac) or\n"
        "  certutil -hashfile <file> SHA256 (Windows) and compare with integrity_hashes.txt.\n"
        "TRUSTNET AI does not file complaints, freeze accounts or guarantee recovery. This is not legal "
        "chain-of-custody certification.\n").encode()
    lines = [f"{sha256_bytes(data)}  {arc[len(ROOT) + 1:]}" for arc, data in sorted(files.items())]
    files[f"{ROOT}/integrity_hashes.txt"] = ("\n".join(lines) + "\n").encode()

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for arc, data in sorted(files.items()):
            z.writestr(arc, data)
    zbytes = buf.getvalue()

    os.makedirs(report_dir, exist_ok=True)
    pdf_path, zip_path = os.path.join(report_dir, pdf_name), os.path.join(report_dir, zip_name)
    Path(pdf_path).write_bytes(pdf)
    Path(zip_path).write_bytes(zbytes)
    for kind, name, data in (("pdf", pdf_name, pdf), ("zip", zip_name, zbytes)):
        db.session.add(CasePackage(incident_id=incident.id, kind=kind, filename=name, sha256=sha256_bytes(data),
                                   size_bytes=len(data)))
    ia.refresh_case_status(incident)
    return {"pdf_path": pdf_path, "zip_path": zip_path, "pdf_name": pdf_name, "zip_name": zip_name,
            "hash_mismatches": mismatch, "pdf_sha256": sha256_bytes(pdf), "zip_sha256": sha256_bytes(zbytes)}
