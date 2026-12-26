"""NEXA-M5-008: only signed, allowlisted, current, once-only commands run on a node; updates are
signed, checked and reversible. Uses real OpenSSH signatures (ssh-keygen -Y)."""

import datetime as dt
import io
import json
import os
import shutil
import subprocess
import tarfile
import time
import types

import pytest

from v1.edge import admin

pytestmark = pytest.mark.skipif(not shutil.which("ssh-keygen"), reason="needs OpenSSH ssh-keygen")

SAT_NOON = dt.datetime(2026, 12, 26, 12, 0)     # inside the default window (weekend)
TUE_10 = dt.datetime(2026, 12, 29, 10, 0)       # a school-day morning: outside it
TUE_19 = dt.datetime(2026, 12, 29, 19, 0)       # a school-day evening: inside it
WED_05 = dt.datetime(2026, 12, 30, 5, 0)        # early morning, end of Tuesday's overnight window


def _key(d, name):
    p = os.path.join(d, name)
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", p], check=True)
    return p


@pytest.fixture
def keys(tmp_path):
    op = _key(tmp_path, "operator")
    rogue = _key(tmp_path, "rogue")
    signers = tmp_path / "admin_signers"
    signers.write_text(f'ops@nexa namespaces="nexa-admin,nexa-release" {open(op + ".pub").read().strip()}\n')
    conf = {"signers": str(signers), "windows": admin.DEFAULT_WINDOWS, "timezone": "Pacific/Port_Moresby"}
    return types.SimpleNamespace(op=op, rogue=rogue, conf=conf)


def _decide(env, keys, seen=frozenset(), local=SAT_NOON, school="hutjena", node="tegra-ubuntu"):
    return admin.decide(env, school, node, set(seen), keys.conf, local=local)


def test_signed_allowlisted_current_command_is_accepted(keys):
    env = admin.sign_command(admin.make_command("hutjena", "run_audit", issued_by="sehan"), keys.op)
    cmd, signer, refusal = _decide(env, keys, local=TUE_10)    # not disruptive: any time
    assert refusal is None and signer == "ops@nexa" and cmd["action"] == "run_audit"


def test_tampered_unknown_signer_wrong_target_expired_and_replayed_are_refused(keys):
    cmd = admin.make_command("hutjena", "restart_service", {"service": "nexa"})
    env = admin.sign_command(cmd, keys.op)
    tampered = json.loads(json.dumps(env))
    tampered["command"]["args"]["service"] = "ollama"
    assert "signature" in _decide(tampered, keys)[2]
    assert "signature" in _decide(admin.sign_command(cmd, keys.rogue), keys)[2]
    assert _decide(env, keys, school="pomnsoe")[2] == "for another school"
    assert _decide(admin.sign_command({**cmd, "node": "other"}, keys.op), keys)[2] == "for another node"
    assert "used once" in _decide(env, keys, seen={cmd["id"]})[2]
    old = admin.make_command("hutjena", "run_audit", ttl_s=60, not_before=time.time() - 3600)
    assert _decide(admin.sign_command(old, keys.op), keys)[2] == "outside its validity time"


def test_only_allowlisted_actions_with_valid_arguments(keys):
    with pytest.raises(ValueError):
        admin.make_command("hutjena", "shell", {"cmd": "rm -rf /"})
    with pytest.raises(ValueError):
        admin.make_command("hutjena", "restart_service", {"service": "sshd"})
    with pytest.raises(ValueError):
        admin.make_command("hutjena", "update_code", {"release": "main; reboot"})
    # A hand-made, validly signed command with an action outside the allowlist is still refused on the node.
    cmd = admin.make_command("hutjena", "run_audit")
    cmd["action"] = "shell"
    assert _decide(admin.sign_command(cmd, keys.op), keys)[2] == "action not on the allowlist"


