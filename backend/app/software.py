"""Software library: installers and scripts uploaded to vCentral and installed on VMs by their agents.

The agent downloads the file over its authenticated, certificate-pinned connection, checks the SHA-256 that is part
of the signed task, and then runs an install script generated here (or the package's own install command). The
file's path is in VCENTRAL_FILE_1 (and the working directory is the download folder).
"""
from __future__ import annotations

import hashlib
import os
import re
import uuid
from pathlib import Path

from .config import get_settings

KINDS = {
    # kind: (platform, label, needs install args to be silent)
    "msi": ("windows", "Windows Installer package", False),
    "msu": ("windows", "Windows update package", False),
    "exe": ("windows", "Windows installer (EXE)", True),
    "ps1": ("windows", "PowerShell script", False),
    "bat": ("windows", "Batch script", False),
    "deb": ("linux", "Debian / Ubuntu package", False),
    "rpm": ("linux", "RPM package (RHEL, Rocky, Alma, SUSE)", False),
    "sh": ("linux", "Shell script (Linux / FreeBSD)", False),
    "run": ("linux", "Self-extracting installer (.run / .bin)", True),
    "pkg": ("bsd", "FreeBSD / pfSense package", False),
    "zip": ("windows", "ZIP archive (needs an install command)", True),
    "tar": ("linux", "Tar archive (needs an install command)", True),
    "other": ("linux", "Other file (needs an install command)", True),
}
EXTENSIONS = {".msi": "msi", ".msu": "msu", ".exe": "exe", ".ps1": "ps1", ".bat": "bat", ".cmd": "bat", ".deb": "deb",
              ".rpm": "rpm", ".sh": "sh", ".run": "run", ".bin": "run", ".pkg": "pkg", ".txz": "pkg", ".zip": "zip",
              ".tgz": "tar", ".gz": "tar", ".xz": "tar", ".tar": "tar"}
SAFE_NAME = re.compile(r"[^A-Za-z0-9._+-]")


class SoftwareError(ValueError):
    pass


def library_dir() -> Path:
    d = Path(get_settings().software_dir)
    d.mkdir(parents=True, exist_ok=True)
    return d


def clean_filename(name: str) -> str:
    base = os.path.basename((name or "").replace("\\", "/")).strip() or "file"
    base = SAFE_NAME.sub("_", base)[:200]
    return base.lstrip(".") or "file"


def guess_kind(filename: str) -> str:
    return EXTENSIONS.get(Path(filename.lower()).suffix, "other")


async def store_stream(stream, max_bytes: int) -> tuple[str, int, str]:
    """Write an upload stream into the library. Returns (stored_as, size, sha256)."""
    stored_as = f"{uuid.uuid4().hex}.bin"
    target = library_dir() / stored_as
    tmp = target.with_suffix(".part")
    h, size = hashlib.sha256(), 0
    try:
        with open(tmp, "wb") as out:
            async for chunk in stream:
                size += len(chunk)
                if size > max_bytes:
                    raise SoftwareError(f"The file is larger than the {max_bytes // 1048576} MB limit")
                h.update(chunk)
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        if size == 0:
            raise SoftwareError("The file is empty")
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return stored_as, size, h.hexdigest()


def path_of(stored_as: str) -> Path:
    p = (library_dir() / stored_as).resolve()
    if p.parent != library_dir().resolve():
        raise SoftwareError("Invalid file reference")
    return p


# -- install scripts -----------------------------------------------------------------------------------

