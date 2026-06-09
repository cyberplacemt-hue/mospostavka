"""Paths: data directory resolution for desktop application.

Data model:
  - Portable exe (next to exe, no installed.flag):
      exe_dir/         ← MosPostavka.exe lives here
      exe_dir/data/    ← ALL user data (db, .env, logs, reports)

  - Installed exe (installed.flag present):
      {LOCALAPPDATA}/MosPostavka/  ← ALL user data
      (exe itself lives in {LOCALAPPDATA}/Programs/MosPostavka/)

  - Development:
      project root (parent of app/)

One predictable location, one function: app_dir().
Subdirectories are created automatically on first use.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).parent
        if (exe_dir / "installed.flag").exists():
            data_dir = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "MosPostavka"
            data_dir.mkdir(parents=True, exist_ok=True)
            return data_dir
        data_dir = exe_dir / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        return data_dir
    return Path(__file__).resolve().parent.parent.parent


def db_path() -> Path:
    p = app_dir() / "tender_cockpit.db"
    return p


def env_path() -> Path:
    return app_dir() / ".env"


def log_dir() -> Path:
    d = app_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def reports_dir() -> Path:
    d = app_dir() / "reports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def edge_profile_dir() -> Path:
    d = app_dir() / "edge_profile"
    d.mkdir(parents=True, exist_ok=True)
    return d
