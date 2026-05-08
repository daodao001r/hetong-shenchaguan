from __future__ import annotations

from pathlib import Path

from dotenv import dotenv_values

from src.utils.file_store import ENV_FILE, ensure_app_files


def load_env_settings() -> dict[str, str]:
    ensure_app_files()
    loaded = dotenv_values(ENV_FILE)
    return {str(key): str(value or "") for key, value in loaded.items()}


def save_env_settings(settings: dict[str, str]) -> None:
    ensure_app_files()
    lines = [f"{key}={value}" for key, value in settings.items()]
    Path(ENV_FILE).write_text("\n".join(lines) + "\n", encoding="utf-8")