def _ps(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


WIN_HEAD = r'''$ErrorActionPreference = 'Stop'
$file = $env:VCENTRAL_FILE_1
if (-not $file -or -not (Test-Path -LiteralPath $file)) { "[vcentral] The installer was not downloaded (agent 0.8.0 or later is needed)."; exit 1 }
"[vcentral] Installing {label} from $file"
'''
WIN_EXIT = r'''
$code = $p.ExitCode
if ($code -eq 3010 -or $code -eq 1641) { "[vcentral] Installed; Windows needs a reboot to finish (exit code $code)."; "VCENTRAL_REBOOT_REQUIRED=1"; exit 0 }
if ($code -ne 0) { "[vcentral] The installer failed with exit code $code."; exit $code }
"[vcentral] Installed successfully."
exit 0
'''


def _windows_script(kind: str, args: str, name: str) -> str:
    head = WIN_HEAD.replace("{label}", re.sub(r"[^\w .+-]", "", name))
    if kind == "msi":
        body = (f"$log = Join-Path $env:VCENTRAL_FILES_DIR 'install.log'\n"
                f"$argList = '/i \"' + $file + '\" /qn /norestart /l*v \"' + $log + '\" ' + {_ps(args)}\n"
                "$p = Start-Process -FilePath msiexec.exe -ArgumentList $argList -Wait -PassThru\n"
                "if ($p.ExitCode -ne 0 -and $p.ExitCode -ne 3010 -and (Test-Path $log)) { Get-Content $log -Tail 40 }\n")
    elif kind == "msu":
        body = ("$p = Start-Process -FilePath wusa.exe -ArgumentList ('\"' + $file + '\" /quiet /norestart') -Wait -PassThru\n"
                "if ($p.ExitCode -eq 2359302) { \"[vcentral] This update is already installed.\"; exit 0 }\n")
    elif kind == "exe":
        body = f"$p = Start-Process -FilePath $file -ArgumentList {_ps(args or ' ')} -Wait -PassThru\n"
    elif kind == "ps1":
        body = ("$p = Start-Process -FilePath powershell.exe -ArgumentList "
                f"('-NoProfile -ExecutionPolicy Bypass -File \"' + $file + '\" ' + {_ps(args)}) -Wait -PassThru -NoNewWindow\n")
    elif kind == "bat":
        body = f"$p = Start-Process -FilePath cmd.exe -ArgumentList ('/c \"\"' + $file + '\" ' + {_ps(args)} + '\"') -Wait -PassThru -NoNewWindow\n"
    else:
        raise SoftwareError(f"{kind} files need an install command")
    return head + body + WIN_EXIT


UNIX_HEAD = '''#!/bin/sh
file="$VCENTRAL_FILE_1"
if [ -z "$file" ] || [ ! -f "$file" ]; then echo "[vcentral] The installer was not downloaded (agent 0.8.0 or later is needed)."; exit 1; fi
echo "[vcentral] Installing {label} from $file"
'''


def _sh_quote(s: str) -> str:
    return "'" + s.replace("'", "'\\''") + "'"


def _unix_script(kind: str, args: str, name: str) -> str:
    head = UNIX_HEAD.replace("{label}", re.sub(r"[^\w .+-]", "", name))
    a = f" {args}" if args else ""
    if kind == "deb":
        body = ('export DEBIAN_FRONTEND=noninteractive\n'
                f'if command -v apt-get >/dev/null 2>&1; then apt-get install -y -q{a} "$file"; else dpkg -i{a} "$file"; fi\n')
    elif kind == "rpm":
        body = (f'if command -v dnf >/dev/null 2>&1; then dnf install -y{a} "$file"\n'
                f'elif command -v yum >/dev/null 2>&1; then yum localinstall -y{a} "$file"\n'
                f'elif command -v zypper >/dev/null 2>&1; then zypper -n install --allow-unsigned-rpm{a} "$file"\n'
                f'else rpm -Uvh{a} "$file"; fi\n')
    elif kind == "pkg":
        body = f'pkg add{a} "$file"\n'
    elif kind == "sh":
        body = f'if command -v bash >/dev/null 2>&1; then bash "$file"{a}; else sh "$file"{a}; fi\n'
    elif kind == "run":
        body = f'chmod +x "$file" && "$file"{a}\n'
    else:
        raise SoftwareError(f"{kind} files need an install command")
    return head + body + 'rc=$?\n[ $rc -eq 0 ] && echo "[vcentral] Installed successfully." || echo "[vcentral] The install failed (exit code $rc)."\nexit $rc\n'


def install_scripts(pkg) -> tuple[str | None, str | None]:
    """(unix_script, windows_script) for installing this package. A custom install command wins."""
    platform = pkg.platform
    if pkg.install_command and pkg.install_command.strip():
        cmd = pkg.install_command.strip()
        return (None, cmd) if platform == "windows" else (cmd, None)
    args = (pkg.install_args or "").strip()
    if platform == "windows":
        return None, _windows_script(pkg.kind, args, pkg.name)
    return _unix_script(pkg.kind, args, pkg.name), None
