"""Turn agent-install failures into a plain explanation: what happened, why, and how to fix it.

Used for installs through VMware Tools (push jobs). Each rule matches text from the error / installer output and
returns {"title", "why", "fix": [steps], "retry_unpinned": bool}.
"""
from __future__ import annotations

import hashlib
import re
import socket
import ssl
from urllib.parse import urlsplit

from .agents import certificate_fingerprint


def served_fingerprint(server_url: str, timeout: float = 5) -> str | None:
    """SHA-256 of the certificate vCentral's own address really serves (as seen from the vCentral server)."""
    try:
        u = urlsplit(server_url)
        ctx = ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        with socket.create_connection((u.hostname, u.port or 443), timeout=timeout) as raw:
            with ctx.wrap_socket(raw, server_hostname=u.hostname) as tls:
                der = tls.getpeercert(binary_form=True)
        return hashlib.sha256(der).hexdigest() if der else None
    except (OSError, ValueError):
        return None


def _fingerprint_help(text: str, server_url: str | None) -> dict:
    seen = (re.search(r"sha256 ([0-9a-f]{8,64})", text) or [None, ""])[1]
    pinned = certificate_fingerprint() or ""
    served = served_fingerprint(server_url) if server_url else None
    host = urlsplit(server_url).hostname if server_url else "the vCentral server"
    if served and pinned and served != pinned:
        return {
            "title": "vCentral's web server is using a different certificate than vCentral expects",
            "why": ("The certificate file vCentral pins for agents was replaced, but the web server (nginx) still serves "
                    "the old one (or the other way round). Agents compare the two and refuse to connect."),
            "fix": ["On the vCentral server run: sudo systemctl reload nginx",
                    "Then click Try again."],
            "retry_unpinned": False,
        }
    if served and seen and not served.startswith(seen):
        return {
            "title": "Something on this VM or its network is intercepting HTTPS",
            "why": (f"vCentral serves certificate {served[:16]}…, but the agent on this VM received {seen[:16]}…. "
                    "The certificate is being swapped on the way, almost always by security software doing HTTPS "
                    "inspection (DLP, antivirus web protection, a proxy or firewall). The agent refuses on purpose: "
                    "otherwise that software could read or change its traffic."),
            "fix": [f"Best: in the DLP / antivirus / proxy, exclude {host} (port 443) from HTTPS inspection, then click Try again.",
                    "Or: retry without certificate pinning. The agent then trusts the certificates this VM trusts "
                    "(including the inspection product's), so it works, but that product can see the agent's traffic."],
            "retry_unpinned": True,
        }
    return {
        "title": "The certificate the agent received is not vCentral's",
        "why": ("Agents only accept vCentral's own certificate (pinned by its fingerprint). This VM received a "
                "different one: either the vCentral certificate changed, or security software / a proxy on the way "
                "replaces certificates (HTTPS inspection)."),
        "fix": [f"If vCentral's certificate was replaced: reload nginx on the vCentral server (sudo systemctl reload nginx).",
                f"If the VM has DLP / antivirus web protection or goes through a proxy: exclude {host} from HTTPS inspection.",
                "Or retry without certificate pinning (see below)."],
        "retry_unpinned": True,
    }


