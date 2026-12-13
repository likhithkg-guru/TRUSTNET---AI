# TRUSTNET AI
**Unified Financial Fraud Prevention, Detection, Investigation & Evidence Intelligence Platform**
*Prevent Before Fraud. Investigate After Fraud. Reveal the Pattern.*

## 1. Overview
TRUSTNET AI is a Flask + SQLite platform with two modules connected by one shared intelligence database and an interactive relationship graph:
**Before Fraud** (check a UPI ID, phone number, URL, message or QR code before paying) and **After Fraud** (guided case registration, evidence centre with OCR / transcription / video frames, case correlation, deepfake screening, PDF report and a hashed evidence ZIP). It is a hackathon prototype: all demo data is synthetic, it has no access to bank, telecom, police or government databases, and it never files complaints on the user's behalf.

## 2. Problem statement
Victims lose time (and often money) because evidence is scattered across screenshots, chats and call recordings, and people paying a stranger have no quick way to see whether an identifier has been reported before. Reports that reach the official channels are frequently incomplete.

## 3. Proposed solution
* **Before payment:** transparent, explainable checks against a shared report database, QR decoding, URL/message pattern analysis.
* **After fraud:** a guided case, automatic extraction of identifiers from every kind of evidence, correlation with other reports, a deepfake/media-authenticity screen, and a downloadable PDF + evidence package that the victim takes to **1930 / https://cybercrime.gov.in/** and their bank.
* **Pattern view:** a large interactive graph showing which reports share identifiers (leads, never proof of guilt).

## 4. Architecture
```
Browser (HTML/CSS/JS, Cytoscape.js, canvas intro + 3D view)
   │  JSON / multipart + CSRF
Flask routes (main · before · after · graph · media)
   │
modules/  identifier_extractor · risk_analyzer · url_analyzer · message_analyzer · qr_scanner
          ocr_engine · media_processor · deepfake_analyzer · incident_analyzer
          relationship_graph · report_generator · package_builder · intel_sources · gemini_client
   │
SQLite (SQLAlchemy): Incident · Evidence · Identifier · IncidentIdentifier · HistoricalMatch · Relationship
                     AnalysisResult · CaseNote · CasePackage · AuditLog      (database/migrate.py upgrades old DBs in place)
uploads/<case>/  originals (random names) + previews/ (generated frames)      reports/  generated PDF + ZIP
```
**Data sources are kept separate and labelled** (see Settings page): (1) TRUSTNET AI's own report database (user + synthetic demo records), (2) optional external reputation provider (Google Safe Browsing, needs key + `EXTERNAL_LOOKUPS=1`), (3) optional Gemini interpretation (needs key, only on button press, redacted text). There is no integration with any private government complaint database and none is claimed. Provenance shown everywhere: *User-provided statement · OCR/transcription result · Database match · Direct evidence (QR decode) · AI-generated interpretation*.

## 5. Features
* **Before Fraud:** UPI, phone, URL, message analyzers; **QR Intelligence** with preview, decoded fields, extracted UPI/URL, matching reports (dates, summaries), risk indicators, precautions; optional Gemini explanation (separate, labelled).
* **After Fraud:** 4-step wizard with **drafts** (save/resume), 12 incident categories, optional personal data; **Evidence Center** for images, PDF, audio, video, pasted WhatsApp/SMS/email/notes; OCR (Tesseract), PDF text (+ scanned-page OCR), QR decoding inside images, video frame sampling + OCR, audio transcription (faster-whisper) with **user-correctable transcripts**; SHA-256 for every original; originals never modified.
* **Case intelligence:** identifiers linked to the evidence they came from, cross-evidence corroboration, leads, timeline with source labels, missing-evidence list, rule-based summary, optional AI summary.
* **Deepfake & Media Authenticity:** explainable heuristic pipeline (see limits); categories *Potential manipulation indicators detected / No strong indicators detected by the implemented checks / Inconclusive*; no percentages.
* **Package:** branded PDF + `TRUSTNET_CASE_PACKAGE.zip` (report, originals by type, OCR/transcripts, identifiers.json, timeline, analysis, case_metadata.json, evidence_manifest.csv, integrity_hashes.txt). Prominent download buttons and a **Next Steps** panel (1930, official portal link opened with `rel="noopener noreferrer"`, contact your bank).
* **Intelligence Network:** Cytoscape.js graph (zoom/pan/drag, search, filters by type/date/identifier, shortest path, cluster highlight, collapse/expand, edge labels, masking, full screen, 2D↔3D view), node inspector, intelligence summary (frequent indicators, clusters, patterns, emerging, timeline). Victim names/contacts are never in the graph payload.
* **Case management, Reports & Evidence, History, Settings** (integration status, retention, deletion), command-center dashboard with cinematic skippable intro (shown once per session).

