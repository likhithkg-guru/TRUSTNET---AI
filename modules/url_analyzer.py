"""Static, explainable URL structure analysis. Never fetches or opens the URL."""
import re
from urllib.parse import urlsplit, unquote

from .identifier_extractor import normalize_url

SUSPICIOUS_TLDS = {"zip", "top", "xyz", "click", "country", "gq", "tk", "ml", "ga", "cf", "work", "support",
                   "icu", "rest", "buzz", "cam", "monster", "link"}
SHORTENERS = {"bit.ly", "tinyurl.com", "t.co", "goo.gl", "is.gd", "cutt.ly", "rb.gy", "tiny.cc", "shorturl.at",
              "ow.ly", "rebrand.ly"}
LURE_WORDS = ["kyc", "verify", "verification", "refund", "secure", "login", "update", "reward", "bonus",
              "claim", "upi", "bank", "wallet", "payment", "lottery", "offer", "support", "helpdesk"]
BRANDS = ["sbi", "hdfc", "icici", "axis", "kotak", "paytm", "phonepe", "gpay", "googlepay", "bhim", "npci",
          "amazon", "flipkart", "irctc", "uidai", "aadhaar", "incometax"]
SENSITIVE_PATH = ["otp", "pin", "password", "cvv", "login", "signin", "verify", "kyc"]
_IPV4 = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")
_SECOND_LEVEL = {"co", "com", "org", "net", "gov", "ac", "edu", "nic"}


def registered_domain(host: str) -> str:
    labels = host.split(".")
    if len(labels) >= 3 and labels[-2] in _SECOND_LEVEL and len(labels[-1]) == 2:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def analyze_url(raw: str) -> dict:
    """Return {'normalized', 'host', 'indicators': [{name, points, explanation, evidence}], 'indicator_score'}."""
    normalized = normalize_url(raw)  # raises ValueError if malformed
    s = raw.strip()
    probe = s if re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://", s) else "http://" + s
    parts = urlsplit(probe)
    host = (parts.hostname or "").lower()
    path_q = unquote((parts.path or "") + ("?" + parts.query if parts.query else "")).lower()
    ind = []

    def add(name, pts, why, ev=""):
        ind.append({"name": name, "points": pts, "explanation": why, "evidence": ev})

    if parts.scheme == "http":
        add("No HTTPS", 10, "The link does not use HTTPS, so the connection is not encrypted.", "http://")
    if _IPV4.match(host):
        add("IP address as host", 25, "Legitimate payment and bank sites rarely use a raw IP address.", host)
    if "@" in (parts.netloc or ""):
        add("'@' in address", 20, "Text before '@' is ignored by browsers and can hide the real destination.",
            parts.netloc)
    if "xn--" in host:
        add("Punycode domain", 20, "Internationalised domains can imitate well-known names with look-alike characters.", host)
    labels = host.split(".")
    if len(labels) > 4:
        add("Many subdomains", 15, "Deep subdomain chains are often used to bury a misleading brand name.", host)
    tld = labels[-1] if labels else ""
    if tld in SUSPICIOUS_TLDS:
        add("Frequently abused TLD", 10, f".{tld} domains are commonly used in low-cost throwaway sites.", "." + tld)
    if len(s) > 100:
        add("Very long URL", 8, "Long URLs can hide the real destination.", f"{len(s)} characters")
    if host.count("-") >= 3:
        add("Many hyphens in host", 8, "Hyphen-heavy host names are a common look-alike pattern.", host)
    if host in SHORTENERS:
        add("URL shortener", 15, "The final destination is hidden behind a shortening service.", host)
    lures = [w for w in LURE_WORDS if w in host]
    if lures:
        add("Lure words in host name", min(20, 8 * len(lures)),
            "Words like KYC, refund or verify in a domain name are common in phishing pages.", ", ".join(lures))
    reg = registered_domain(host) if not _IPV4.match(host) else host
    reg_label = reg.split(".")[0]
    brands = [b for b in BRANDS if b in host and reg_label != b and not reg_label.startswith(b + "bank")]
    if brands:
        add("Possible brand impersonation", 25,
            "A well-known brand name appears in the host name, but the registered domain is different.",
            f"{', '.join(brands)} in {host} (registered domain: {reg})")
    paths = [w for w in SENSITIVE_PATH if w in path_q]
    if paths:
        add("Sensitive words in path/query", 10, "The link path refers to credentials or verification steps.",
            ", ".join(paths))
    if re.search(r"%[0-9a-f]{2}.*%[0-9a-f]{2}.*%[0-9a-f]{2}", parts.path + parts.query, re.I):
        add("Heavy percent-encoding", 5, "Encoded characters can disguise the real content of the link.", "")
    return {"normalized": normalized, "host": host, "indicators": ind,
            "indicator_score": min(100, sum(i["points"] for i in ind))}
