"""NEXA-M5-009: a school node's configuration, without secrets, kept at core.

The root admin agent (admin.py) writes EDGE_HOME/admin/profile.json every 6 hours. The node
sends it to core through the outbox whenever it changes (stream 'profile', kind 'node_profile';
registry flow E11). A rebuild starts from core's copy: `edge.cli profile --school <school>` there.

It records what a rebuild needs and nobody should have to remember:
  - the platform: L4T release, OS, kernel;
  - the static network settings;
  - the firewall and SSH settings, and the maintenance window;
  - the non-secret settings in edge.env and v0.env;
  - the models with their digests, and the Ollama settings;
  - the code release, chat version and curriculum package.

Secrets are never included. A setting whose name contains KEY, TOKEN, SECRET, PASSWORD, PASS or
PWD is left out, and so is any value that looks like a credential. Those are regenerated on the
node or issued by core at enrolment.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import subprocess
import time
from typing import Any, Callable, Optional

SCHEMA = "nexa.node-profile/1"
SECRET_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASS|PWD|CREDENTIAL)", re.I)
SECRET_VALUE = re.compile(r"^(eyJ[\w-]+\.[\w-]+\.[\w-]+|[0-9a-f]{32,}|[A-Za-z0-9+/_-]{40,}={0,2}|sk-[\w-]{16,}|-----BEGIN)")
KEYS = {"schema", "at", "school", "node", "platform", "network", "firewall", "ssh", "admin", "edge_env", "v0_env",
        "models", "ollama", "versions", "services", "tunnel"}


def _sh(cmd: list[str], run: Callable = subprocess.run) -> str:
    try:
        r = run(cmd, capture_output=True, text=True, timeout=30)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _ollama_api(path: str) -> Any:
    """Ollama's own HTTP API on this node. The CLI needs $HOME, which a root systemd service does not have
    (Hutjena, 27 Dec: models came back empty)."""
    import urllib.request
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434" + path, timeout=5) as r:
            return json.loads(r.read())
    except (OSError, ValueError):
        return None


def rules_to_settings(rules: list[str]) -> dict[str, str]:
    """harden.sh's settings read back from the active ufw rules, for nodes hardened before harden.env existed."""
    by_port: dict[str, list[str]] = {"22": [], "8000": [], "8103": []}
    for r in rules:
        f = r.split()
        if len(f) >= 3 and "ALLOW" in f and " on " not in r and "(v6)" not in r:
            port = f[0].split("/")[0]
            src = f[f.index("ALLOW") + 1]
            if port in by_port and src != "Anywhere" and src not in by_port[port]:
                by_port[port].append(src)
    names = {"22": "ADMIN_SOURCES", "8000": "CHAT_SOURCES", "8103": "LMS_SOURCES"}
    return {names[p]: " ".join(v) for p, v in by_port.items() if v}


def safe_env(path: str) -> dict[str, str]:
    """The non-secret settings of an env file."""
    out: dict[str, str] = {}
    try:
        lines = open(path).read().splitlines()
    except OSError:
        return out
    for ln in lines:
        ln = ln.strip()
        if not ln or ln.startswith("#") or "=" not in ln:
            continue
        k, v = ln.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if SECRET_NAME.search(k) or SECRET_VALUE.search(v):
            continue
        out[k] = v
    return out


def contains_secret(obj: Any, name: str = "") -> bool:
    if isinstance(obj, dict):
        return any(contains_secret(v, str(k)) for k, v in obj.items()) or any(SECRET_NAME.search(str(k)) and
                                                                              obj[k] not in (None, "", [], {})
                                                                              for k in obj)
    if isinstance(obj, list):
        return any(contains_secret(v, name) for v in obj)
    return isinstance(obj, str) and bool(SECRET_VALUE.search(obj))