def test_disruptive_actions_wait_for_the_maintenance_window_unless_emergency(keys):
    env = admin.sign_command(admin.make_command("hutjena", "restart_service", {"service": "nexa"}), keys.op)
    assert "maintenance window" in _decide(env, keys, local=TUE_10)[2]
    assert _decide(env, keys, local=TUE_19)[2] is None
    assert _decide(env, keys, local=WED_05)[2] is None           # the overnight window continues
    em = admin.sign_command(admin.make_command("hutjena", "reboot", emergency=True), keys.op)
    assert _decide(em, keys, local=TUE_10)[2] is None


def test_window_parsing():
    w = ["Mon-Fri 18:00-06:00", "Sat-Sun 00:00-24:00"]
    assert not admin.in_window(dt.datetime(2026, 12, 28, 6, 0), w)    # Monday 06:00: Sunday's day window has ended
    assert admin.in_window(dt.datetime(2026, 12, 27, 23, 59), w)      # Sunday night
    assert not admin.in_window(dt.datetime(2026, 12, 28, 12, 0), w)   # Monday noon
    assert admin.in_window(dt.datetime(2027, 1, 2, 5, 30), w)         # Saturday 05:30: Friday's night and Saturday


def _repo(tmp_path):
    r = tmp_path / "repo"
    (r / "v1" / "edge" / "deploy").mkdir(parents=True)
    (r / "v1" / "edge" / "deploy" / "install.sh").write_text("#!/bin/bash\necho services healthy as nexa-edge\n")
    (r / "v1" / "x.py").write_text("print(1)\n")
    for c in (["init", "-q"], ["add", "."], ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "r1"]):
        subprocess.run(["git", "-C", str(r), *c], check=True)
    return str(r)


def test_release_is_signed_and_checked(tmp_path, keys):
    out = tmp_path / "releases"
    m = admin.build_release(_repo(tmp_path), "HEAD", str(out), keys.op)
    env = json.load(open(out / f"{m['release']}.json"))
    tar = str(out / f"{m['release']}.tar")
    assert admin.check_release(env, tar, keys.conf["signers"], m["release"]) is None
    assert admin.check_release(env, tar, keys.conf["signers"], "deadbeef00") == "manifest is for another release"
    with open(tar, "ab") as fh:
        fh.write(b"tampered")
    assert admin.check_release(env, tar, keys.conf["signers"], m["release"]) == "bundle does not match the signed manifest"
    forged = {"manifest": env["manifest"], "signature": admin.sign_bytes(admin.canonical(env["manifest"]), keys.rogue,
                                                                         admin.NS_RELEASE)}
    assert "signature" in admin.check_release(forged, tar, keys.conf["signers"], m["release"])
    # An admin-namespace signature cannot be replayed as a release signature.
    cross = {"manifest": env["manifest"], "signature": admin.sign_bytes(admin.canonical(env["manifest"]), keys.op,
                                                                        admin.NS_ADMIN)}
    assert "signature" in admin.check_release(cross, tar, keys.conf["signers"], m["release"])


def test_unsafe_bundle_paths_are_refused(tmp_path):
    bad = tmp_path / "bad.tar"
    with tarfile.open(bad, "w") as tf:
        ti = tarfile.TarInfo("../../etc/cron.d/x")
        ti.size = 1
        tf.addfile(ti, io.BytesIO(b"x"))
    with pytest.raises(ValueError):
        admin._safe_extract(str(bad), str(tmp_path / "out"))


class FakeRun:
    def __init__(self, install_ok=True):
        self.calls, self.install_ok = [], install_ok

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        out = ""
        if any(str(c).endswith("install.sh") for c in cmd):
            out = "services healthy as nexa-edge, sandboxed" if self.install_ok else "ERROR: services still not healthy"
            rc = 0 if self.install_ok else 1
        elif cmd[:2] == ["systemctl", "is-active"]:
            rc = 0
        else:
            rc = 0
        return types.SimpleNamespace(returncode=rc, stdout=out, stderr="")


