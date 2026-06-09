"""МосПоставка помогатор — desktop application.

Own native window with embedded Chromium (PyQt6-WebEngine).
FastAPI backend runs on localhost internally — invisible to user.
No browser, no URL bar, no IP addresses shown.
"""
from __future__ import annotations

import io
import logging
import logging.handlers
import os
import socket
import sys
import threading
import time
import webbrowser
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

APP_NAME = "МосПоставка помогатор"
BACKEND_PORT = 8082
LOCAL_ORIGIN = f"http://127.0.0.1:{BACKEND_PORT}"


def _setup_logging() -> logging.Logger:
    from app.services.paths import log_dir
    ld = log_dir()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-8s %(name)s  %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[
            logging.handlers.RotatingFileHandler(
                ld / "app.log",
                maxBytes=5 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            ),
        ],
    )
    return logging.getLogger("desktop")


def _port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
            return False
        except OSError:
            return True


def _start_backend(port: int) -> tuple:
    import uvicorn
    from app.main import app

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        reload=False,
        log_level="warning",
    )
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    return server, t


def _wait_for_server(port: int, timeout: float = 30.0) -> bool:
    import httpx
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            r = httpx.get(f"http://127.0.0.1:{port}/health", timeout=2.0)
            if r.status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def _resource_path(relative: str) -> Path:
    if getattr(sys, "frozen", False):
        base = Path(sys._MEIPASS)
    else:
        base = Path(__file__).resolve().parent
    return base / relative


def _find_icon() -> Path | None:
    for name in ["app/static/favicon.ico", "app/static/favicon.svg"]:
        p = _resource_path(name)
        if p.exists():
            return p
    return None


