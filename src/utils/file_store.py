from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MEMORY_FILE = PROJECT_ROOT / "personal_memory.json"
PROFILE_FILE = PROJECT_ROOT / "User_Profile.txt"
ENV_FILE = PROJECT_ROOT / ".env"
OUTPUT_DIR = PROJECT_ROOT / "output"
MEMORY_DB_DIR = PROJECT_ROOT / "memory_db"


def ensure_app_files() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    MEMORY_DB_DIR.mkdir(parents=True, exist_ok=True)
    if not MEMORY_FILE.exists():
        MEMORY_FILE.write_text("[]", encoding="utf-8")
    if not PROFILE_FILE.exists():
        PROFILE_FILE.write_text("", encoding="utf-8")
    if not ENV_FILE.exists():
        ENV_FILE.write_text("", encoding="utf-8")
