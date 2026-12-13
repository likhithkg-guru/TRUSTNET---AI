"""Normalisation, validation and regex extraction of payment/contact identifiers.

Extracted values are *candidates* found in text. They are never verified facts.
"""
import re
from datetime import datetime
from urllib.parse import urlsplit

ID_TYPES = ("upi", "phone", "url", "email", "txn_ref", "qr")
TYPE_LABELS = {"upi": "UPI ID", "phone": "Phone number", "url": "URL", "email": "Email address",
               "txn_ref": "Transaction reference", "qr": "QR code payload"}

UPI_RE = re.compile(r"^[a-z0-9][a-z0-9._\-]{1,255}@[a-z][a-z0-9]{1,63}$")
EMAIL_RE = re.compile(r"^[a-z0-9._%+\-]+@[a-z0-9\-]+(\.[a-z0-9\-]+)+$")
_CTRL = re.compile(r"[\x00-\x1f\x7f\s]")


# ---------------------------------------------------------------- normalisers
def normalize_upi(raw: str) -> str:
    v = (raw or "").strip().lower()
    if not UPI_RE.match(v):
        raise ValueError("Invalid UPI ID. Expected format: name@provider (for example, name@bank).")
    return v


def normalize_phone(raw: str) -> str:
    s = re.sub(r"[\s\-().]", "", (raw or "").strip())
    if s.startswith("+"):
        s = s[1:]
    if not s.isdigit():
        raise ValueError("Invalid phone number. Use digits only, optionally with +91.")
    if len(s) == 12 and s.startswith("91"):
        s = s[2:]
    elif len(s) == 11 and s.startswith("0"):
        s = s[1:]
    if len(s) != 10 or s[0] not in "6789":
        raise ValueError("Invalid Indian mobile number. Expected 10 digits starting with 6-9 (optionally +91).")
    return "+91" + s


def normalize_url(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        raise ValueError("URL is empty.")
    if len(s) > 2000 or _CTRL.search(s):
        raise ValueError("Malformed URL (too long or contains spaces/control characters).")
    probe = s if re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://", s) else "http://" + s
    try:
        parts = urlsplit(probe)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        raise ValueError("Malformed URL.")
    if parts.scheme.lower() not in ("http", "https"):
        raise ValueError("Only http/https URLs are supported.")
    if not host or ("." not in host and ":" not in host):
        raise ValueError("Malformed URL: no valid host name found.")
    if host.startswith("www."):
        host = host[4:]
    out = host + (f":{port}" if port and port not in (80, 443) else "")
    out += parts.path.rstrip("/")
    if parts.query:
        out += "?" + parts.query
    return out


def normalize_email(raw: str) -> str:
    v = (raw or "").strip().lower()
    if not EMAIL_RE.match(v):
        raise ValueError("Invalid email address.")
    return v


def normalize_txn_ref(raw: str) -> str:
    v = re.sub(r"\s", "", (raw or "")).upper()
    if not re.fullmatch(r"[A-Z0-9]{6,30}", v):
        raise ValueError("Transaction reference must be 6-30 letters/digits.")
    return v


def normalize_qr(raw: str) -> str:
    v = (raw or "").strip()
    if not v or len(v) > 1500:
        raise ValueError("QR payload is empty or too long.")
    return v.lower() if v.lower().startswith("upi://") else v


NORMALIZERS = {"qr": normalize_qr, "upi": normalize_upi, "phone": normalize_phone, "url": normalize_url,
               "email": normalize_email, "txn_ref": normalize_txn_ref}


def normalize(id_type: str, raw: str) -> str:
    if id_type not in NORMALIZERS:
        raise ValueError(f"Unsupported identifier type: {id_type}")
    return NORMALIZERS[id_type](raw)


# ---------------------------------------------------------------- extraction
_EMAIL_FIND = re.compile(r"(?<![\w.+\-])[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
_UPI_FIND = re.compile(r"(?<![\w.+\-@])[A-Za-z0-9][A-Za-z0-9._\-]{1,255}@[A-Za-z][A-Za-z0-9]{1,63}\b(?!\.[A-Za-z0-9])")
_PHONE_FIND = re.compile(r"(?<![\d])(?:\+?91[\s\-]?|0)?([6-9]\d{4}[\s\-]?\d{5})(?!\d)")
_URL_FIND = re.compile(r"(?:https?://|www\.)[^\s<>\"'()]+", re.I)
_TXN_LABELLED = re.compile(
    r"\b(?:UTR|RRN|UPI\s*Ref(?:erence)?(?:\s*No\.?)?|Ref(?:erence)?(?:\s*(?:No|ID|Number)\.?)?|"
    r"Txn(?:\s*(?:ID|No)\.?)?|Transaction\s*(?:ID|No\.?|Number))\s*[:#\-]?\s*([A-Z0-9]{8,22})\b", re.I)
_TXN_12DIGIT = re.compile(r"(?<!\d)(\d{12})(?!\d)")
_AMOUNT = re.compile(r"(?:₹|Rs\.?|INR)\s*([\d,]+(?:\.\d{1,2})?)", re.I)
_DATE_PATTERNS = [
    (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{1,2}):(\d{2}))?\b"), "ymd"),
    (re.compile(r"\b(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})(?:,?\s+(\d{1,2}):(\d{2}))?\b"), "dmy"),
    (re.compile(r"\b(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?,?\s+(\d{4})"
                r"(?:,?\s+(?:at\s+)?(\d{1,2}):(\d{2})(?:\s*([AP]M))?)?", re.I), "dMy"),
]
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep",
                                       "oct", "nov", "dec"], 1)}


