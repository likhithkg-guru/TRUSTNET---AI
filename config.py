"""Central configuration. Secrets come from environment variables / .env."""
import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _secret_key() -> str:
    key = os.getenv("SECRET_KEY")
    if key:
        return key
    # Persist a generated key so browser sessions (incident ownership) survive restarts.
    path = BASE_DIR / "instance" / ".secret_key"
    path.parent.mkdir(exist_ok=True)
    if path.exists():
        return path.read_text().strip()
    key = secrets.token_hex(32)
    path.write_text(key)
    return key


class Config:
    SECRET_KEY = _secret_key()
    SQLALCHEMY_DATABASE_URI = os.getenv(
        "DATABASE_URL", "sqlite:///" + (BASE_DIR / "instance" / "trustnet.db").as_posix()
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    UPLOAD_FOLDER = str(BASE_DIR / "uploads")
    REPORT_FOLDER = str(BASE_DIR / "reports")

    MAX_CONTENT_LENGTH = 120 * 1024 * 1024         # whole request (video uploads)
    MAX_EVIDENCE_FILE_BYTES = 8 * 1024 * 1024      # images / documents / text
    MAX_AUDIO_BYTES = 30 * 1024 * 1024
    MAX_VIDEO_BYTES = 100 * 1024 * 1024
    MAX_PASTED_TEXT_CHARS = 50_000
    MAX_QR_IMAGE_BYTES = 5 * 1024 * 1024
    MAX_FILES_PER_UPLOAD = 10
    ALLOWED_EVIDENCE_EXT = {"png", "jpg", "jpeg", "pdf", "txt", "csv", "wav", "mp3", "m4a", "ogg",
                            "mp4", "mov", "webm"}
    ALLOWED_QR_EXT = {"png", "jpg", "jpeg", "bmp", "webp"}

    TESSERACT_CMD = os.getenv("TESSERACT_CMD", "").strip() or None
    FFMPEG_CMD = os.getenv("FFMPEG_CMD", "").strip() or None
    WHISPER_MODEL = os.getenv("WHISPER_MODEL", "base")
    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip() or None
    GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
    SAFE_BROWSING_API_KEY = os.getenv("SAFE_BROWSING_API_KEY", "").strip() or None
    # External lookups send data (a URL) to third parties, so they are OFF unless explicitly enabled.
    EXTERNAL_LOOKUPS = os.getenv("EXTERNAL_LOOKUPS", "0") == "1"
    RETENTION_DAYS = int(os.getenv("RETENTION_DAYS", "90"))     # private incidents older than this can be purged
    RATE_LIMIT_PER_MIN = int(os.getenv("RATE_LIMIT_PER_MIN", "90"))
    RATE_LIMIT_UPLOADS_PER_MIN = int(os.getenv("RATE_LIMIT_UPLOADS_PER_MIN", "20"))

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    WTF_CSRF_TIME_LIMIT = None
    JSON_SORT_KEYS = False