class DesktopApp:
    def __init__(self):
        self.port = BACKEND_PORT
        self.server = None
        self.backend_thread = None
        self.log = _setup_logging()
        self.qt_app = None
        self.main_window = None
        self.browser = None

    def run(self) -> int:
        self.log.info("%s starting...", APP_NAME)

        if _port_in_use(self.port):
            self.log.warning("Port %d in use — checking existing instance", self.port)
            import httpx
            try:
                r = httpx.get(f"http://127.0.0.1:{self.port}/health", timeout=3)
                if r.status_code == 200:
                    self.log.info("Existing instance found — cannot start second copy")
                    self._show_error("Приложение уже запущено.")
                    return 1
            except Exception:
                pass
            self._show_error("Не удалось запустить приложение.\nПерезапустите компьютер и попробуйте снова.")
            return 1

        self.server, self.backend_thread = _start_backend(self.port)

        if not _wait_for_server(self.port, timeout=30):
            self.log.error("Backend failed to start")
            if self.server:
                self.server.should_exit = True
            self._show_error("Не удалось запустить приложение.\nПодробности в файле logs/app.log.")
            return 1

        self.log.info("Backend ready — starting UI")

        try:
            from PyQt6.QtWidgets import QApplication, QMainWindow
            from PyQt6.QtWebEngineWidgets import QWebEngineView
            from PyQt6.QtWebEngineCore import QWebEngineProfile, QWebEnginePage, QWebEngineDownloadRequest
            from PyQt6.QtCore import Qt, QTimer, QUrl
            from PyQt6.QtGui import QIcon
        except ImportError as exc:
            self.log.critical("PyQt6-WebEngine not available: %s", exc)
            if self.server:
                self.server.should_exit = True
            self._show_error(
                "Не удалось загрузить компоненты интерфейса.\n"
                "Переустановите приложение."
            )
            return 1

        class AppPage(QWebEnginePage):
            def __init__(self, profile, browser):
                super().__init__(profile)
                self._browser = browser

            def createWindow(self, window_type):
                popup = _RedirectPopup(self.profile(), self._browser)
                self._popup = popup
                return popup

        class _RedirectPopup(QWebEnginePage):
            def __init__(self, profile, main_browser):
                super().__init__(profile)
                self._main_browser = main_browser

            def acceptNavigationRequest(self, url, nav_type, is_main_frame):
                s = url.toString()
                if s.startswith(LOCAL_ORIGIN) or s.startswith("/"):
                    self._main_browser.setUrl(url)
                else:
                    webbrowser.open(s)
                QTimer.singleShot(50, self.deleteLater)
                return False

        self.qt_app = QApplication(sys.argv)
        self.qt_app.setApplicationName(APP_NAME)
        self.qt_app.setOrganizationName("МосПоставка")
        self.qt_app.setQuitOnLastWindowClosed(True)

        icon_path = _find_icon()
        if icon_path:
            self.qt_app.setWindowIcon(QIcon(str(icon_path)))

        self.main_window = QMainWindow()
        self.main_window.setWindowTitle(APP_NAME)
        self.main_window.setMinimumSize(1024, 700)
        self.main_window.resize(1280, 860)
        if icon_path:
            self.main_window.setWindowIcon(QIcon(str(icon_path)))

        self.browser = QWebEngineView(self.main_window)

        from app.services.paths import edge_profile_dir
        _epd = edge_profile_dir()
        profile = QWebEngineProfile.defaultProfile()
        profile.setCachePath(str(_epd / "cache"))
        profile.setPersistentStoragePath(str(_epd / "storage"))
        self._app_page = AppPage(profile, self.browser)
        self.browser.setPage(self._app_page)

        self.browser.setUrl(QUrl(f"http://127.0.0.1:{self.port}"))
        self.main_window.setCentralWidget(self.browser)

        self.browser.loadFinished.connect(self._inject_link_handler)
        self.browser.renderProcessTerminated.connect(self._on_render_crash)

        profile.downloadRequested.connect(self._handle_download)

        self.main_window.show()

        self._poll_timer = QTimer()
        self._poll_timer.setInterval(2000)
        self._poll_timer.timeout.connect(self._poll_backend)
        self._poll_timer.start()

        self.qt_app.aboutToQuit.connect(self._on_quit)

        exit_code = self.qt_app.exec()
        self.log.info("Exited with code %d", exit_code)
        return exit_code

    def _inject_link_handler(self, ok: bool) -> None:
        if not ok:
            return
        js = """
        (function(){
          if(window.__mp_links_patched) return;
          window.__mp_links_patched = true;
          document.addEventListener('click', function(e){
            var a = e.target.closest('a[target="_blank"]');
            if(!a) return;
            var href = a.href;
            if(!href) return;
            if(href.indexOf('127.0.0.1') !== -1 || href.charAt(0) === '/'){
              e.preventDefault();
              e.stopPropagation();
              window.location.href = href;
            } else if(href.indexOf('http') === 0){
              e.preventDefault();
              e.stopPropagation();
              fetch('/api/external-link', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                credentials: 'same-origin',
                body: JSON.stringify({url: href})
              });
            }
          }, true);
        })();
        """
        self.browser.page().runJavaScript(js)

    def _on_render_crash(self, status) -> None:
        self.log.error("Renderer crashed with status %s — reloading", status)
        QTimer.singleShot(1000, lambda: self.browser.reload())

    def _handle_download(self, download) -> None:
        from app.services.paths import reports_dir
        d = reports_dir()
        fname = download.downloadFileName()
        if not fname:
            fname = "download"
        path = d / fname
        download.setDownloadDirectory(str(d))
        download.setDownloadFileName(fname)
        download.accept()
        self.log.info("Download: %s → %s", fname, path)

    def _poll_backend(self) -> None:
        if self.server and not self.backend_thread.is_alive():
            self.log.error("Backend thread died — quitting")
            self._show_error("Произошла ошибка приложения. Подробности в файле logs/app.log.")
            if self.qt_app:
                self.qt_app.quit()

    def _on_quit(self) -> None:
        self.log.info("Shutting down...")
        if self._poll_timer:
            self._poll_timer.stop()
        try:
            from app.services import stunnel_manager
            stunnel_manager.stop()
        except Exception:
            pass
        if self.server:
            self.server.should_exit = True
        if self.backend_thread:
            self.backend_thread.join(timeout=5)
        self.log.info("Stopped.")

    def _show_error(self, message: str) -> None:
        self.log.error(message)
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, message, f"{APP_NAME} — ошибка", 0x10)
        except Exception:
            pass


if __name__ == "__main__":
    app = DesktopApp()
    sys.exit(app.run())