def _agent(tmp_path, keys, run):
    home = tmp_path / "edge"
    app = tmp_path / "app"
    (app / "prev" / "v1" / "edge" / "deploy").mkdir(parents=True)
    (app / "prev" / "v1" / "edge" / "deploy" / "install.sh").write_text("#!/bin/bash\n")
    (app / "prev" / "v1" / "edge" / "admin.py").write_text("# agent\n")
    (app / "prev" / "RELEASE.json").write_text(json.dumps({"release": "oldrel"}))
    ag = admin.Agent(str(home), "hutjena", conf=keys.conf, run=run, state_dir=str(tmp_path / "state"),
                     log_path=str(tmp_path / "admin.jsonl"), app=str(app), owner="nobody")
    ag.node = "tegra-ubuntu"
    ag.node_state = lambda force=False: {}
    return ag


def _drop(ag, env):
    p = os.path.join(ag.admin, "inbox", f"{env['command']['id']}.json")
    with open(p, "w") as fh:
        json.dump(env, fh)
    return p


def test_agent_runs_once_logs_and_reports(tmp_path, keys, monkeypatch):
    monkeypatch.setattr(admin, "local_now", lambda tz: SAT_NOON)
    run = FakeRun()
    ag = _agent(tmp_path, keys, run)
    env = admin.sign_command(admin.make_command("hutjena", "restart_service", {"service": "nexa"}, issued_by="sehan"),
                             keys.op)
    p = _drop(ag, env)
    [r] = ag.run_once()
    assert r["status"] == "ok" and r["signer"] == "ops@nexa" and ["systemctl", "restart", "nexa"] in run.calls
    assert not os.path.exists(p)
    assert os.path.exists(os.path.join(ag.admin, "results", f"{r['id']}.json"))
    log = [json.loads(ln) for ln in open(tmp_path / "admin.jsonl")]
    assert [x["status"] for x in log] == ["started", "ok"]
    # The same signed command dropped again (a replay) is refused, and nothing runs.
    n = len(run.calls)
    _drop(ag, env)
    [r2] = ag.run_once()
    assert r2["status"] == "refused" and "used once" in r2["detail"] and len(run.calls) == n


def test_agent_refuses_forged_and_runs_nothing(tmp_path, keys, monkeypatch):
    monkeypatch.setattr(admin, "local_now", lambda tz: SAT_NOON)
    run = FakeRun()
    ag = _agent(tmp_path, keys, run)
    _drop(ag, admin.sign_command(admin.make_command("hutjena", "reboot"), keys.rogue))
    [r] = ag.run_once()
    assert r["status"] == "refused" and run.calls == []


def test_update_installs_signed_release_and_rolls_back_on_failure(tmp_path, keys, monkeypatch):
    monkeypatch.setattr(admin, "local_now", lambda tz: SAT_NOON)
    for ok in (True, False):
        run = FakeRun(install_ok=ok)
        ag = _agent(tmp_path / str(ok), keys, run)
        m = admin.build_release(_repo(tmp_path / str(ok)), "HEAD", os.path.join(ag.admin, "releases"), keys.op)
        _drop(ag, admin.sign_command(admin.make_command("hutjena", "update_code", {"release": m["release"]}), keys.op))
        [r] = ag.run_once()
        installs = [c for c in run.calls if any(str(x).endswith("install.sh") for x in c)]
        if ok:
            assert r["status"] == "ok" and len(installs) == 1 and f"NEXA_RELEASE={m['release']}" in installs[0]
        else:
            # The failed install is followed by an install of the kept previous code.
            assert r["status"] == "failed" and "rolled back" in r["detail"] and len(installs) == 2
            assert "NEXA_RELEASE=oldrel" in installs[1]


