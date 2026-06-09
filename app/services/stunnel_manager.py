"""Управление stunnel-msspi — ГОСТ-TLS прокси для ЕИС API.

Архитектура:
  Python → http://localhost:8080 → stunnel-msspi (SSPI/msspi → КриптоПро CSP) → int44.zakupki.gov.ru:443

Требования:
  - КриптоПро CSP 5.0+ (бесплатный, без лицензии для одностороннего TLS)
  - stunnel-msspi.exe (форк stunnel с SSPI-интерфейсом от КриптоПро)
  - cpsspi.dll в System32/SysWOW64 (Security Provider для SSPI)
  - ГОСТ cipher priority FIRST в реестре

Лицензия КриптоПро CSP не нужна для клиентского ГОСТ-TLS (одностороннее соединение).
Подписание, шифрование и mTLS требуют лицензии (unsupported в этом режиме).
"""
from __future__ import annotations

import logging
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

log = logging.getLogger(__name__)

PROXY_PORT = int(os.getenv("STUNNEL_PORT", "8080"))
HEALTH_TIMEOUT = 3.0
HEALTH_RETRIES = 10
HEALTH_DELAY = 1.0

_process: subprocess.Popen | None = None

_CPSSPI_64 = Path(r"C:\Windows\System32\cpsspi.dll")
_CPSSPI_32 = Path(r"C:\Windows\SysWOW64\cpsspi.dll")
_CSP_64 = Path(r"C:\Program Files\Crypto Pro\CSP")
_CSP_32 = Path(r"C:\Program Files (x86)\Crypto Pro\CSP")


def _stunnel_exe_path() -> str:
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).parent
    else:
        base = Path(__file__).resolve().parent.parent.parent

    candidates = [
        base / "stunnel" / "stunnel-msspi.exe",
        Path(r"C:\stunnel\stunnel-msspi.exe"),
        Path(r"C:\Program Files (x86)\Crypto Pro\CSP\stunnel-msspi.exe"),
        Path(r"C:\Program Files\Crypto Pro\CSP\stunnel-msspi.exe"),
    ]
    custom = os.getenv("STUNNEL_PATH", "").strip()
    if custom and Path(custom).exists():
        candidates.insert(0, Path(custom))

    from app.services import db
    db_path = db.get_setting("stunnel_path", "")
    if db_path and Path(db_path).exists():
        candidates.insert(0, Path(db_path))

    for c in candidates:
        if c.exists():
            return str(c)
    return ""


def _conf_path() -> Path:
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).parent
    else:
        base = Path(__file__).resolve().parent.parent.parent
    p = base / "stunnel" / "stunnel.conf"
    if p.exists():
        return p
    return Path(r"C:\stunnel\stunnel.conf")


def is_running() -> bool:
    if _process is not None and _process.poll() is None:
        return True
    return _port_is_open()


def _port_is_open() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", PROXY_PORT), timeout=0.3):
            return True
    except (OSError, ConnectionRefusedError, socket.timeout):
        return False


def is_configured() -> bool:
    return bool(_stunnel_exe_path()) and _conf_path().exists()


def check_cpsspi() -> dict:
    """Check that cpsspi.dll is correctly installed in System32/SysWOW64."""
    result = {"ok": False, "need_install": False, "need_reboot": False}
    sys32_ok = _CPSSPI_64.exists()
    wow64_ok = _CPSSPI_32.exists()
    result["sys32"] = sys32_ok
    result["wow64"] = wow64_ok
    result["ok"] = sys32_ok and wow64_ok

    if not sys32_ok or not wow64_ok:
        src64 = _CSP_64 / "cpsspi.dll"
        src32 = _CSP_32 / "cpsspi.dll"
        result["need_install"] = src64.exists() or src32.exists()
        result["src64_exists"] = src64.exists()
        result["src32_exists"] = src32.exists()
    return result


def install_cpsspi_admin() -> bool:
    """Copy cpsspi.dll from CSP dirs to System32/SysWOW64 (requires UAC)."""
    src64 = _CSP_64 / "cpsspi.dll"
    src32 = _CSP_32 / "cpsspi.dll"
    parts = []
    if src64.exists() and not _CPSSPI_64.exists():
        parts.append(f'Copy-Item "{src64}" -Destination "{_CPSSPI_64}" -Force')
    if src32.exists() and not _CPSSPI_32.exists():
        parts.append(f'Copy-Item "{src32}" -Destination "{_CPSSPI_32}" -Force')
    if not parts:
        return True
    script = "; ".join(parts)
    try:
        r = subprocess.run(
            ["powershell", "-Command",
             f"Start-Process powershell -ArgumentList '-Command','{script}' -Verb RunAs -Wait"],
            capture_output=True, text=True, timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        return check_cpsspi().get("ok", False)
    except Exception as exc:
        log.error("install_cpsspi_admin error: %s", exc)
        return False


def check_crypto_pro() -> dict:
    result = {
        "installed": False,
        "gost_ciphers": 0,
        "gost_priority": "UNKNOWN",
        "cpsspi_ok": False,
        "cpsspi_need_install": False,
        "cpsspi_need_reboot": False,
    }

    try:
        store_path = r"SOFTWARE\WOW6432Node\Crypto Pro\Cryptography\CurrentVersion"
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, store_path) as key:
            val, _ = winreg.QueryValueEx(key, "{50F91F80-D397-437C-B0C8-62128DE3B55E}")
            if val and "Crypto-Pro" in val:
                result["installed"] = True
    except Exception:
        pass

    if not result["installed"]:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"SOFTWARE\Microsoft\Cryptography\Providers") as key:
                for i in range(winreg.QueryInfoKey(key)[0]):
                    name = winreg.EnumKey(key, i)
                    if "Crypto-Pro" in name or "Crypto Pro" in name:
                        result["installed"] = True
                        break
        except Exception:
            pass

    gost_ciphers = 0
    gost_first = False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Control\Cryptography\Configuration\Local\SSL\00010002") as key:
            funcs, _ = winreg.QueryValueEx(key, "Functions")
            if funcs:
                for i, f in enumerate(funcs):
                    if f.startswith("TLS_GOST"):
                        gost_ciphers += 1
                        if i == 0:
                            gost_first = True
    except Exception:
        pass

    result["gost_ciphers"] = gost_ciphers
    result["gost_priority"] = "FIRST" if gost_first else ("LAST" if gost_ciphers > 0 else "NONE")

    cpsspi = check_cpsspi()
    result["cpsspi_ok"] = cpsspi["ok"]
    result["cpsspi_need_install"] = cpsspi.get("need_install", False)
    result["cpsspi_need_reboot"] = not cpsspi["ok"] and cpsspi.get("need_install", False)

    sp_ok = False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Control\SecurityProviders") as key:
            sp, _ = winreg.QueryValueEx(key, "SecurityProviders")
            sp_ok = "cpsspi" in (sp or "")
    except Exception:
        pass
    result["security_providers_ok"] = sp_ok

    return result


