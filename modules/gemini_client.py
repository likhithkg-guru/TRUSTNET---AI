"""Optional Google Gemini integration (REST generateContent). Off unless GEMINI_API_KEY is set.

Privacy: callers pass already-redacted text; the key is sent only in the x-goog-api-key header and never logged.
Output is ALWAYS labelled 'AI-generated interpretation' and kept separate from rule-based findings and DB matches.
Gemini has no access to any complaint database; it only sees the text we send.
"""
import json
import urllib.error
import urllib.request

ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

SYSTEM_RULES = (
    "You help a fraud victim understand their case. Use ONLY the facts supplied below. Do not invent facts, "
    "records, names or legal conclusions. Do not call any person a criminal; a shared identifier is only an "
    "investigative lead, not proof. Say clearly when information is missing. Do not claim access to any police or "
    "government database. Keep answers concise and in plain language.")


def available(cfg):
    return bool(cfg.get("GEMINI_API_KEY"))


def generate(prompt, cfg, max_chars=12000):
    """Returns dict(ok, text, model, error). Never raises."""
    if not available(cfg):
        return {"ok": False, "text": None, "model": None,
                "error": "Gemini is not configured. Set GEMINI_API_KEY in .env to enable AI explanations."}
    model = cfg.get("GEMINI_MODEL", "gemini-3.5-flash")
    body = {"systemInstruction": {"parts": [{"text": SYSTEM_RULES}]},
            "contents": [{"role": "user", "parts": [{"text": prompt[:max_chars]}]}],
            "generationConfig": {"temperature": 0.2, "maxOutputTokens": 900}}
    req = urllib.request.Request(ENDPOINT.format(model=model), data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "x-goog-api-key": cfg["GEMINI_API_KEY"]}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            data = json.loads(r.read().decode())
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts).strip()
        if not text:
            return {"ok": False, "text": None, "model": model, "error": "Gemini returned an empty response."}
        return {"ok": True, "text": text, "model": model, "error": None}
    except urllib.error.HTTPError as exc:
        return {"ok": False, "text": None, "model": model,
                "error": f"Gemini request failed (HTTP {exc.code}). Check the API key, model name and quota."}
    except (urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError, OSError) as exc:
        return {"ok": False, "text": None, "model": model, "error": f"Gemini request failed ({exc.__class__.__name__})."}


def build_case_prompt(analysis):
    """Compact, redacted facts for a case summary prompt."""
    inc = analysis["incident"]
    lines = [f"Task: write a short case summary and suggest next investigative steps for the victim.",
             f"Category: {inc['category']}", f"Description (user-provided): {inc['description'][:1500]}",
             f"Loss amount: {analysis['transaction']['amount']}"]
    lines.append("Identifiers (with provenance):")
    for i in analysis["identifiers"][:25]:
        lines.append(f"- {i['type_label']} {i['value']} | provenance: {i['provenance']} | "
                     f"also in other reports: {', '.join(m['reference'] for m in i['matches']) or 'none'}")
    lines.append("Missing evidence: " + "; ".join(analysis["missing_evidence"]) if analysis["missing_evidence"]
                 else "Missing evidence: none flagged")
    return "\n".join(lines)


def build_message_prompt(text, findings):
    return ("Task: explain in simple terms why this message may be a scam, comparing it with well-known fraud "
            "patterns. Mention uncertainty.\nMessage:\n" + text[:2000] + "\nRule-based findings: "
            + "; ".join(f['name'] for f in findings))
