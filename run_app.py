"""Entry point for PyInstaller executable."""
from __future__ import annotations

import io
import os
import sys
from pathlib import Path


def _ensure_stream(attr: str) -> None:
    if getattr(sys, attr) is None:
        fake = io.StringIO()
        fake.isatty = lambda: False
        fake.flush = lambda: None
        fake.write = lambda s: len(s)
        setattr(sys, attr, fake)


_ensure_stream("stderr")
_ensure_stream("stdout")


if __name__ == "__main__":
    import threading
    import time
    import webbrowser

    import uvicorn
    from app.main import app

    port = 8082

    def _open_browser():
        time.sleep(3)
        try:
            webbrowser.open(f"http://127.0.0.1:{port}")
        except Exception:
            pass

    threading.Thread(target=_open_browser, daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=port, reload=False)
