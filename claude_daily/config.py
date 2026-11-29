from __future__ import annotations

import getpass
import os
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "output"


def load_env() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(ROOT / ".env")


def settings() -> dict:
    return yaml.safe_load((CONFIG_DIR / "settings.yaml").read_text())


def sources() -> list[dict]:
    return yaml.safe_load((CONFIG_DIR / "sources.yaml").read_text())["sources"]


def telegram_credentials() -> tuple[int, str, str]:
    load_env()
    api_id = os.environ.get("TG_API_ID", "").strip()
    api_hash = os.environ.get("TG_API_HASH", "").strip()
    phone = os.environ.get("TG_PHONE", "").strip()
    if (not api_id or not api_hash) and sys.stdin.isatty():
        print("Telegram app credentials (from https://my.telegram.org > API development tools)")
        api_id = api_id or input("api_id: ").strip()
        api_hash = api_hash or getpass.getpass("api_hash (hidden): ").strip()
        phone = phone or input("phone, e.g. +9715XXXXXXXX: ").strip()
    if not api_id or not api_hash:
        raise SystemExit(
            "Missing TG_API_ID / TG_API_HASH. Copy .env.example to .env and fill them in "
            "(from https://my.telegram.org)."
        )
    return int(api_id), api_hash, phone


def telegram_session_string() -> str:
    """A Telethon StringSession, used where there is no session file (e.g. GitHub Actions)."""
    load_env()
    return os.environ.get("TG_SESSION", "").strip()
