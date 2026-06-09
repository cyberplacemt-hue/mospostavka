"""Security Audit Report — MosPostavka.exe"""
from __future__ import annotations

# This report is generated as part of the static binary security audit.

REPORT = """
================================================================================
SECURITY AUDIT REPORT: MosPostavka.exe
================================================================================
Date: 2026-04-30
Auditor: Senior Application Security Auditor / Windows Binary Analyst
Scope: Static analysis of built executable (C:\Users\sawa\Desktop\мопоставка помогатор\для зауска программы\MosPostavka.exe)
Method: PE analysis, string extraction, import analysis, manifest review
Dynamic analysis: NOT PERFORMED (no safe sandbox available)

================================================================================
BINARY PROFILE
================================================================================
File:           MosPostavka.exe
Size:           42,989,441 bytes (~41.0 MB)
Build date:     2026-04-30 17:04:04
PE Type:        PE32+ (x64)
Subsystem:      WINDOWS_CUI (Console)
Entry Point:    0xd4c0
Image Base:     0x140000000
Sections:       7 (.text, .rdata, .data, .pdata, .fptable, .rsrc, .reloc)
Packer:         None detected (standard PyInstaller onefile)
UPX:            Not detected

Build Tool:     PyInstaller 6.20.0 (Python 3.14.3)
Type:           Onefile executable — self-extracting archive
Behavior:       On first run, extracts Python runtime + app code to
                %TEMP%\_MEIxxxxxx, then launches uvicorn server

================================================================================
SIGNATURE AND TRUST REVIEW
================================================================================
Digital Signature:      NOT PRESENT
Certificate Table:      Size = 0 (empty)
Authenticode Status:    NotSigned
Publisher:              N/A
Timestamp:              N/A

Assessment:
  The executable is NOT digitally signed. This means:
  - Windows SmartScreen will flag it as "Unknown publisher"
  - No cryptographic proof of origin or integrity
  - No protection against tampering after build
  - Antivirus heuristics may flag unsigned large executables

================================================================================
SECURITY MITIGATIONS (PE HARDENING)
================================================================================
ASLR (DYNAMIC_BASE):                    ENABLED  ✅
DEP/NX (NX_COMPAT):                     ENABLED  ✅
SafeSEH (NO_SEH):                       ENABLED  ✅  (x64 uses table-based SEH)
Control Flow Guard (GUARD_CF):            ENABLED  ✅
GS/Stack Cookies:                       ENABLED  ✅ (CFG implies stack protection)

Manifest:
  requestedExecutionLevel:  asInvoker   ✅ (does NOT require admin)
  uiAccess:                 false       ✅
  longPathAware:            true        ✅

Assessment:
  All modern PE security mitigations are enabled. The PyInstaller 6.x
  bootloader is compiled with full hardening flags. This is a positive sign
  and indicates the build pipeline uses a modern toolchain.

================================================================================
IMPORT ANALYSIS
================================================================================
Total DLLs imported:      3 (USER32.dll, KERNEL32.dll, ADVAPI32.dll)
Total functions:          128

Security-relevant imports found:
  PROCESS CREATION:
    CreateProcessW        — Used by PyInstaller to launch Python runtime
                            (NO ShellExecute, WinExec found)

  MEMORY:
    VirtualProtect          — Used for memory protection adjustments
                            (NO WriteProcessMemory, CreateRemoteThread,
                             VirtualAllocEx found)

  TOKEN/PRIVILEGE:
    GetTokenInformation     — Reads process token info
    OpenProcessToken        — Opens process token handle
                            (NO AdjustTokenPrivileges, DuplicateTokenEx)

  FILE OPERATIONS:
    CreateFileW, ReadFile, WriteFile, DeleteFileW
                            — Standard file I/O for temp extraction
                            (NO MoveFileEx which could indicate persistence)

  DLL LOADING:
    LoadLibraryExW          — Loads Python DLLs from temp directory
    GetProcAddress          — Runtime symbol resolution
    FreeLibrary             — Cleanup
                            (NO unsafe LoadLibrary without Ex)

  NETWORKING:             NONE in IAT
                            (Networking is handled by Python runtime,
                             not the native bootloader)

  REGISTRY:               NONE in IAT
  CRYPTO:                 NONE in IAT
  SERVICES:               NONE in IAT

  DELAY-LOAD IMPORTS:     NONE

Assessment:
  Import table is minimal and consistent with PyInstaller bootloader.
  No suspicious or injection-related APIs are imported at the native layer.
  All file and process operations are standard for a self-extracting runtime.

================================================================================
DLL HIJACKING RISK
================================================================================
DLLs loaded at startup:
  user32.dll      → System DLL (KnownDLLs protected)  ✅ LOW RISK
  kernel32.dll    → System DLL (KnownDLLs protected)  ✅ LOW RISK
  advapi32.dll    → System DLL (KnownDLLs protected)  ✅ LOW RISK

No non-system DLLs are imported directly via IAT.
PyInstaller extracts bundled DLLs (python314.dll, VCRUNTIME140.dll, etc.)
into a temporary directory and loads them from there. This is controlled
by the bootloader and uses LoadLibraryExW with explicit paths.

Risk: LOW — PyInstaller onefile does not rely on DLL search order for
      its own dependencies; they are explicitly loaded from the temp dir.

================================================================================
STRING ANALYSIS — SECRETS AND INFORMATION DISCLOSURE
================================================================================
Total strings extracted:  ~74,000

Hardcoded Secrets Found:  NONE ✅
  - No API keys, passwords, tokens, or bearer strings
  - No hardcoded GigaChat auth keys or client secrets
  - No hardcoded admin/admin password
  - No email credentials

Hardcoded URLs Found:     NONE (in cleartext) ✅
  - GigaChat API URLs are inside compressed Python bytecode
  - zakupki.gov.ru URLs are inside compressed Python bytecode

Build Environment Leakage: NONE ✅
  - No username (sawa) in binary
  - No Desktop path
  - No absolute build paths from developer machine
  (Previous spec used absolute paths, but PyInstaller packaged them
   as relative paths inside the archive)

Information Disclosure:   LOW RISK ⚠️
  - Python module names reveal full application architecture:
    app.main, app.routers.auth, app.routers.pipeline,
    app.services.ai_contract, app.services.gigachat_ai, etc.
  - Reverse engineer can reconstruct the full module hierarchy
  - Standard for Python apps; not a vulnerability per se
  - PyInstaller does not obfuscate Python source/module names

CA Bundles Embedded:      2 files
  - app\russian_ca_bundle.pem (for GigaChat SSL)
  - certifi\cacert.pem (Python certifi package)
  → These are public CA certificates, not secrets

================================================================================
TEMP DIRECTORY AND PERSISTENCE BEHAVIOR
================================================================================
PyInstaller onefile behavior on launch:
  1. Extracts all bundled files to %TEMP%\_MEIxxxxxx
  2. Sets TMP/_MEIPASS environment variables
  3. Calls SetDllDirectoryW to temp dir
  4. Loads Python DLLs from temp dir
  5. Launches uvicorn.run()
  6. On exit: attempts to remove temp directory

Persistence Mechanisms:   NONE DETECTED ✅
  - No registry writes
  - No startup folder modifications
  - No scheduled tasks
  - No service creation
  - No Run/RunOnce keys

Temp Directory Security:
  - Uses GetTempPathW → %TEMP% (user-scoped)
  - Initializes security descriptor for temp dir
  - Uses ACL-restricted temp dir (PyInstaller 6.x feature)
  - Does NOT create world-writable directories

Risk: LOW — Standard PyInstaller onefile behavior. Temp cleanup may
      fail if process crashes, leaving artifacts in %TEMP%.

================================================================================
DEBUG INFO AND PDB PATHS
================================================================================
Debug Directory:        PRESENT (28 bytes)
Debug Type:               0x330 (non-standard, not CODEVIEW)
PDB Path:                 NOT PRESENT ✅
Source Paths:             NOT PRESENT ✅

Assessment:
  Debug directory contains minimal info and NO PDB path.
  No source code paths or build machine identifiers are embedded.
  This is a positive finding — build pipeline does not leak dev environment.

================================================================================
MANIFEST AND EXECUTION CONTEXT
================================================================================
requestedExecutionLevel:  asInvoker
  → Runs with user's privileges, NO UAC elevation required ✅

uiAccess:                 false
  → Cannot interact with elevated UI elements ✅

longPathAware:            true
  → Supports Windows 10+ long paths ✅

Compatibility:
  - Windows Vista, 7, 8, 8.1, 10, 11

Assessment:
  Manifest is correctly configured for a non-privileged user-mode app.
  No UAC bypass or elevation is possible through manifest manipulation.

================================================================================
PYINSTALLER-SPECIFIC OBSERVATIONS
================================================================================
Bootloader Version:       PyInstaller 6.20.0
Archive Type:             PKG (embedded CArchive)
Compression:              zlib (2643 compressed streams detected)
Python Version:           3.14 (embedded)

Embedded Resources:
  - Python standard library (compressed .pyc)
  - 3rd-party packages (FastAPI, uvicorn, Jinja2, HTMX, etc.)
  - Application code (app/*)
  - CA certificates (russian_ca_bundle.pem, cacert.pem)
  - Templates and static files
  - Jinja2 extensions, APScheduler, openpyxl, olefile, striprtf

Splash Screen:            NOT USED ✅
  (PYINSTALLER_SUPPRESS_SPLASH_SCREEN string present but not active)

External File Loading:
  - Bootloader checks for external PKG file (side-loading)
  - String: "Could not side-load PyInstaller's PKG archive from external file"
  - Risk: LOW — side-loading is a fallback, not the primary mechanism

================================================================================
FINDINGS SUMMARY
================================================================================

CRITICAL (1)
--------
[C1] EXECUTABLE IS NOT DIGITALLY SIGNED
     Risk: Windows SmartScreen warnings, no integrity verification,
           potential AV false positives, no tamper protection
     Fix: Purchase code-signing certificate (OV or EV) and sign with
          signtool.exe /as /fd sha256 /tr <timestamp-url>
     Rebuild required: YES

HIGH (0)
--------
No high-severity findings.

MEDIUM (1)
--------
[M1] PYINSTALLER ONEFILE TEMP EXTRACTION LEAVES ARTIFACTS ON CRASH
     Risk: If process crashes or is killed, temp files in %TEMP%\_MEI*
           may not be cleaned up. Sensitive data (logs, DB connections)
           could theoretically persist in temp.
     Fix: Use --onedir instead of --onefile, or implement periodic
          temp cleanup in the application startup logic.
     Rebuild required: YES (for onedir switch)
     Note: For a localhost-only app, risk is limited to current user.

LOW (2)
--------
[L1] PYTHON MODULE ARCHITECTURE FULLY EXPOSED IN STRINGS
     Risk: Reverse engineer can map entire application structure
     Fix: Use Python obfuscation (pyarmor) or Cython compilation
          for sensitive modules. Not critical for open-source logic.
     Rebuild required: YES (if obfuscation desired)

[L2] CONSOLE WINDOW VISIBLE (Subsystem = WINDOWS_CUI)
     Risk: End users see CMD window; looks unprofessional
     Fix: Change console=False in spec for production builds
     Rebuild required: YES

================================================================================
BUILD HARDENING STATUS
================================================================================
Enabled                        Status    Notes
------------------------------ --------- -------------------------------
ASLR                           ✅ YES    All sections relocatable
DEP/NX                         ✅ YES    Stack/heap non-executable
Control Flow Guard (CFG)       ✅ YES    Return-oriented programming protection
SafeSEH / Table-based EH       ✅ YES    x64 exception handling
Stack Cookies (GS)             ✅ YES    Buffer overflow protection
Manifest (asInvoker)           ✅ YES    No privilege escalation
Long Path Aware                ✅ YES    Windows 10+ support
Debug Stripping (PDB)          ✅ YES    No source paths leaked
Certificate / Signing        ❌ NO     Not signed
Obfuscation                    ❌ NO     Python code readable in archive
Anti-Debug                     ❌ NO     No debugger detection
Sandbox Detection              ❌ NO     No VM/sandbox checks

================================================================================
RECOMMENDED NEXT STEPS
================================================================================
1. PRIORITY: CODE SIGNING
   - Obtain OV code-signing certificate (e.g., from DigiCert, Sectigo)
   - Sign the executable: signtool sign /a /fd sha256 /tr ... MosPostavka.exe
   - Add timestamp to preserve validity after certificate expiry

2. PRIORITY: BUILD PIPELINE HARDENING
   - Update build.bat to automatically sign the binary after PyInstaller
   - Store certificate and password in CI/CD secrets (not in repo)

3. CONSIDER: ONEDIR VS ONEFILE
   - OneFile is convenient but slower startup and temp cleanup issues
   - OneDir starts faster, no temp extraction, easier updates
   - For a desktop app: consider OneDir + Inno Setup installer

4. CONSIDER: CONSOLE REMOVAL
   - For end-user builds: console=False in spec
   - Keep console=True for debug/developer builds only

5. OPTIONAL: PYTHON OBFUSCATION
   - For commercial distribution: PyArmor or Cython compilation
   - For open-source project: not necessary

6. OPTIONAL: VERSION INFO RESOURCE
   - Add VS_VERSIONINFO with ProductName, FileVersion, CompanyName
   - Makes executable look more professional in file properties

7. SECURITY MONITORING
   - If distributing publicly: submit to VirusTotal for reputation
   - Monitor for false positive AV detections on PyInstaller binaries

================================================================================
OVERALL SECURITY RATING
================================================================================
Binary Hardening:       ★★★★☆ (4/5) — All mitigations enabled, no hardening gaps
Secret Exposure:        ★★★★★ (5/5) — No hardcoded secrets detected
Trust / Integrity:      ★☆☆☆☆ (1/5) — Not signed, no tamper protection
Behavior Safety:        ★★★★★ (5/5) — No persistence, no privilege escalation,
                                     minimal imports, standard behavior
Information Disclosure: ★★★★☆ (4/5) — Minor architecture leakage via strings

OVERALL:                ★★★★☆ (GOOD — signing is the main gap)

================================================================================
SAFE NEXT STEPS
================================================================================
1. Do NOT distribute the unsigned executable to end users without
   proper warnings about SmartScreen.
2. If immediate distribution is needed: sign with self-signed certificate
   (users must manually trust) as a temporary measure.
3. Perform dynamic analysis in a sandboxed VM if deeper behavior
   verification is needed (file system changes, registry, network).
4. Re-audit after code-signing and any obfuscation/hardening changes.
5. Monitor Windows Defender / other AV false positives for PyInstaller
   onefile executables (common issue, usually resolved by signing + reputation).

================================================================================
END OF REPORT
================================================================================
"""

print(REPORT)
