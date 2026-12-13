"""Intelligence-data architecture: every data source is separate and its provenance is always reported.

Sources
  1. TRUSTNET AI's own report database  (local; user-submitted + clearly labelled synthetic demo data)
  2. Configurable external reputation providers (optional, API key required, OFF by default):
       - Google Safe Browsing v4 (URL reputation)
  3. Optional Google Gemini analysis (see gemini_client.py) - an *interpretation* layer, never a data source.

There is NO integration with any private government or police complaint database, and none is claimed.
"""
import json
import urllib.error
import urllib.request

SAFE_BROWSING_URL = "https://safebrowsing.googleapis.com/v4/threatMatches:find"


def source_catalog(cfg):
    """Describe each source and whether it is active (shown on the Settings page and in reports)."""
    return [
        {"id": "local_reports", "name": "TRUSTNET AI report database", "type": "local database",
         "active": True, "needs_key": False,
         "note": "User-submitted incidents plus synthetic demo records (labelled). Not official data."},
        {"id": "safe_browsing", "name": "Google Safe Browsing (URL reputation)", "type": "external reputation",
         "active": bool(cfg.get("SAFE_BROWSING_API_KEY")) and bool(cfg.get("EXTERNAL_LOOKUPS")),
         "needs_key": True,
         "note": "Needs SAFE_BROWSING_API_KEY and EXTERNAL_LOOKUPS=1. Sends the checked URL to Google."},
        {"id": "gemini", "name": "Google Gemini (AI explanation)", "type": "AI interpretation",
         "active": bool(cfg.get("GEMINI_API_KEY")), "needs_key": True,
         "note": "Needs GEMINI_API_KEY. Used only when you press an AI button; sends redacted case text to Google."},
        {"id": "official_complaints", "name": "Government / police complaint databases", "type": "not available",
         "active": False, "needs_key": False,
         "note": "No public API exists for these. TRUSTNET AI does not access them and never claims to."},
    ]


def check_url_reputation(url, cfg):
    """Return a provenance-labelled reputation result, or an honest 'not queried' result."""
    res = {"source": "Google Safe Browsing", "queried": False, "matches": [], "note": None}
    if not cfg.get("EXTERNAL_LOOKUPS"):
        res["note"] = "External lookups are disabled (EXTERNAL_LOOKUPS=0). The URL was not sent anywhere."
        return res
    key = cfg.get("SAFE_BROWSING_API_KEY")
    if not key:
        res["note"] = "No SAFE_BROWSING_API_KEY configured; reputation not checked."
        return res
    body = {"client": {"clientId": "trustnet-ai", "clientVersion": "2.0"},
            "threatInfo": {"threatTypes": ["MALWARE", "SOCIAL_ENGINEERING", "UNWANTED_SOFTWARE"],
                           "platformTypes": ["ANY_PLATFORM"], "threatEntryTypes": ["URL"],
                           "threatEntries": [{"url": url}]}}
    req = urllib.request.Request(f"{SAFE_BROWSING_URL}?key={key}", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as r:  # sends the URL string only; never fetches the URL
            data = json.loads(r.read().decode())
        res["queried"] = True
        res["matches"] = [m.get("threatType") for m in data.get("matches", [])]
        res["note"] = ("Google reports a match for this URL." if res["matches"] else
                       "No match in Safe Browsing. This does not mean the URL is safe.")
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        res["note"] = f"Reputation lookup failed ({exc.__class__.__name__}); no external result."
    return res
