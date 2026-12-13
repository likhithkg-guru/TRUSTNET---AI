"""Evidence validation and text extraction (Tesseract OCR, PDF text, plain text).

Nothing here executes uploaded content. Extracted text is untrusted, unverified data.
"""
import io
import os
import uuid
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.utils import secure_filename

Image.MAX_IMAGE_PIXELS = 40_000_000
MAX_TEXT_CHARS = 100_000
MAX_PDF_PAGES = 30
MAX_OCR_PDF_PAGES = 5

TYPE_BY_EXT = {"png": "image", "jpg": "image", "jpeg": "image", "pdf": "pdf", "txt": "text", "csv": "text",
               "wav": "audio", "mp3": "audio", "m4a": "audio", "ogg": "audio",
               "mp4": "video", "mov": "video", "webm": "video"}


class EvidenceError(ValueError):
    """Raised for invalid evidence uploads (user-facing message)."""


def validate_evidence(filename: str, data: bytes, allowed_ext, max_bytes: int, max_by_kind=None):
    """Validate extension, size and *actual* content type. Returns (safe_name, ext, kind)."""
    safe = secure_filename(filename or "")
    if not safe or "." not in safe:
        raise EvidenceError("File has no valid name or extension.")
    ext = safe.rsplit(".", 1)[1].lower()
    if ext not in allowed_ext:
        raise EvidenceError(f"File type .{ext} is not allowed. Allowed: {', '.join(sorted(allowed_ext))}.")
    if not data:
        raise EvidenceError("File is empty.")
    max_bytes = (max_by_kind or {}).get(TYPE_BY_EXT[ext], max_bytes)
    if len(data) > max_bytes:
        raise EvidenceError(f"File is larger than the {max_bytes // (1024 * 1024)} MB limit for .{ext} files.")
    head = data[:16]
    if ext == "wav" and not (head[:4] == b"RIFF" and data[8:12] == b"WAVE"):
        raise EvidenceError("File content is not a real WAV audio file.")
    if ext == "mp3" and not (head[:3] == b"ID3" or (head[0] == 0xFF and (head[1] & 0xE0) == 0xE0)):
        raise EvidenceError("File content is not a real MP3 audio file.")
    if ext == "ogg" and head[:4] != b"OggS":
        raise EvidenceError("File content is not a real OGG audio file.")
    if ext in ("m4a", "mp4", "mov") and data[4:8] != b"ftyp" and data[4:8] not in (b"moov", b"wide", b"mdat", b"free"):
        raise EvidenceError(f"File content is not a real .{ext} media file.")
    if ext == "webm" and head[:4] != b"\x1a\x45\xdf\xa3":
        raise EvidenceError("File content is not a real WebM video.")
    if ext == "png" and not head.startswith(b"\x89PNG\r\n\x1a\n"):
        raise EvidenceError("File content is not a real PNG image.")
    if ext in ("jpg", "jpeg") and not head.startswith(b"\xff\xd8\xff"):
        raise EvidenceError("File content is not a real JPEG image.")
    if ext == "pdf" and not data.lstrip()[:5] == b"%PDF-":
        raise EvidenceError("File content is not a real PDF.")
    if ext in ("txt", "csv"):
        if b"\x00" in data[:4096]:
            raise EvidenceError("File looks binary, not text.")
        try:
            data[:65536].decode("utf-8")
        except UnicodeDecodeError:
            try:
                data[:65536].decode("latin-1")
            except UnicodeDecodeError:
                raise EvidenceError("Text file encoding is not supported.")
    if TYPE_BY_EXT[ext] == "image":
        try:
            Image.open(io.BytesIO(data)).verify()
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError, SyntaxError):
            raise EvidenceError("Image is corrupted or unreadable.")
    return safe, ext, TYPE_BY_EXT[ext]


def store_file(upload_root: str, incident_id: int, data: bytes, ext: str):
    """Write bytes under uploads/<incident_id>/<uuid>.<ext>; returns (stored_filename, absolute path)."""
    folder = Path(upload_root).resolve() / str(int(incident_id))
    folder.mkdir(parents=True, exist_ok=True)
    stored = f"{uuid.uuid4().hex}.{ext}"
    path = (folder / stored).resolve()
    if folder not in path.parents:  # path traversal guard
        raise EvidenceError("Invalid storage path.")
    path.write_bytes(data)
    return stored, str(path)


def configure_tesseract(cmd):
    import pytesseract
    if cmd:
        pytesseract.pytesseract.tesseract_cmd = cmd
    return pytesseract