## 6. Technology stack
Python 3.11+ · Flask, Flask-SQLAlchemy, Flask-WTF (CSRF) · SQLite · OpenCV (headless, 4.x) · Pillow · pytesseract/Tesseract · pypdf + pypdfium2 · NetworkX · ReportLab · optional faster-whisper + imageio-ffmpeg · Cytoscape.js (vendored in `static/vendor`) · plain JS/CSS/Canvas (no CDN, works offline).

## 7. Installation (Windows, VS Code)
```bat
python -m venv venv
venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -r requirements-optional.txt     :: optional: transcription + ffmpeg
copy .env.example .env
python seed_demo_data.py
python app.py
```
Open **http://127.0.0.1:5000**. If PowerShell blocks activation: `Set-ExecutionPolicy -Scope Process Bypass`.
Tesseract (for screenshot OCR): install the UB Mannheim build, then set `TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe` in `.env`. Settings shows what was found.
**Upgrading from the first TRUSTNET AI version:** just run it – `database/migrate.py` adds the new columns/tables and keeps your data.

## 8. Configuration (`.env`)
See `.env.example`: `SECRET_KEY`, `TESSERACT_CMD`, `FFMPEG_CMD`, `WHISPER_MODEL`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `SAFE_BROWSING_API_KEY`, `EXTERNAL_LOOKUPS`, `RETENTION_DAYS`, rate limits. **No key is required to start the app.**

## 9. Demo instructions
1. Dashboard (skip the intro with the button/Esc) → live stats and the network preview.
2. **Before Fraud → UPI** `demo.refund.desk@fakebank` (Very High), `demo.lottery.win@fakebank` (Low), `demo.clean.merchant@fakebank` (no match). **QR Intelligence:** make a QR containing `upi://pay?pa=demo.refund.desk@fakebank&pn=Refund%20Desk&am=99` and upload it. **Message:** use "Insert a sample message".
3. **After Fraud:** fill the wizard (try *Save draft*, reload, resume) → submit → Evidence Center: upload a transaction screenshot, a QR image, a short video; paste a WhatsApp chat. Open an item to correct its text. → **Case Intelligence → Run analysis** → **Package & Next Steps → Generate** → download PDF and ZIP.
4. **Deepfake Analysis:** upload a video (optionally attach to the case).
5. **Intelligence Network:** search `demo.refund.desk`, click nodes, shift-click two nodes for the shortest path, toggle 3D.
6. Settings → delete demo/your data.

## 10. API
See [`docs/API.md`](docs/API.md).

## 11. Testing – what was and was not verified
Verified in development: `python -m pytest -q` (24 tests: parsing, normalisation, matching, scoring, drafts, validation, access control, paste/correct provenance, media validation, video frames, deepfake endpoint, ZIP structure + hash verification, graph privacy, schema upgrade, QR-in-image, pages) and a headless-Chromium run of the main flows on Linux (checks, QR upload, wizard + draft, evidence upload incl. real Tesseract OCR, analysis, PDF/ZIP downloads, graph search/filters/cluster/3D toggle, deepfake page, mobile layouts without horizontal overflow, no console errors).
**Not verified:** running on Windows; live Gemini and Safe Browsing calls (no keys/network available – the code paths, error handling and fallbacks are tested, the successful API response path is not); speech-to-text transcription with a real model (needs a model download – transcription returns a clear "unavailable" status without it); detection quality of the deepfake heuristics on real manipulated media (only synthetic clips were used).

## 12. Limitations
* **Deepfake analysis is heuristic, not a trained detector.** It measures face/background sharpness and noise consistency, face-region flicker, face-box jitter, frozen frames, scene cuts, metadata and (with ffmpeg) lip-motion/audio correlation. It can produce false positives and negatives, does no synthetic-speech detection, never identifies a person or voice, and reports a category, never a probability. Needs OpenCV 4.x (face-detector file) – otherwise it says *Inconclusive*.
* OCR/transcripts can be wrong; extracted values are unverified candidates. Scanned-PDF OCR covers the first 5 pages; video OCR samples 8 frames.
* Scores are transparent heuristics over a small local database – not fraud probabilities. "No match" never means "safe".
* SHA-256 hashes show a file is unchanged since upload; they are **not** legal chain-of-custody certification.
* Case statuses describe your preparation only; nothing is submitted to any authority. Prototype security: anonymous per-browser sessions, in-memory rate limiting, local SQLite, no encryption at rest (see Settings for the production list).
* Gemini and Safe Browsing send data to Google when you enable them.

## 13. Future enhancements
Authentication + roles, PostgreSQL, background workers for OCR/video/transcription, a trained media-forensics model and synthetic-speech detector, moderator-verified reports, consented bank/NPCI intelligence feeds, regional-language OCR/ASR, tamper-evident hash-chained audit trail, native WebGL network view.

## Project layout
`app.py · config.py · seed_demo_data.py · database/{models,migrate,db}.py · modules/*.py · routes/{main,before,after,graph,media}_routes.py · templates/ · static/{css,js,vendor} · tests/ · docs/API.md`
