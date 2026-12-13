"""Explainable rule-based analysis of suspicious messages (SMS / WhatsApp / email text)."""
import re

from .identifier_extractor import extract_identifiers
from .url_analyzer import analyze_url

RULES = [
    ("Request for OTP / PIN / credentials", 30,
     r"\b(?:(?:otp|one[- ]time (?:password|pin)|upi pin|mpin|cvv|card number|password)\b.{0,40}\b(?:share|send|tell|provide|enter|confirm|forward)"
     r"|(?:share|send|tell|provide|enter|confirm|forward)\b.{0,40}\b(?:otp|one[- ]time|upi pin|mpin|cvv|card number|password))",
     "Genuine banks and UPI apps never ask you to share an OTP, PIN, CVV or password."),
    ("Urgency / time pressure", 12,
     r"\b(?:urgent(?:ly)?|immediately|within \d+ ?(?:hours?|hrs?|minutes?|mins?)|last (?:chance|warning)|"
     r"expires? (?:today|soon|in)|act now|right now|today only)\b",
     "Scammers create time pressure so you act before thinking."),
    ("Account block / suspension threat", 20,
     r"\b(?:account|card|sim|number|kyc|upi)\b.{0,40}\b(?:block(?:ed)?|suspend(?:ed)?|deactivat(?:ed)?|freez(?:e|ing)|"
     r"expire[ds]?|closed|terminated)\b",
     "Threatening to block an account is a common way to push people into clicking a link or sharing details."),
    ("Authority / brand impersonation", 10,
     r"\b(?:rbi|reserve bank|sbi|hdfc|icici|axis bank|npci|income tax|customs|police|cbi|trai|"
     r"electricity board|courier|bank (?:officer|manager)|customer care|support team)\b",
     "Messages often claim to come from a bank, regulator or government body. Verify through official channels."),
    ("Prize / reward / cashback lure", 15,
     r"\b(?:lottery|lucky draw|you (?:have )?won|prize|cashback|reward|congratulations)\b",
     "Unexpected prizes are a classic lure, usually followed by a request for a 'fee'."),
    ("Upfront fee or advance payment", 20,
     r"\b(?:pay|send|transfer|deposit)\b.{0,30}\b(?:fee|charges?|deposit|registration|processing|tax|advance)\b",
     "Being asked to pay a fee to receive money, a job or a refund is a strong scam pattern."),
    ("Collect request / 'scan to receive money'", 25,
     r"\b(?:(?:approve|accept)\b.{0,30}\b(?:request|collect|mandate)|scan\b.{0,25}\b(?:qr|code)\b.{0,30}\b(?:receive|refund|get money|credit))",
     "Receiving money never requires you to approve a request, scan a QR code or enter your UPI PIN."),
    ("Remote-access / app install request", 25,
     r"\b(?:anydesk|teamviewer|quicksupport|screen[- ]?shar\w*|install\b.{0,15}\b(?:app|apk)|\.apk)\b",
     "Remote-access tools can let someone see or control your phone and banking apps."),
    ("Legal / penalty threat", 15,
     r"\b(?:arrest|legal action|fir|court|penalty|fine|police case|disconnect(?:ed|ion)?)\b",
     "Threats of arrest or penalties are used to frighten people into paying."),
]
_COMPILED = [(n, w, re.compile(p, re.I), why) for n, w, p, why in RULES]


def analyze_message(text: str) -> dict:
    """Return {'rule_score', 'findings', 'identifiers', 'url_findings'}. Raises ValueError on empty text."""
    text = (text or "").strip()
    if not text:
        raise ValueError("Message text is empty.")
    if len(text) > 5000:
        raise ValueError("Message is too long (max 5000 characters).")
    findings = []
    for name, weight, rx, why in _COMPILED:
        phrases = []
        for m in rx.finditer(text):
            p = m.group(0).strip()
            if p and p not in phrases:
                phrases.append(p[:90])
        if phrases:
            findings.append({"name": name, "points": weight, "phrases": phrases[:3], "explanation": why})
    ids = extract_identifiers(text)
    url_findings = []
    for u in ids["url"]:
        try:
            r = analyze_url(u)
        except ValueError:
            continue
        pts = 8 + min(17, round(r["indicator_score"] * 0.25))
        url_findings.append({"url": u, "points": pts, "indicators": r["indicators"]})
    if url_findings:
        findings.append({"name": "Contains link(s)", "points": max(f["points"] for f in url_findings),
                         "phrases": [f["url"][:90] for f in url_findings[:3]],
                         "explanation": "Links in unsolicited messages should not be opened. The message was not fetched or followed."})
    score = min(100, sum(f["points"] for f in findings))
    return {"rule_score": score, "findings": findings, "identifiers": ids, "url_findings": url_findings}