def test_node_fetches_commands_and_releases_and_forwards_results(tmp_path, keys, monkeypatch):
    import asyncio

    from v1.edge import web
    from v1.knowledge import config
    monkeypatch.setattr(config, "EDGE_HOME", str(tmp_path / "edge"))
    monkeypatch.setattr(config, "EDGE_CORE_URL", "http://core")
    monkeypatch.setattr(config, "EDGE_CORE_TOKEN", "t")
    monkeypatch.setattr(config, "EDGE_SCHOOL_ID", "hutjena")
    rel_dir = tmp_path / "core-releases"
    m = admin.build_release(_repo(tmp_path), "HEAD", str(rel_dir), keys.op)
    env = admin.sign_command(admin.make_command("hutjena", "update_code", {"release": m["release"]}), keys.op)

    async def get(url):
        if url.endswith("/commands"):
            return 200, {"commands": [env]}
        if url.endswith("/manifest"):
            return 200, json.load(open(rel_dir / f"{m['release']}.json"))
        if url.endswith("/bundle"):
            return 200, open(rel_dir / f"{m['release']}.tar", "rb").read()
        return 404, None
    adm = tmp_path / "edge" / "admin"
    (adm / "results").mkdir(parents=True)
    (adm / "results" / "abc123.json").write_text(json.dumps({"id": "abc123", "status": "ok", "action": "run_audit"}))
    out = asyncio.run(web.admin_cycle(get=get))
    assert out == {"fetched": 1, "results": 1}
    assert (adm / "inbox" / f"{env['command']['id']}.json").exists()
    assert (adm / "releases" / f"{m['release']}.tar").read_bytes() == (rel_dir / f"{m['release']}.tar").read_bytes()
    st = web.edge_outbox_store().status()
    assert st["streams"]["admin"]["pending"] == 1
    # Fetched once only.
    assert asyncio.run(web.admin_cycle(get=get)) == {"fetched": 0, "results": 0}


def test_approved_operator_list_holds_only_valid_public_keys(tmp_path):
    from pathlib import Path
    signers = Path(__file__).resolve().parents[1] / "edge" / "deploy" / "admin_signers"
    lines = [ln for ln in signers.read_text().splitlines() if ln.strip() and not ln.startswith("#")]
    assert lines, "at least one approved operator"
    for ln in lines:
        principal, opts, ktype, key, *_ = ln.split()
        assert "@" in principal and opts == 'namespaces="nexa-admin,nexa-release"'
        assert ktype in ("ssh-ed25519", "ecdsa-sha2-nistp256", "sk-ssh-ed25519@openssh.com")
        assert "PRIVATE" not in signers.read_text()
        p = tmp_path / "k.pub"
        p.write_text(f"{ktype} {key}\n")
        subprocess.run(["ssh-keygen", "-l", "-f", str(p)], check=True, capture_output=True)


def test_no_rollback_to_code_without_the_agent(tmp_path, keys):
    ag = _agent(tmp_path, keys, FakeRun())
    os.remove(os.path.join(ag.app, "prev", "v1", "edge", "admin.py"))
    ok, why = ag.rollback_code()
    assert not ok and "no admin agent" in why


def test_cli_release_accepts_build_as_in_the_runbook(monkeypatch):
    import sys

    from v1.edge import cli
    seen = {}
    monkeypatch.setattr(cli, "_release", lambda a: seen.setdefault("a", a) and 0)
    for argv in (["release", "build", "--commit", "HEAD", "--key", "k"], ["release", "--commit", "HEAD", "--key", "k"]):
        seen.clear()
        monkeypatch.setattr(sys, "argv", ["cli", *argv])
        cli.main()
        assert seen["a"].commit == "HEAD" and seen["a"].action == "build"


def test_results_show_the_telling_line():
    from v1.edge.cli import _headline
    assert _headline("== network\\n== code\\nservices healthy as nexa-edge, sandboxed\\n{json}") == \
        "services healthy as nexa-edge, sandboxed"
    assert _headline("install failed; rolled back: ok\\n== network") == "install failed; rolled back: ok"
    assert _headline("0 FAIL, 5 WARN") == "0 FAIL, 5 WARN"
    assert _headline(None) == ""