def collect(home: str, school: str, run: Callable = subprocess.run, etc: str = "/etc",
            api: Optional[Callable[[str], Any]] = _ollama_api) -> dict[str, Any]:
    p: dict[str, Any] = {"schema": SCHEMA, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                         "school": school, "node": socket.gethostname()}
    l4t = _sh(["head", "-1", f"{etc}/nv_tegra_release"], run).strip()
    osr = {}
    try:
        osr = dict(ln.strip().split("=", 1) for ln in open(f"{etc}/os-release") if "=" in ln)
    except OSError:
        pass
    p["platform"] = {"l4t": l4t or None, "os": osr.get("PRETTY_NAME", "").strip('"') or None,
                     "kernel": os.uname().release}
    con = ""
    for ln in _sh(["nmcli", "-t", "-f", "NAME,DEVICE,TYPE", "con", "show", "--active"], run).splitlines():
        name, dev, typ = (ln.split(":") + ["", "", ""])[:3]
        if dev not in ("lo", "tailscale0") and "loopback" not in typ and not dev.startswith("docker"):
            con = name
            break
    if con:
        vals = _sh(["nmcli", "-g", "ipv4.method,ipv4.addresses,ipv4.gateway,ipv4.dns", "con", "show", con], run).splitlines()
        vals += [""] * (4 - len(vals))
        p["network"] = {"connection": con, "method": vals[0], "addresses": vals[1], "gateway": vals[2], "dns": vals[3]}
    ufw = _sh(["ufw", "status"], run)
    rules = [ln.strip() for ln in ufw.splitlines() if "ALLOW" in ln or "DENY" in ln]
    settings = safe_env(f"{etc}/nexa-edge/harden.env")
    p["firewall"] = {"settings": settings or rules_to_settings(rules),
                     "settings_from": "harden.env" if settings else "ufw rules",
                     "rules": rules, "active": "Status: active" in ufw}
    try:
        ssh = [ln.strip() for ln in open(f"{etc}/ssh/sshd_config.d/01-nexa-hardening.conf") if ln.strip()]
    except OSError:
        ssh = []
    p["ssh"] = {"hardening": ssh}
    try:
        p["admin"] = json.load(open(f"{etc}/nexa-edge/admin.json"))
    except (OSError, ValueError):
        p["admin"] = None
    # The tunnel's endpoints and the host keys it trusts (public), so a rebuild can set it up again.
    tun: dict[str, Any] = {}
    try:
        host = None
        for ln in open(f"{etc}/nexa-edge/tunnel/ssh_config"):
            f = ln.split()
            if len(f) >= 2 and f[0] == "Host":
                host = f[1]
            elif len(f) >= 2 and host in ("nexa-jump", "nexa-core") and f[0] in ("HostName", "User"):
                tun.setdefault(host, {})[f[0].lower()] = f[1]
        fps = _sh(["ssh-keygen", "-l", "-f", f"{etc}/nexa-edge/tunnel/known_hosts"], run).split("\n")
        tun["trusted_hosts"] = sorted({ln.split()[1] for ln in fps if len(ln.split()) > 1})
    except OSError:
        pass
    p["tunnel"] = tun or None
    p["edge_env"] = safe_env(f"{etc}/nexa-edge/edge.env")
    p["v0_env"] = safe_env(f"{etc}/nexa-v0/v0.env")
    models = []
    tags = api("/api/tags") if api else None
    if tags and isinstance(tags.get("models"), list):
        models = [{"name": m["name"], "digest": str(m.get("digest", ""))[:12]} for m in tags["models"] if m.get("name")]
    else:
        for ln in _sh(["ollama", "list"], run).splitlines()[1:]:
            f = ln.split()
            if len(f) >= 2:
                models.append({"name": f[0], "digest": f[1]})
    p["models"] = sorted(models, key=lambda m: m["name"])
    od = f"{etc}/systemd/system/ollama.service.d"
    env_lines = []
    for n in sorted(os.listdir(od)) if os.path.isdir(od) else []:
        try:
            env_lines += [ln.strip() for ln in open(os.path.join(od, n)) if ln.strip().startswith("Environment")]
        except OSError:
            pass
    ver = (api("/api/version") or {}).get("version") if api else None
    if not ver:
        ver = (_sh(["ollama", "--version"], run).split() or [None])[-1]
    p["ollama"] = {"version": ver,
                   "environment": [e for e in env_lines if not SECRET_NAME.search(e)]}
    vers: dict[str, Any] = {}
    try:
        vers["code"] = json.load(open("/opt/nexa-edge/app/RELEASE.json"))
    except (OSError, ValueError):
        vers["code"] = None
    try:
        vers["chat"] = hashlib.sha256(open("/opt/nexa-v0/main.py", "rb").read()).hexdigest()[:12]
    except OSError:
        vers["chat"] = None
    try:
        vers["package"] = int(open(os.path.join(home, "current")).read().strip())
    except (OSError, ValueError):
        vers["package"] = None
    p["versions"] = vers
    units = ("nexa", "nexa-edge-gateway", "nexa-edge-knowledge", "nexa-core-tunnel", "ollama", "mariadb", "ufw",
             "nexa-edge-admin.timer", "unattended-upgrades", "apt-daily-upgrade.timer")
    st = _sh(["systemctl", "is-enabled", *units], run).split()
    p["services"] = dict(zip(units, st + ["unknown"] * (len(units) - len(st))))
    if contains_secret({k: v for k, v in p.items() if k not in ("models",)}):
        raise ValueError("refusing to record a profile that looks like it contains a secret")
    return p


def digest(profile: dict) -> str:
    body = {k: v for k, v in profile.items() if k != "at"}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16]
