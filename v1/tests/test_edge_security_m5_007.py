"""NEXA-M5-007: the edge security audit is read-only and never prints a secret."""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
AUDIT = ROOT / "v1/edge/deploy/security_audit.sh"
SENTINEL = "SENTINEL-" + "f3a9c1d2e4b5a6978877665544332211"


def test_audit_script_is_valid_bash_and_read_only():
    subprocess.run(["bash", "-n", str(AUDIT)], check=True)
    src = AUDIT.read_text()
    # No command that changes the system.
    for bad in (r"\brm\s", r"\bchmod\s", r"\bchown\s", r"\bsystemctl\s+(start|stop|restart|enable|disable)",
                r"\bufw\s+(allow|deny|enable|--force)", r"\bapt(-get)?\s+(install|remove|upgrade)", r"\bsed\s+-i",
                r"\bmv\s", r"\btee\s", r">\s*/etc/"):
        assert not re.search(bad, src), bad
    # Never reads a secret file's contents.
    assert not re.search(r'\b(cat|source|\.)\s+"?\$(EDGE_ENV|V0_ENV)', src)


def test_every_check_id_is_in_the_checklist():
    ids = set(re.findall(r"\b(H\d+\.\d+)\b", AUDIT.read_text()))
    doc = (ROOT / "docs/architecture/NEXA-M5-007-edge-security.md").read_text()
    missing = sorted(i for i in ids if i not in doc and not i.endswith(".0"))
    assert not missing, f"audit checks not in the checklist: {missing}"


@pytest.mark.skipif(os.geteuid() != 0 or not shutil.which("ss"), reason="needs root, as on a node")
def test_audit_never_prints_secret_values(tmp_path):
    edge, v0 = tmp_path / "edge.env", tmp_path / "v0.env"
    for f in (edge, v0):
        f.write_text(f"NEXA_IDENTITY_SECRET={SENTINEL}\nNEXA_DB_PASSWORD={SENTINEL}\nOPENAI_API_KEY=sk-{SENTINEL}\n")
        f.chmod(0o644)  # world-readable on purpose: must be reported, by name only
    env = {**os.environ, "EDGE_ENV": str(edge), "V0_ENV": str(v0), "EDGE_HOME": str(tmp_path / "home"),
           "V0_HOME": str(tmp_path / "v0")}
    out = subprocess.run(["bash", str(AUDIT)], capture_output=True, text=True, env=env, timeout=240).stdout
    assert SENTINEL not in out
    assert f"FAIL H5.1   {edge} is world-accessible" in out
    assert re.search(r"^RESULT \d+ FAIL, \d+ WARN$", out, re.M)


CREDENTIAL_PATTERNS = {
    "OpenAI key": r"sk-(?:proj-)?[A-Za-z0-9_-]{32,}",
    "AWS access key": r"AKIA[0-9A-Z]{16}",
    "private key": r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----",
    "GitHub token": r"gh[pousr]_[A-Za-z0-9]{36,}",
    "Tailscale key": r"tskey-[A-Za-z0-9-]{20,}",
    "Slack token": r"xox[baprs]-[A-Za-z0-9-]{20,}",
    "Google API key": r"AIza[0-9A-Za-z_-]{35}",
    "Cloudflare tunnel token": r"eyJhIjoi[A-Za-z0-9_-]{40,}",
}
SECRET_ASSIGN = re.compile(
    r"\b(OPENAI_API_KEY|AWS_SECRET_ACCESS_KEY|NEXA_[A-Z_]*(?:KEY|TOKEN|SECRET|PASSWORD))\s*[=:]\s*[\"']?"
    r"([A-Za-z0-9/+_.-]{20,})")
PLACEHOLDER = re.compile(r"^(some|your|change|example|dummy|test|fake|placeholder|xxx|ci-only|not-a-secret|<)", re.I)


def test_no_credentials_in_repo():
    """M1-006 / M5-007: no active credential in any tracked file (source, docs, evidence, scripts)."""
    files = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout.split(b"\0")
    hits = []
    for name in filter(None, files):
        p = ROOT / name.decode()
        if not p.is_file() or p.suffix in {".png", ".jpg", ".jpeg", ".pdf", ".mbz", ".gz", ".zip", ".sqlite"}:
            continue
        if p.name == "global-bundle.pem":  # AWS RDS public CA certificates
            continue
        try:
            text = p.read_text(errors="ignore")
        except OSError:
            continue
        for kind, pat in CREDENTIAL_PATTERNS.items():
            if re.search(pat, text):
                hits.append(f"{name.decode()}: {kind}")
        for m in SECRET_ASSIGN.finditer(text):
            val = m.group(2)
            if not PLACEHOLDER.search(val) and "$" not in val and not p.name.startswith("test_"):
                hits.append(f"{name.decode()}: {m.group(1)} has a literal value")
    assert not hits, "credentials in the repository (rotate them, then remove): " + "; ".join(hits)