def _strip_url(u: str) -> str:
    return u.rstrip(".,;:!?)]}>")


def extract_identifiers(text: str):
    """Return dict of candidate identifiers found in text (normalised, de-duplicated, order kept)."""
    text = text or ""
    found = {t: [] for t in ID_TYPES}

    def add(kind, raw):
        try:
            n = normalize(kind, raw)
        except ValueError:
            return
        if n not in found[kind]:
            found[kind].append(n)

    for m in _URL_FIND.finditer(text):
        add("url", _strip_url(m.group(0)))
    email_spans = []
    for m in _EMAIL_FIND.finditer(text):
        email_spans.append(m.span())
        add("email", m.group(0))
    for m in _UPI_FIND.finditer(text):
        if any(s <= m.start() < e for s, e in email_spans):
            continue
        add("upi", m.group(0))
    phone_spans = []
    for m in _PHONE_FIND.finditer(text):
        phone_spans.append(m.span())
        add("phone", m.group(0))
    for m in _TXN_LABELLED.finditer(text):
        if not re.fullmatch(r"\d{10}", m.group(1)):  # skip bare 10-digit numbers (likely phones)
            add("txn_ref", m.group(1))
    for m in _TXN_12DIGIT.finditer(text):
        if not any(s <= m.start() < e for s, e in phone_spans):
            add("txn_ref", m.group(1))
    return found


def extract_amounts(text: str):
    out = []
    for m in _AMOUNT.finditer(text or ""):
        try:
            v = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        if v not in out:
            out.append(v)
    return out


def extract_dates(text: str):
    """Return list of {'datetime': datetime, 'text': matched text}. Day-first is assumed for dd/mm/yyyy."""
    out = []
    for rx, kind in _DATE_PATTERNS:
        for m in rx.finditer(text or ""):
            try:
                g = m.groups()
                if kind == "ymd":
                    y, mo, d = int(g[0]), int(g[1]), int(g[2])
                    hh, mm = (int(g[3]), int(g[4])) if g[3] else (None, None)
                elif kind == "dmy":
                    d, mo, y = int(g[0]), int(g[1]), int(g[2])
                    hh, mm = (int(g[3]), int(g[4])) if g[3] else (None, None)
                else:
                    d, mo, y = int(g[0]), _MONTHS[g[1][:3].lower()], int(g[2])
                    hh, mm = (int(g[3]), int(g[4])) if g[3] else (None, None)
                    if hh is not None and g[5]:
                        hh = hh % 12 + (12 if g[5].upper() == "PM" else 0)
                if not (1990 <= y <= 2100):
                    continue
                dt = datetime(y, mo, d, hh or 0, mm or 0)
            except (ValueError, KeyError, TypeError):
                continue
            out.append({"datetime": dt, "has_time": hh is not None, "text": m.group(0)})
    seen, uniq = set(), []
    for item in out:
        k = item["datetime"]
        if k not in seen:
            seen.add(k)
            uniq.append(item)
    return uniq


# ---------------------------------------------------------------- secrets guard
_SECRET_PATTERNS = [
    re.compile(r"\b(?:otp|one[\s-]?time[\s-]?(?:password|pin)|upi[\s-]?pin|mpin|cvv|cvc|pin|password|passcode)"
               r"\s*(?:is|was|[:=\-])?\s*[A-Za-z0-9@#$!]{3,}", re.I),
]
_DIGITS_RUN = re.compile(r"(?<!\d)(?:\d[ \-]?){13,19}(?!\d)")


def _luhn(num: str) -> bool:
    total, alt = 0, False
    for ch in reversed(num):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def _card_spans(text):
    for m in _DIGITS_RUN.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn(digits):
            yield m.span()


def contains_secret(text: str) -> bool:
    """True if text looks like it contains an OTP/PIN/CVV/password value or a card number."""
    t = text or ""
    if any(p.search(t) for p in _SECRET_PATTERNS):
        return True
    return any(True for _ in _card_spans(t))


def redact_secrets(text: str) -> str:
    """Mask OTP/PIN/CVV/password values and card-like numbers in stored OCR text."""
    t = text or ""
    spans = sorted(_card_spans(t), reverse=True)
    for s, e in spans:
        t = t[:s] + "[REDACTED CARD NUMBER]" + t[e:]
    return _SECRET_PATTERNS[0].sub(lambda m: re.split(r"[\s:=\-]", m.group(0), maxsplit=1)[0] + " [REDACTED]", t)
