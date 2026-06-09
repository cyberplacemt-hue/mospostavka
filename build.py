"""Build script for МосПоставка помогатор.
Usage:  python build.py
Env:   SIGN_KEY=<path-to-pfx>   — PFX certificate for code signing
       SIGN_PASS=<password>     — PFX password (or prompt if omitted)
       SIGN_SHA=<thumbprint>    — cert thumbprint (alternative to PFX file)
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv" / "Scripts"
ISCC = Path(os.getenv("ISCC", r"C:\Users\sawa\AppData\Local\Programs\Inno Setup 6\ISCC.exe"))
DIST = ROOT / "dist"
SPEC = ROOT / "MosPostavka.spec"


def _run(cmd: list[str], **kw) -> None:
    print(f"  > {' '.join(str(c) for c in cmd)}")
    r = subprocess.run(cmd, **kw)
    if r.returncode != 0:
        sys.exit(r.returncode)


def build_exe() -> Path:
    exe = DIST / "MosPostavka.exe"
    if exe.exists():
        exe.unlink()
    _run([str(VENV / "python.exe"), "-m", "PyInstaller", str(SPEC), "--noconfirm"], cwd=str(ROOT))
    if not exe.exists():
        sys.exit("Build failed: exe not found")
    size_mb = exe.stat().st_size / (1024 * 1024)
    print(f"  EXE: {exe} ({size_mb:.1f} MB)")
    return exe


def sign_exe(exe: Path) -> None:
    signtool = shutil.which("signtool")
    if not signtool:
        # Check common Windows SDK paths
        for p in Path(r"C:\Program Files (x86)\Windows Kits\10\bin").glob("*/x64/signtool.exe"):
            signtool = str(p)
            break
    if not signtool:
        print("  SKIP signing: signtool.exe not found")
        return

    pfx = os.getenv("SIGN_KEY", "")
    thumbprint = os.getenv("SIGN_SHA", "")
    if not pfx and not thumbprint:
        print("  SKIP signing: no SIGN_KEY or SIGN_SHA env var")
        return

    if thumbprint:
        cmd = [
            signtool, "sign", "/sha1", thumbprint,
            "/tr", "http://timestamp.digicert.com", "/td", "sha256",
            "/fd", "sha256",
            str(exe),
        ]
    else:
        password = os.getenv("SIGN_PASS", "")
        cmd = [
            signtool, "sign", "/f", pfx,
            "/tr", "http://timestamp.digicert.com", "/td", "sha256",
            "/fd", "sha256",
        ]
        if password:
            cmd += ["/p", password]
        cmd.append(str(exe))

    _run(cmd)
    print("  Signed OK")


def build_installer() -> Path:
    iss = ROOT / "installer.iss"
    _run([str(ISCC), str(iss)], cwd=str(ROOT))
    # Find output
    for f in DIST.glob("Setup_MosPostavka_*.exe"):
        size_mb = f.stat().st_size / (1024 * 1024)
        print(f"  Installer: {f} ({size_mb:.1f} MB)")
        return f
    sys.exit("Build failed: installer not found")


def sign_installer(installer: Path) -> None:
    signtool = shutil.which("signtool")
    if not signtool:
        for p in Path(r"C:\Program Files (x86)\Windows Kits\10\bin").glob("*/x64/signtool.exe"):
            signtool = str(p)
            break
    if not signtool:
        return
    pfx = os.getenv("SIGN_KEY", "")
    thumbprint = os.getenv("SIGN_SHA", "")
    if not pfx and not thumbprint:
        return
    if thumbprint:
        cmd = [signtool, "sign", "/sha1", thumbprint,
               "/tr", "http://timestamp.digicert.com", "/td", "sha256",
               "/fd", "sha256", str(installer)]
    else:
        password = os.getenv("SIGN_PASS", "")
        cmd = [signtool, "sign", "/f", pfx,
               "/tr", "http://timestamp.digicert.com", "/td", "sha256",
               "/fd", "sha256"]
        if password:
            cmd += ["/p", password]
        cmd.append(str(installer))
    _run(cmd)
    print("  Installer signed OK")


def deploy(exe: Path, installer: Path) -> None:
    release = ROOT / "последняя версия программы"
    portable_dir = release / "portable"
    installer_dir = release / "installer"

    portable_dir.mkdir(parents=True, exist_ok=True)
    installer_dir.mkdir(parents=True, exist_ok=True)

    dst_portable = portable_dir / "MosPostavka.exe"
    shutil.copy2(exe, dst_portable)
    flag = portable_dir / "installed.flag"
    if flag.exists():
        flag.unlink()
    print(f"  Portable -> {dst_portable}")

    dst_installer = installer_dir / installer.name
    shutil.copy2(installer, dst_installer)
    print(f"  Installer -> {dst_installer}")

    version_file = release / "VERSION.txt"
    version_file.write_text("1.9.0\n", encoding="utf-8")
    print(f"  VERSION.txt -> {version_file}")


def main() -> None:
    print("=== МосПоставка помогатор — Build ===\n")

    print("[1/5] Building exe...")
    exe = build_exe()

    print("\n[2/5] Code-signing exe...")
    sign_exe(exe)

    print("\n[3/5] Building installer...")
    installer = build_installer()

    print("\n[4/5] Code-signing installer...")
    sign_installer(installer)

    print("\n[5/5] Deploying to release folder...")
    deploy(exe, installer)

    print("\n=== Done ===")
    print(f"  Portable:  {exe}")
    print(f"  Installer: {installer}")
    print(f"  Version:   1.9.0")


if __name__ == "__main__":
    main()