HARDEN = ROOT / "v1/edge/deploy/harden.sh"


def test_harden_script_plans_unless_applied():
    subprocess.run(["bash", "-n", str(HARDEN)], check=True)
    src = HARDEN.read_text()
    basics = src[src.index("basics() {"):src.index("firewall() {")]
    # In basics, every change goes through do_ (which only runs with --apply).
    inside = None  # the quote that closes the current do_ "..." bash -c block
    for line in basics.splitlines():
        t = line.strip()
        if inside:
            if t.endswith(inside):
                inside = None
            continue
        m = re.search(r"\bdo_ .*bash -c (['\"])", t)
        if m:
            if not t.endswith(m.group(1)) or t.endswith("-c " + m.group(1)):
                inside = m.group(1)
            continue
        if t.startswith("systemctl list-unit-files"):  # read-only query
            continue
        if re.match(r"(chmod|chown|systemctl|ufw|apt-get|mkdir|printf .*>|mv|rm)\b", t):
            raise AssertionError(f"change outside do_: {t}")
    fw = src[src.index("firewall() {"):src.index('case "$CMD" in')]
    assert fw.index('[ "$APPLY" = yes ] || {') < fw.index("ufw --force reset")
    # The firewall always comes with a self-undo, set before it is switched on.
    assert fw.index("systemd-run --quiet --on-active") < fw.index("ufw --force enable")
    # SSH changes are tested before reload, and passwords go off only when every admin has a key.
    assert "if sshd -t; then systemctl reload ssh" in basics
    assert "KEYS_ONLY refused" in basics


def test_identity_folder_is_traverse_only():
    src = (ROOT / "v1/edge/identity.py").read_text()
    assert "os.chmod(self.dir, 0o711)" in src and "0o755" not in src


def test_installer_runs_services_as_own_account_sandboxed_with_fallback():
    src = (ROOT / "v1/edge/deploy/install.sh").read_text()
    assert 'RUN_AS="${NEXA_EDGE_USER:-nexa-edge}"' in src
    assert "useradd --system" in src and "--shell /usr/sbin/nologin" in src
    # The service cannot change its own code or Python environment.
    assert "chown -R root:root /opt/nexa-edge && chmod -R go-w /opt/nexa-edge" in src
    assert 'sudo -u "$RUN_AS" "$VENV/bin/pip"' not in src
    # Sandbox installed as a drop-in, and removed again if the services do not come back healthy.
    assert "60-hardening.conf" in src and "rm -f /etc/systemd/system/nexa-edge-*.service.d/60-hardening.conf" in src
    conf = (ROOT / "v1/edge/deploy/nexa-edge-hardening.conf").read_text()
    for d in ("NoNewPrivileges=yes", "ProtectSystem=strict", "ReadWritePaths=/var/lib/nexa-edge", "PrivateTmp=yes",
              "CapabilityBoundingSet=", "ProtectHome=yes"):
        assert d in conf, d


def test_core_tunnel_runs_as_service_account_with_protected_key_and_restore():
    unit = (ROOT / "v1/edge/deploy/nexa-core-tunnel.service").read_text()
    assert "User=nexa-edge" in unit and "-F /etc/nexa-edge/tunnel/ssh_config" in unit
    assert "-L 127.0.0.1:18103:127.0.0.1:8103" in unit  # bound to this node only
    for d in ("NoNewPrivileges=yes", "ProtectSystem=strict", "CapabilityBoundingSet="):
        assert d in unit
    src = HARDEN.read_text()
    t = src[src.index("tunnel() {"):src.index('case "$CMD" in')]
    # Key readable by the service, owned by root (ssh accepts a group-readable key it does not own).
    assert 'install -m 640 -o root -g "$TO" "$KEY" "$D/id_tunnel"' in t
    assert "StrictHostKeyChecking yes" in t and "UpdateHostKeys no" in t
    # Plan unless applied; restore the old unit if the tunnel does not come up.
    assert t.index('[ "$APPLY" = yes ] || {') < t.index("install -d -m 750")
    assert 'mv "$U.bak-m5-007" "$U"' in t
    assert "inh=" in t  # 'in' is reserved in awk
