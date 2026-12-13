# TRUSTNET AI – API reference
All mutating requests (POST/PUT/PATCH/DELETE) need the CSRF token from `<meta name="csrf-token">` in header `X-CSRFToken` and the session cookie. Responses are JSON: `{"ok": true, ...}` or `{"ok": false, "error": "..."}`.
Access control: synthetic demo cases are readable by everyone (read-only). Private cases are visible only to the browser session that created them.

## Before Fraud
| Method & path | Body | Returns |
|---|---|---|
| POST `/api/check-upi` | `{upi_id}` | `assessment` (score, band, reasons, matches, related identifiers, sources, limitations, recommendations) |
| POST `/api/check-phone` | `{phone}` | `assessment` |
| POST `/api/check-url` | `{url}` | `assessment` + `external_reputation` (separate provenance; `queried:false` unless enabled) |
| POST `/api/analyze-message` | `{message}` | `assessment` (rule findings, detected phrases, identifiers found + history) |
| POST `/api/scan-qr` | multipart `file` | `qr` (kind, raw payload, UPI fields, notes), `assessment`, `external_reputation` |
| POST `/api/ai/explain` | `{message}` | `local_explanation` (rule-based) + `ai` (Gemini; labelled; error if no key) |

## After Fraud – cases
| Method & path | Notes |
|---|---|
| POST `/api/incidents` | Create. `{draft:true}` needs only `title`. Fields: title, description, category, incident_date, amount, payment_method, bank_name, transaction_date, transaction_reference, suspected_upi/phone/url, suspected_fraudster_info, victim_label, contact_info, other_details |
| PUT `/api/incidents/<id>` | Update a draft or case (`draft:false` submits a draft) |
| GET `/api/incidents`, GET `/api/incidents/<id>` | List / details (+ evidence list) |
| DELETE `/api/incidents/<id>` | Delete case, evidence files, packages |
| PATCH `/api/incidents/<id>/status` | `{case_status}` – preparation status only |
| POST `/api/incidents/<id>/notes`, DELETE `.../notes/<nid>` | Investigation notes |

## Evidence
| Method & path | Notes |
|---|---|
| POST `/api/incidents/<id>/evidence` | multipart `files` (png, jpg, pdf, txt, csv, wav, mp3, m4a, ogg, mp4, mov, webm). Per-file result incl. processing status, identifier count, QR found |
| POST `/api/incidents/<id>/evidence/text` | `{kind: whatsapp|sms|email|call_notes|other, title, content}` pasted text |
| PATCH `/api/incidents/<id>/evidence/<eid>/text` | `{text}` user correction of OCR/transcript (machine text kept) |
| POST `/api/incidents/<id>/evidence/<eid>/reprocess` | Re-run OCR/transcription |
| GET `/api/incidents/<id>/evidence/<eid>/file` | Original (access-checked download) |
| GET `/api/incidents/<id>/evidence/<eid>/preview/<n>` | Generated video-frame preview |
| GET `/api/incidents/<id>/evidence/<eid>/media` | Media processing result + text |

## Analysis, AI, package
| Method & path | Notes |
|---|---|
| POST `/api/incidents/<id>/analyze` · GET `.../analysis` | Case intelligence: identifiers with provenance, leads, timeline, missing evidence, rule-based summary |
| POST `/api/incidents/<id>/ai-summary` | Optional Gemini summary (503 + message if no key) |
| POST `/api/incidents/<id>/package` | Builds PDF + ZIP; returns `pdf_url`, `zip_url`, SHA-256 values |
| GET `/api/incidents/<id>/package/<pid>` | Download a generated file |
| GET `/api/incidents/<id>/report` | Quick PDF download |
| POST `/api/deepfake/analyze` | multipart `file` (+ optional `incident_id`) → category, indicators (value, threshold, level), thumbnails, limitations |

## Graph & admin
`GET /api/graph` (page) · `GET /api/graph/data?all=1&evidence=1` (nodes, edges, intelligence summary) · `POST /api/demo/delete` · `POST /api/my-data/delete` · `POST /api/purge-expired`.