RULES: list[tuple[str, dict]] = [
    (r"unknown authority|certificate is not trusted|x509: certificate signed by", {
        "title": "This VM does not trust vCentral's certificate",
        "why": "The agent was installed without certificate pinning, and vCentral uses a self-signed certificate that "
               "this VM's trusted certificate list does not contain.",
        "fix": ["Install with certificate pinning (the default).",
                "Or give vCentral a certificate from your company CA."],
    }),
    (r"expired or is not yet valid|certificate has expired|not yet valid", {
        "title": "Certificate date check failed",
        "why": "Either the VM's clock is wrong (most common after restoring a snapshot) or vCentral's certificate expired.",
        "fix": ["Fix the VM's date and time (sync with NTP / the domain), then try again.",
                "If the VM's time is right, renew vCentral's certificate."],
    }),
    (r"connection refused|actively refused", {
        "title": "The VM reached the vCentral server, but nothing answered on the HTTPS port",
        "why": "The web server (nginx) on vCentral is stopped, or the address/port agents use is wrong.",
        "fix": ["On the vCentral server: sudo systemctl status nginx vcentral-api",
                "Check that agents use the right address (VCENTRAL_PUBLIC_URL in /etc/vcentral/vcentral.env)."],
    }),
    (r"i/o timeout|timed out|no route to host|network is unreachable|deadline exceeded|connectex: a connection attempt failed", {
        "title": "The VM cannot reach the vCentral server over the network",
        "why": "A firewall, VLAN or routing rule blocks the VM from vCentral on TCP 443, or the VM has no working network.",
        "fix": ["From the VM test: Windows: Test-NetConnection <vCentral IP> -Port 443   Linux: curl -kI https://<vCentral IP>",
                "Allow the VM to reach vCentral on TCP 443 (Windows Firewall outbound rules, network firewall).",
                "If the VM must use a proxy, use the command install and allow vCentral's address directly."],
    }),
    (r"no such host|name resolution|could not resolve", {
        "title": "The VM cannot resolve vCentral's name",
        "why": "Agents are told to use a host name the VM's DNS does not know.",
        "fix": ["Set VCENTRAL_PUBLIC_URL to an IP address (e.g. https://192.168.14.140), or add the name to DNS."],
    }),
    (r"token (was )?rejected|invalid token|token .*(expired|used)|enrollment token", {
        "title": "The one-time enrollment token was not accepted",
        "why": "Each install uses a token valid for one VM and a limited time. It expired, or was already used.",
        "fix": ["Click Try again: vCentral creates a fresh token for each attempt."],
    }),
    (r"sudoers.*(syntax|parse error|missing line terminator)|(syntax|parse) error.*sudoers|missing line terminator", {
        "title": "sudo is broken on this VM",
        "why": "A file in /etc/sudoers.d has a format error, so sudo refuses to run anything for anyone. "
               "This is a problem in the VM, not in vCentral.",
        "fix": ["In the VM console fix the file named in the output, e.g.: pkexec sh -c 'echo >> /etc/sudoers.d/<file>'",
                "Check with: sudo true    Then try again, or install as root."],
    }),
    (r"may not use sudo|not in the sudoers|not allowed to execute", {
        "title": "This user may not use sudo",
        "why": "The account logged in fine but is not in the sudo / wheel group.",
        "fix": ["Use root, or an account in the sudo (Ubuntu/Debian) or wheel (RHEL family) group."],
    }),
    (r"incorrect password|did not accept the password", {
        "title": "sudo rejected the password",
        "why": "VMware Tools accepted the login, but sudo asked for the password again and refused it (it may differ, or "
               "sudo may be set up with another authentication method).",
        "fix": ["Check the password, or use root."],
    }),
    (r"cannotaccessfile|could not copy the agent", {
        "title": "vCentral could not copy the agent into the VM",
        "why": "The login cannot write to the target folder, or vCentral cannot reach the ESXi host on TCP 443 (files go through the host).",
        "fix": ["Use root / Administrator (or a sudo user on Linux).",
                "Make sure the vCentral server can reach the ESXi hosts on TCP 443."],
    }),
    (r"nopermission|not have the required permission|permission to perform", {
        "title": "vCentral's vCenter account lacks a permission",
        "why": "Copying and running files in a VM needs Guest operations privileges in vCenter.",
        "fix": ["Give vCentral's vCenter role: Virtual machine > Guest operations > modifications, program execution, queries."],
    }),
    (r"must run as root|elevated prompt|access is denied", {
        "title": "The installer did not get administrator rights",
        "why": "On Windows, local accounts other than the built-in Administrator get a limited token when used remotely "
               "(UAC remote restrictions), so the installer cannot create a service.",
        "fix": ["Use the built-in Administrator account or a domain account in the local Administrators group.",
                "Or use Run a command and paste it into PowerShell opened with Run as administrator."],
    }),
    (r"invalidguestlogin|failed to authenticate|guestauth|invalid user name or password|login failure", {
        "title": "The VM did not accept this login",
        "why": "VMware Tools passed the user name and password to the VM, and the VM rejected them.",
        "fix": ["Check the password. Domain accounts: DOMAIN\\user or user@domain.",
                "Windows: the account must be allowed to log on locally; Linux: the account must not be locked."],
    }),
    (r"guestoperationsunavailable|toolsunavailable|tools.*not running|guestcomponentsoutofdate", {
        "title": "VMware Tools in the VM is not ready",
        "why": "Installing through VMware Tools needs Tools running and reasonably current in the VM.",
        "fix": ["Wake the VM / start VMware Tools (Install / Start button next to the Tools status), then try again.",
                "Or use Run a command."],
    }),
    (r"virus|potentially unwanted|blocked by|threat", {
        "title": "Security software blocked the agent",
        "why": "Antivirus / EDR on the VM quarantined or blocked the agent program.",
        "fix": ["Allow C:\\Program Files\\vCentral\\ (Windows) or /usr/local/bin/vcentral-agent (Linux) in the security product, then try again."],
    }),
]


def explain(error: str | None, output: str | None = None, server_url: str | None = None) -> dict | None:
    text = f"{error or ''}\n{output or ''}"
    low = text.lower()
    if not low.strip():
        return None
    if "pinned fingerprint" in low:
        return _fingerprint_help(low, server_url)
    for pattern, info in RULES:
        if re.search(pattern, low):
            return {**info, "retry_unpinned": False}
    return None