def set_cipher_priority_admin() -> bool:
    script = r"""
$regPath = "HKLM:\SYSTEM\CurrentControlSet\Control\Cryptography\Configuration\Local\SSL\00010002"
$current = (Get-ItemProperty -Path $regPath -Name "Functions").Functions
$gost = $current | Where-Object { $_ -like "TLS_GOST*" }
$other = $current | Where-Object { $_ -notlike "TLS_GOST*" }
if ($gost.Count -eq 0) { "NO_GOST"; exit 1 }
$newOrder = $gost + $other
Set-ItemProperty -Path $regPath -Name "Functions" -Value $newOrder

# Install cpsspi.dll if missing
$cpsspi64 = "C:\Windows\System32\cpsspi.dll"
$cpsspi32 = "C:\Windows\SysWOW64\cpsspi.dll"
$src64 = "C:\Program Files\Crypto Pro\CSP\cpsspi.dll"
$src32 = "C:\Program Files (x86)\Crypto Pro\CSP\cpsspi.dll"
if ((Test-Path $src64) -and !(Test-Path $cpsspi64)) { Copy-Item $src64 -Destination $cpsspi64 -Force }
if ((Test-Path $src32) -and !(Test-Path $cpsspi32)) { Copy-Item $src32 -Destination $cpsspi32 -Force }

# Add CSP to system PATH if missing
$envPath = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Environment').Path
$csp64 = 'C:\Program Files\Crypto Pro\CSP'
$csp32 = 'C:\Program Files (x86)\Crypto Pro\CSP'
if ($envPath -notlike '*Crypto Pro*CSP*') {
    $newPath = "$csp32;$csp64;$envPath"
    Set-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Environment' -Name 'Path' -Value $newPath
}

# Ensure cpsspi in SecurityProviders
$sp = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\SecurityProviders').SecurityProviders
if ($sp -notlike '*cpsspi*') {
    Set-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\SecurityProviders' -Name 'SecurityProviders' -Value "$sp cpsspi.dll"
}
"OK"
"""
    try:
        r = subprocess.run(
            ["powershell", "-Command",
             f"Start-Process powershell -ArgumentList '-Command','{script}' -Verb RunAs -Wait"],
            capture_output=True, text=True, timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        crypto = check_crypto_pro()
        return crypto.get("gost_priority") == "FIRST"
    except Exception as exc:
        log.error("set_cipher_priority_admin error: %s", exc)
        return False


def start() -> bool:
    global _process

    if _process is not None and _process.poll() is None:
        log.info("stunnel-msspi already running (PID %d)", _process.pid)
        return True

    if _port_is_open():
        log.info("Port %d already in use — stunnel may be running externally", PROXY_PORT)
        return True

    exe = _stunnel_exe_path()
    if not exe:
        log.warning("stunnel-msspi.exe not found. Install CryptoPro CSP 5.0+ and stunnel-msspi.")
        return False

    conf = _conf_path()
    if not conf.exists():
        log.error("stunnel config not found: %s", conf)
        return False

    log.info("Starting stunnel-msspi: %s %s", exe, conf)
    try:
        _process = subprocess.Popen(
            [exe, str(conf)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            cwd=str(Path(exe).parent),
        )
    except OSError as exc:
        log.error("Failed to start stunnel-msspi: %s", exc)
        return False

    for i in range(HEALTH_RETRIES):
        time.sleep(HEALTH_DELAY)
        if _port_is_open():
            log.info("stunnel-msspi ready (PID %d, attempt %d)", _process.pid, i + 1)
            return True

    log.warning("stunnel-msspi started but port %d not responding after %d sec",
                PROXY_PORT, HEALTH_RETRIES * int(HEALTH_DELAY))
    return False


def stop() -> None:
    global _process

    if _process is not None:
        log.info("Stopping stunnel-msspi (PID %d)", _process.pid)
        try:
            _process.terminate()
            _process.wait(timeout=5)
        except Exception:
            try:
                _process.kill()
            except Exception:
                pass
        _process = None

    try:
        subprocess.run(
            ["taskkill", "/F", "/IM", "stunnel-msspi.exe"],
            capture_output=True, timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except Exception:
        pass

    log.info("stunnel-msspi stopped")
