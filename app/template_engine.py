"""Shared Jinja2Templates instance with automatic user context injection."""
from __future__ import annotations

import sys
from pathlib import Path

from fastapi.templating import Jinja2Templates

if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys._MEIPASS) / "app"
else:
    BASE_DIR = Path(__file__).resolve().parent

templates = Jinja2Templates(directory=BASE_DIR / "templates")
templates.env.globals["base_url"] = ""

_original_template_response = templates.TemplateResponse


def _template_response(name, context, *args, **kwargs):
    from app.routers import auth
    request = context.get("request")
    if request:
        sess = auth._get_session(request)
        context.setdefault("user", sess)
        must_change = getattr(request.state, "must_change_password", False)
        context.setdefault("must_change_password", must_change)
    return _original_template_response(name, context, *args, **kwargs)


templates.TemplateResponse = _template_response
