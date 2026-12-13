"""ReportLab PDF: 'TRUSTNET AI - Case Report - For User Review' (complaint-assistance document, not an FIR)."""
import io
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from database.models import utcnow

TITLE = "TRUSTNET AI – Complaint Assistance Report – For User Review"
NAVY, CYAN, BLUE = colors.HexColor("#0b1a33"), colors.HexColor("#0891b2"), colors.HexColor("#2563eb")


def _p(text, style):
    return Paragraph(escape(str(text if text is not None else "—")).replace("\n", "<br/>"), style)


def generate_pdf(analysis: dict, graph_summary: dict = None, case_ref_hash: str = None) -> bytes:
    ss = getSampleStyleSheet()
    body = ParagraphStyle("body", parent=ss["BodyText"], fontSize=9, leading=12)
    small = ParagraphStyle("small", parent=body, fontSize=8, leading=10)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontSize=11.5, textColor=CYAN, spaceBefore=12, spaceAfter=4)
    warn = ParagraphStyle("warn", parent=body, textColor=colors.HexColor("#92400e"),
                          backColor=colors.HexColor("#fef3c7"), borderPadding=5, spaceAfter=6)
    white = ParagraphStyle("white", parent=body, textColor=colors.white, fontSize=17, leading=21, fontName="Helvetica-Bold")
    white_s = ParagraphStyle("white_s", parent=body, textColor=colors.HexColor("#bae6fd"), fontSize=9)
    counter = {"n": 0}

    def heading(text):
        counter["n"] += 1
        return _p(f"{counter['n']}. {text}", h2)

    def table(rows, widths, header=True):
        data = [[_p(c, small) for c in r] for r in rows]
        t = Table(data, colWidths=[w * mm for w in widths], repeatRows=1 if header else 0)
        style = [("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                 ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4)]
        if header:
            style.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e0f2fe")))
        t.setStyle(TableStyle(style))
        return t

    inc, tx = analysis["incident"], analysis["transaction"]
    banner = Table([[_p("TRUSTNET AI", white)], [_p("Complaint Assistance Report – Evidence Summary", white_s)],
                    [_p(f"Case reference: {inc['reference']}", white_s)]], colWidths=[174 * mm])
    banner.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), NAVY), ("LINEBELOW", (0, -1), (-1, -1), 3, CYAN),
                                ("LEFTPADDING", (0, 0), (-1, -1), 10), ("TOPPADDING", (0, 0), (0, 0), 10),
                                ("BOTTOMPADDING", (0, -1), (-1, -1), 8)]))
    story = [banner, Spacer(1, 8),
             _p("This is a user-assistance summary generated from information entered by the user and from evidence "
                "the user uploaded. It is NOT an official police complaint, FIR or government acknowledgement, and "
                "TRUSTNET AI has not filed anything on the user's behalf. Review every detail before use. Call 1930 "
                "and visit https://cybercrime.gov.in to report the incident, and contact your bank immediately.", warn),
             table([["Report generated", utcnow().strftime("%Y-%m-%d %H:%M UTC")],
                    ["Case reference", f"{inc['reference']} (internal id {inc['id']})"],
                    ["Case preparation status", inc.get("case_status", "-") + " (not an official status)"],
                    ["Data type", "Synthetic demo record" if inc["is_demo"] else "User-entered record"]],
                   [50, 124], header=False)]

    story += [heading("Incident summary"),
              table([["Title", inc["title"]], ["Category", inc["category"]],
                     ["Incident date/time (as entered)", inc["incident_date"] or "Not provided"],
                     ["Financial loss", f"{tx['currency']} {tx['amount']:,.2f}" if tx["amount"] else "Not provided"],
                     ["Payment method", tx["payment_method"] or "Not provided"],
                     ["Bank / provider", tx["bank_name"] or "Not provided"],
                     ["Transaction date (as entered)", tx["transaction_date"] or "Not provided"],
                     ["Transaction reference", tx["transaction_reference"] or "Not provided"]], [55, 119], header=False),
              Spacer(1, 4), _p("AI-free case summary (rule-based): " + analysis["local_summary"], body),
              heading("Victim-provided description"), _p(inc["description"], body)]
    if inc.get("other_details"):
        story += [_p("Other details provided", small), _p(inc["other_details"], body)]

    ids = analysis["identifiers"]
    story.append(heading("Extracted and recorded identifiers"))
    story.append(_p("Each identifier lists where it came from. Values extracted by OCR or transcription are "
                    "unverified candidates.", small))
    for label, types in (("Phone numbers", ("phone",)), ("UPI IDs", ("upi",)), ("URLs", ("url",)),
                         ("Transaction references", ("txn_ref",)), ("Other (emails, QR payloads)", ("email", "qr"))):
        rows = [i for i in ids if i["type"] in types]
        story.append(_p(label, small))
        if rows:
            story.append(table([["Value", "Provenance", "Evidence file(s)", "In other reports"]] +
                               [[i["value"], i["provenance"], i["evidence_file"] or "—",
                                 ", ".join(m["reference"] for m in i["matches"]) or "none"] for i in rows],
                               [62, 45, 40, 27]))
        else:
            story.append(_p("None.", small))
        story.append(Spacer(1, 3))

    story.append(heading("Evidence inventory"))
    ev = analysis["evidence"]
    if ev:
        story.append(table([["File", "Type", "Uploaded (UTC)", "Status", "SHA-256 (first 16)"]] +
                           [[e["original_filename"] + (" (pasted text: " + e["pasted_kind"] + ")" if e.get("pasted_kind") else ""),
                             e["file_type"], e["uploaded_at"], e["processing_status"], (e.get("sha256") or "—")[:16]]
                            for e in ev], [58, 16, 34, 30, 36]))
        story.append(_p("Full SHA-256 values are in the evidence ZIP (evidence_manifest.csv, integrity_hashes.txt). "
                        "Hashes show a file is unchanged since upload; they are not legal chain-of-custody certification.", small))
    else:
        story.append(_p("No evidence uploaded.", body))

    story.append(heading("OCR / text extracted from evidence (unverified)"))
    shown = 0
    for e in ev:
        txt = (e.get("effective_text") or "").strip()
        if e["file_type"] == "audio" or not txt:
            continue
        shown += 1
        conf = f"OCR confidence {e['ocr_confidence']:.0f}%" if e.get("ocr_confidence") is not None else "confidence unavailable"
        story.append(KeepTogether([_p(f"{e['original_filename']} – {e['processing_method'] or 'n/a'} – {conf}"
                                      + (" – user-corrected" if e.get("was_corrected") else ""), small),
                                   _p(txt[:1500] + (" …[truncated; full text in ZIP]" if len(txt) > 1500 else ""), small),
                                   Spacer(1, 4)]))
    if not shown:
        story.append(_p("No extracted text.", body))

    story.append(heading("Audio transcripts"))
    audio = [e for e in ev if e["file_type"] == "audio"]
    if audio:
        for e in audio:
            txt = (e.get("effective_text") or "").strip()
            story.append(KeepTogether([_p(f"{e['original_filename']} – {e['processing_method'] or 'transcription unavailable'}"
                                          + (" – user-corrected" if e.get("was_corrected") else ""), small),
                                       _p(txt[:2000] if txt else (e["processing_error"] or "No transcript."), small),
                                       Spacer(1, 4)]))
    else:
        story.append(_p("No audio evidence.", body))

    story.append(heading("Video analysis summary"))
    vids = [m for m in analysis["media_results"] if m["kind"] in ("media_processing", "deepfake")
            and (m["data"].get("kind") == "video" or m["kind"] == "deepfake")]
    if vids:
        for m in vids:
            d = m["data"]
            if m["kind"] == "deepfake":
                story.append(_p(f"Media authenticity analysis: {d.get('category')} (uncertainty: {d.get('uncertainty')}). "
                                + " ".join(d.get("reasons", [])), body))
                story.append(table([["Check", "Value", "Level"]] + [[i["name"], i["value"], i["level"]] for i in d.get("indicators", [])],
                                   [90, 50, 34]))
                story.append(_p("Heuristic screening only; not proof. " + d.get("limitations", [""])[0], small))
            else:
                story.append(_p(f"Video processing: {len(d.get('frames', []))} frames sampled for OCR; transcript status: "
                                f"{d.get('transcript_status')}.", body))
    else:
        story.append(_p("No video evidence or video analysis.", body))

    story.append(heading("Related report references"))
    rel = analysis["related_cases"]
    story.append(_p(("Other records in the available database sharing an identifier: " + ", ".join(rel)) if rel else
                    "No other records matched in the available database. This does not mean none exist elsewhere.", body))
    story.append(heading("Intelligence graph summary"))
    if graph_summary and graph_summary["shared_identifiers"]:
        story.append(table([["Shared identifier", "Also appears in"]] +
                           [[r["identifier"], ", ".join(r["also_in"])] for r in graph_summary["shared_identifiers"]], [90, 84]))
    else:
        story.append(_p("This case is not connected to other records through shared identifiers in the available data.", body))
    story.append(_p("A connection is a shared data point, not proof of a relationship between people.", small))

    story.append(heading("Incident timeline"))
    story.append(table([["Time", "Event", "Source", "Reliability"]] +
                       [[t["time"], t["event"], t["source"], t["reliability"]] for t in analysis["timeline"]], [28, 66, 40, 40]))

    story.append(heading("Technical analysis results"))
    msg = analysis.get("message_analysis")
    if msg and msg["findings"]:
        story.append(_p("Message pattern indicators (rule-based):", small))
        story.append(table([["Indicator", "Detected phrase(s)"]] + [[f["name"], " | ".join(f["phrases"])] for f in msg["findings"]], [60, 114]))
    qr = [m for m in analysis["media_results"] if m["kind"] == "qr_decode"]
    for m in qr:
        story.append(_p(f"QR decoded from an image: type {m['data'].get('kind')}, fields "
                        + ", ".join(f"{k}={v['value']}" for k, v in m["data"].get("fields", {}).items()), small))
    story.append(_p("Investigation leads (not proof):", small))
    story.append(_p("\n".join("• " + l["lead"] + f" [{l['basis']}]" for l in analysis["leads"]) or "None.", small))
    if analysis.get("ai_summary"):
        story.append(_p("AI-generated interpretation (separate from findings): " + (analysis["ai_summary"]["text"] or ""), small))
    story.append(_p("Missing or pending evidence:", small))
    story.append(_p("\n".join("• " + m for m in analysis["missing_evidence"]) or "Nothing flagged.", small))

    story.append(heading("Next steps – report your incident"))
    story.append(_p("• Call the national cyber-crime helpline 1930 immediately if money was lost recently.\n"
                    "• Report on the official National Cyber Crime Reporting Portal: https://cybercrime.gov.in/\n"
                    "• Contact your bank / payment provider at once to report the transaction.\n"
                    "• You can use this report and the evidence package while filing. TRUSTNET AI does not file complaints, "
                    "freeze accounts or guarantee recovery.", body))

    story.append(heading("Limitations and disclaimers"))
    story.append(_p("\n".join("• " + l for l in analysis["limitations"]) +
                    "\n• Allegations are not findings. Matches or shared identifiers do not establish identity, coordination or guilt."
                    "\n• TRUSTNET AI has no access to bank, telecom, police or government databases."
                    "\n• Statuses and scores are for case preparation only and are not official.", body))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFillColor(NAVY)
        canvas.rect(0, A4[1] - 6 * mm, A4[0], 6 * mm, stroke=0, fill=1)
        canvas.setFillColor(CYAN)
        canvas.rect(0, A4[1] - 6.8 * mm, A4[0], 0.8 * mm, stroke=0, fill=1)
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#64748b"))
        canvas.drawString(18 * mm, 10 * mm, f"{TITLE}  |  {inc['reference']}")
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                            bottomMargin=18 * mm, title=TITLE, author="TRUSTNET AI")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
