"""QR decoding (OpenCV) and UPI payload parsing. Never opens or follows decoded content."""
from urllib.parse import parse_qs, urlsplit, unquote

import cv2
import numpy as np
from PIL import Image, UnidentifiedImageError
import io

Image.MAX_IMAGE_PIXELS = 40_000_000


class QRError(Exception):
    """User-facing QR processing error."""


def _magic_ok(data: bytes) -> bool:
    return (data.startswith(b"\x89PNG\r\n\x1a\n") or data.startswith(b"\xff\xd8\xff")
            or data[:2] == b"BM" or (data[:4] == b"RIFF" and data[8:12] == b"WEBP"))


def decode_qr_bytes(data: bytes) -> str:
    """Decode a QR image from bytes. Raises QRError with a clear message."""
    if not data:
        raise QRError("The uploaded file is empty.")
    if not _magic_ok(data):
        raise QRError("The file is not a valid PNG, JPG, BMP or WEBP image.")
    try:
        Image.open(io.BytesIO(data)).verify()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, SyntaxError):
        raise QRError("The image could not be read. It may be corrupted or too large.")
    arr = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if arr is None:
        raise QRError("The image could not be decoded.")

    detector = cv2.QRCodeDetector()
    gray = cv2.cvtColor(arr, cv2.COLOR_BGR2GRAY)
    candidates = [arr, gray]
    h, w = gray.shape[:2]
    if max(h, w) < 1000:
        candidates.append(cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC))
    if max(h, w) > 1600:
        s = 1200 / max(h, w)
        candidates.append(cv2.resize(gray, None, fx=s, fy=s, interpolation=cv2.INTER_AREA))
    candidates.append(cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                            cv2.THRESH_BINARY, 31, 10))
    # add a white border (quiet zone) which often helps tightly-cropped QR images
    candidates.append(cv2.copyMakeBorder(gray, 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=255))
    for img in candidates:
        try:
            text, _, _ = detector.detectAndDecode(img)
        except cv2.error:
            continue
        if text:
            return text
    raise QRError("No readable QR code was found in the image.")


def parse_payload(payload: str) -> dict:
    """Classify a decoded payload and parse UPI fields when present.

    Returns: {kind, raw, fields, warnings, upi_id}
      kind: 'upi' | 'upi_other' | 'url' | 'text'
    """
    raw = (payload or "").strip()
    result = {"kind": "text", "raw": raw[:2000], "fields": {}, "warnings": [], "upi_id": None}
    low = raw.lower()
    if low.startswith("upi://"):
        parts = urlsplit(raw)
        action = (parts.netloc or "").lower()
        if action != "pay":
            result["kind"] = "upi_other"
            result["warnings"].append(
                f"UPI action '{action or 'unknown'}' is not a standard pay request and is not analysed here.")
            return result
        q = {k.lower(): unquote(v[0]) for k, v in parse_qs(parts.query, keep_blank_values=True).items() if v}
        result["kind"] = "upi"
        labels = {"pa": "Payee UPI ID", "pn": "Payee name", "am": "Amount", "cu": "Currency",
                  "tn": "Transaction note", "mc": "Merchant category code", "tr": "Transaction reference",
                  "url": "Reference URL"}
        result["fields"] = {k: {"label": labels.get(k, k), "value": v[:300]} for k, v in q.items()}
        pa = q.get("pa", "").strip()
        if not pa:
            result["warnings"].append("The QR contains a UPI payment link but no payee UPI ID (pa).")
        else:
            result["upi_id"] = pa
        am = q.get("am")
        if am:
            try:
                if float(am) <= 0:
                    raise ValueError
            except ValueError:
                result["warnings"].append("The amount field is not a valid positive number.")
        if q.get("cu") and q["cu"].upper() != "INR":
            result["warnings"].append("Currency is not INR, which is unusual for UPI.")
        return result
    if low.startswith(("http://", "https://")):
        result["kind"] = "url"
        result["warnings"].append("The QR contains a web link, not a UPI payment. It was NOT opened.")
        return result
    result["warnings"].append("The QR decoded successfully but does not contain a UPI payment link.")
    return result
