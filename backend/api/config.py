"""Application configuration loaded from environment variables (.env)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BASE_DIR / ".env")


@dataclass(frozen=True)
class Settings:
    """Immutable runtime settings bound strictly to local host by default."""

    app_host: str = os.getenv("APP_HOST", "127.0.0.1")
    app_port: int = int(os.getenv("APP_PORT", "8000"))
    app_env: str = os.getenv("APP_ENV", "development")

    database_path: Path = Path(
        os.getenv("DATABASE_PATH", str(BASE_DIR / "data" / "assistant.sqlite3"))
    )
    upload_dir: Path = Path(os.getenv("UPLOAD_DIR", str(BASE_DIR / "uploads")))
    export_dir: Path = Path(os.getenv("EXPORT_DIR", str(BASE_DIR / "exports")))
    rulesets_dir: Path = Path(os.getenv("RULESETS_DIR", str(BASE_DIR / "rulesets")))
    default_ruleset_path: Path = Path(
        os.getenv(
            "DEFAULT_RULESET_PATH",
            str(BASE_DIR / "rulesets" / "ug-fyp1-v1.2.yaml"),
        )
    )
    frontend_dir: Path = BASE_DIR / "frontend"

    max_upload_size_bytes: int = int(os.getenv("MAX_UPLOAD_SIZE_MB", "25")) * 1024 * 1024
    max_decompressed_size_bytes: int = (
        int(os.getenv("MAX_DECOMPRESSED_SIZE_MB", "100")) * 1024 * 1024
    )

    session_cookie_name: str = os.getenv("SESSION_COOKIE_NAME", "pta_session_id")
    session_max_age_seconds: int = int(os.getenv("SESSION_MAX_AGE_SECONDS", "86400"))
    retention_days: int = int(os.getenv("RETENTION_DAYS", "30"))

    ollama_base_url: str = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    ollama_model: str = os.getenv("OLLAMA_MODEL", "qwen2.5:7b-instruct")
    hardware_profile: str = os.getenv("HARDWARE_PROFILE", "gpu_default")

    def ensure_directories(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.export_dir.mkdir(parents=True, exist_ok=True)


def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_directories()
    return settings