def tesseract_status(cmd=None):
    """Return (available, version_or_message)."""
    try:
        pt = configure_tesseract(cmd)
        return True, str(pt.get_tesseract_version())
    except Exception as exc:  # TesseractNotFoundError and friends
        return False, ("Tesseract OCR not found. Install it and set TESSERACT_CMD in .env. "
                       f"({exc.__class__.__name__})")


def _ocr_image(img: Image.Image, cmd):
    pt = configure_tesseract(cmd)
    img = ImageOps.exif_transpose(img).convert("L")
    if max(img.size) < 1200:
        img = img.resize((img.width * 2, img.height * 2), Image.LANCZOS)
    img = ImageOps.autocontrast(img)
    data = pt.image_to_data(img, output_type=pt.Output.DICT)
    words, confs = [], []
    for txt, conf in zip(data["text"], data["conf"]):
        try:
            c = float(conf)
        except (TypeError, ValueError):
            continue
        if txt.strip() and c >= 0:
            confs.append(c)
    text = pt.image_to_string(img)
    return text, (sum(confs) / len(confs) if confs else None)


def process_file(path: str, kind: str, tesseract_cmd=None, ctx=None) -> dict:
    """Extract text. Returns dict(status, text, confidence, method, error).

    status: processed | no_text | ocr_unavailable | failed
    """
    res = {"status": "failed", "text": "", "confidence": None, "method": None, "error": None}
    try:
        if kind in ("audio", "video"):
            from . import media_processor
            ctx = dict(ctx or {})
            ctx.setdefault("tesseract_cmd", tesseract_cmd)
            return (media_processor.process_audio if kind == "audio" else media_processor.process_video)(path, ctx)
        if kind == "text":
            raw = Path(path).read_bytes()[:500_000]
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                text = raw.decode("latin-1")
            res.update(text=text[:MAX_TEXT_CHARS], method="plain text read")
        elif kind == "image":
            res["method"] = "Tesseract OCR"
            with Image.open(path) as img:
                text, conf = _ocr_image(img, tesseract_cmd)
            res.update(text=text[:MAX_TEXT_CHARS], confidence=conf)
        elif kind == "pdf":
            res.update(_process_pdf(path, tesseract_cmd))
            if res["status"] in ("ocr_unavailable", "failed") and not res["text"]:
                return res
        else:
            res["error"] = "Unsupported evidence kind."
            return res
    except Exception as exc:
        name = exc.__class__.__name__
        if name == "TesseractNotFoundError" or "tesseract is not installed" in str(exc).lower():
            res.update(status="ocr_unavailable",
                       error="Tesseract OCR is not installed or TESSERACT_CMD is wrong. "
                             "Install Tesseract and set TESSERACT_CMD in .env, then press 'Reprocess'.")
        else:
            res.update(status="failed", error=f"Processing error: {name}")
        return res
    if res["status"] == "failed":  # nothing set an explicit status above
        res["status"] = "processed" if res["text"].strip() else "no_text"
        if res["status"] == "no_text" and not res["error"]:
            res["error"] = "No readable text was found in this file."
    return res


def _process_pdf(path: str, cmd) -> dict:
    from pypdf import PdfReader
    reader = PdfReader(path)
    if reader.is_encrypted:
        return {"status": "failed", "error": "Encrypted PDFs are not supported.", "text": "", "method": "pypdf"}
    parts = []
    for page in reader.pages[:MAX_PDF_PAGES]:
        parts.append(page.extract_text() or "")
    text = "\n".join(parts).strip()
    if text:
        return {"status": "processed", "text": text[:MAX_TEXT_CHARS], "method": "PDF text extraction (pypdf)",
                "confidence": None, "error": None}
    # Scanned PDF: render first pages with pypdfium2 and OCR them.
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return {"status": "no_text", "text": "", "method": "pypdf", "confidence": None,
                "error": "No embedded text; scanned-PDF OCR needs pypdfium2. Upload page screenshots instead."}
    pdf = pdfium.PdfDocument(path)
    ocr_parts, confs = [], []
    for i in range(min(len(pdf), MAX_OCR_PDF_PAGES)):
        img = pdf[i].render(scale=2).to_pil()
        t, c = _ocr_image(img, cmd)
        ocr_parts.append(t)
        if c is not None:
            confs.append(c)
    text = "\n".join(ocr_parts).strip()
    return {"status": "processed" if text else "no_text", "text": text[:MAX_TEXT_CHARS],
            "method": f"Tesseract OCR on rendered PDF pages (first {min(len(pdf), MAX_OCR_PDF_PAGES)})",
            "confidence": (sum(confs) / len(confs)) if confs else None,
            "error": None if text else "No readable text was found in this file."}
