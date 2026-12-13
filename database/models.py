"""SQLAlchemy models for the shared historical intelligence database."""
from datetime import datetime, timezone

from .db import db


def utcnow() -> datetime:
    """Naive UTC timestamp (SQLite stores naive datetimes)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso(dt):
    return dt.isoformat(timespec="minutes") if dt else None


class Incident(db.Model):
    __tablename__ = "incidents"
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False)
    category = db.Column(db.String(80), nullable=False, index=True)
    incident_date = db.Column(db.DateTime, nullable=True)       # as entered by the user
    transaction_date = db.Column(db.DateTime, nullable=True)    # as entered by the user
    amount = db.Column(db.Float, nullable=True)
    currency = db.Column(db.String(8), default="INR")
    payment_method = db.Column(db.String(40), nullable=True)
    bank_name = db.Column(db.String(120), nullable=True)
    transaction_reference = db.Column(db.String(64), nullable=True)
    other_details = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)
    status = db.Column(db.String(30), default="registered", nullable=False)
    is_demo = db.Column(db.Boolean, default=False, nullable=False, index=True)
    owner_sid = db.Column(db.String(64), nullable=True, index=True)  # anonymous browser session
    # --- v2 fields (added by database/migrate.py on existing databases) ---
    is_draft = db.Column(db.Boolean, default=False, nullable=False, index=True)
    case_status = db.Column(db.String(40), default="registered", nullable=False)
    victim_label = db.Column(db.String(120), nullable=True)      # optional name/alias; never shown in graph
    contact_info = db.Column(db.String(200), nullable=True)      # optional; never shown in graph
    suspected_fraudster_info = db.Column(db.Text, nullable=True)
    updated_at = db.Column(db.DateTime, default=utcnow, nullable=True)

    evidence = db.relationship("Evidence", backref="incident", cascade="all, delete-orphan",
                               order_by="Evidence.uploaded_at")
    notes = db.relationship("CaseNote", backref="incident", cascade="all, delete-orphan",
                            order_by="CaseNote.created_at")
    packages = db.relationship("CasePackage", backref="incident", cascade="all, delete-orphan",
                               order_by="CasePackage.created_at.desc()")
    analyses = db.relationship("AnalysisResult", cascade="all, delete-orphan",
                               primaryjoin="Incident.id==AnalysisResult.incident_id")
    identifier_links = db.relationship("IncidentIdentifier", backref="incident",
                                       cascade="all, delete-orphan")

    @property
    def reference(self) -> str:
        return f"TN-{self.id:05d}"

    @property
    def reported_at(self):
        """Best available time for ordering/recency: user-entered incident date, else record creation."""
        return self.incident_date or self.created_at

    def to_dict(self):
        return {
            "id": self.id, "reference": self.reference, "title": self.title,
            "description": self.description, "category": self.category,
            "incident_date": iso(self.incident_date), "transaction_date": iso(self.transaction_date),
            "amount": self.amount, "currency": self.currency, "payment_method": self.payment_method,
            "bank_name": self.bank_name, "transaction_reference": self.transaction_reference,
            "other_details": self.other_details, "created_at": iso(self.created_at),
            "status": self.status, "is_demo": self.is_demo, "is_draft": self.is_draft,
            "case_status": self.case_status, "victim_label": self.victim_label,
            "contact_info": self.contact_info, "suspected_fraudster_info": self.suspected_fraudster_info,
        }


class Evidence(db.Model):
    __tablename__ = "evidence"
    id = db.Column(db.Integer, primary_key=True)
    incident_id = db.Column(db.Integer, db.ForeignKey("incidents.id"), nullable=False, index=True)
    original_filename = db.Column(db.String(255), nullable=False)
    stored_filename = db.Column(db.String(80), nullable=False, unique=True)
    file_type = db.Column(db.String(20), nullable=False)
    file_path = db.Column(db.String(500), nullable=False)
    size_bytes = db.Column(db.Integer, default=0)
    extracted_text = db.Column(db.Text, nullable=True)
    ocr_confidence = db.Column(db.Float, nullable=True)
    processing_method = db.Column(db.String(60), nullable=True)
    processing_status = db.Column(db.String(30), default="pending", nullable=False)
    processing_error = db.Column(db.Text, nullable=True)
    uploaded_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    # --- v2 fields ---
    sha256 = db.Column(db.String(64), nullable=True)
    corrected_text = db.Column(db.Text, nullable=True)           # user correction; machine text is kept untouched
    pasted_kind = db.Column(db.String(30), nullable=True)        # whatsapp | sms | email | call_notes | other

    @property
    def effective_text(self):
        return self.corrected_text if self.corrected_text is not None else self.extracted_text

    def to_dict(self, include_text=False):
        d = {
            "id": self.id, "original_filename": self.original_filename, "file_type": self.file_type,
            "size_bytes": self.size_bytes, "uploaded_at": iso(self.uploaded_at),
            "processing_status": self.processing_status, "processing_error": self.processing_error,
            "processing_method": self.processing_method, "ocr_confidence": self.ocr_confidence,
            "text_length": len(self.effective_text or ""), "sha256": self.sha256,
            "pasted_kind": self.pasted_kind, "was_corrected": self.corrected_text is not None,
        }
        if include_text:
            d["extracted_text"] = self.extracted_text
            d["corrected_text"] = self.corrected_text
            d["effective_text"] = self.effective_text
        return d


class Identifier(db.Model):
    __tablename__ = "identifiers"
    __table_args__ = (db.UniqueConstraint("identifier_type", "normalized_value", name="uq_identifier"),)
    id = db.Column(db.Integer, primary_key=True)
    identifier_type = db.Column(db.String(20), nullable=False, index=True)  # upi|phone|url|email|txn_ref
    normalized_value = db.Column(db.String(2100), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    incident_links = db.relationship("IncidentIdentifier", backref="identifier",
                                     cascade="all, delete-orphan")


class IncidentIdentifier(db.Model):
    __tablename__ = "incident_identifiers"
    __table_args__ = (db.Index("ix_ii_incident_identifier", "incident_id", "identifier_id"),)
    id = db.Column(db.Integer, primary_key=True)
    incident_id = db.Column(db.Integer, db.ForeignKey("incidents.id"), nullable=False, index=True)
    identifier_id = db.Column(db.Integer, db.ForeignKey("identifiers.id"), nullable=False, index=True)
    evidence_id = db.Column(db.Integer, db.ForeignKey("evidence.id"), nullable=True)
    source_type = db.Column(db.String(30), nullable=False)          # demo_seed | user_input | evidence_ocr
    verification_status = db.Column(db.String(30), nullable=False)  # demo_verified | user_reported | unverified | extracted_unreviewed
    extracted_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    evidence = db.relationship("Evidence")


class HistoricalMatch(db.Model):
    __tablename__ = "historical_matches"
    id = db.Column(db.Integer, primary_key=True)
    incident_id = db.Column(db.Integer, db.ForeignKey("incidents.id"), nullable=False, index=True)
    identifier_id = db.Column(db.Integer, db.ForeignKey("identifiers.id"), nullable=False)
    matched_incident_id = db.Column(db.Integer, db.ForeignKey("incidents.id"), nullable=False)
    match_type = db.Column(db.String(40), nullable=False)
    match_timestamp = db.Column(db.DateTime, default=utcnow, nullable=False)
    __table_args__ = (db.UniqueConstraint("incident_id", "identifier_id", "matched_incident_id",
                                          name="uq_historical_match"),)


class Relationship(db.Model):
    __tablename__ = "relationships"
    id = db.Column(db.Integer, primary_key=True)
    source_incident_id = db.Column(db.Integer, db.ForeignKey("incidents.id"), nullable=False, index=True)
    target_incident_id = db.Column(db.Integer, db.ForeignKey("incidents.id"), nullable=False, index=True)
    shared_identifier_id = db.Column(db.Integer, db.ForeignKey("identifiers.id"), nullable=False)
    relationship_type = db.Column(db.String(40), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    __table_args__ = (db.UniqueConstraint("source_incident_id", "target_incident_id",
                                          "shared_identifier_id", name="uq_relationship"),)


class AnalysisResult(db.Model):
    """Stored outputs of analyses (video frames/OCR, deepfake pipeline, AI summaries, QR decode)."""
    __tablename__ = "analysis_results"
    id = db.Column(db.Integer, primary_key=True)
    incident_id = db.Column(db.Integer, db.ForeignKey("incidents.id"), nullable=True, index=True)
    evidence_id = db.Column(db.Integer, db.ForeignKey("evidence.id"), nullable=True, index=True)
    kind = db.Column(db.String(40), nullable=False, index=True)   # video_frames|deepfake|qr_decode|ai_summary|local_summary
    method = db.Column(db.String(120), nullable=True)
    provenance = db.Column(db.String(40), nullable=False, default="rule_based")  # rule_based|model_generated|database_match
    result_json = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class CaseNote(db.Model):
    __tablename__ = "case_notes"
    id = db.Column(db.Integer, primary_key=True)
    incident_id = db.Column(db.Integer, db.ForeignKey("incidents.id"), nullable=False, index=True)
    note = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class CasePackage(db.Model):
    """Generated PDF / ZIP files for a case (stored in reports/)."""
    __tablename__ = "case_packages"
    id = db.Column(db.Integer, primary_key=True)
    incident_id = db.Column(db.Integer, db.ForeignKey("incidents.id"), nullable=False, index=True)
    kind = db.Column(db.String(10), nullable=False)               # pdf | zip
    filename = db.Column(db.String(200), nullable=False, unique=True)
    sha256 = db.Column(db.String(64), nullable=True)
    size_bytes = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class AuditLog(db.Model):
    """Action log. Never store identifiers or extracted text here."""
    __tablename__ = "audit_logs"
    id = db.Column(db.Integer, primary_key=True)
    action = db.Column(db.String(60), nullable=False)
    entity_type = db.Column(db.String(40), nullable=True)
    entity_id = db.Column(db.Integer, nullable=True)
    timestamp = db.Column(db.DateTime, default=utcnow, nullable=False)


def audit(action, entity_type=None, entity_id=None):
    db.session.add(AuditLog(action=action, entity_type=entity_type, entity_id=entity_id))
