"""NEXA-M5-009: rebuild a node without copying secrets; recover damaged local state; keep the
configuration (without secrets) at core."""

import json
import os
import sqlite3
import subprocess
import time
import types
from pathlib import Path

import pytest

from v1.edge import enroll, profile, recover
from v1.edge.inbox import Inbox, Rejected, validate
from v1.edge.outbox import Outbox

MASTER = bytes(range(32))


def _issue(sub, roles, typ, ttl, extra):
    return json.dumps({"sub": sub, "roles": roles, "typ": typ, "ttl": ttl, **extra})


# ---- enrolment -----------------------------------------------------------------------------------

def _registered(d):
    """NEXA-M6-001: a node is registered at core before it can be enrolled."""
    from v1.edge.registry import Registry
    Registry.at(str(d)).register("hutjena", "tegra-ubuntu", actor="sehan")

def test_code_enrols_once_for_one_node_and_never_stores_the_code(tmp_path):
    _registered(tmp_path)
    code = enroll.make_code(str(tmp_path), "hutjena", "tegra-ubuntu", ttl_s=600, issued_by="sehan")
    assert code.startswith("NX-") and len(code.replace("-", "")) == 22
    stored = " ".join(p.read_text() for p in (tmp_path / "enroll").glob("*.json"))
    assert code not in stored and code.replace("NX-", "") not in stored
    out = enroll.redeem(str(tmp_path), code.lower(), "tegra-ubuntu", MASTER, _issue)   # typed in lower case: fine
    tok = json.loads(out["core_token"])
    assert tok["sub"] == "edge:hutjena:tegra-ubuntu" and tok["roles"] == ["edge_node"] and tok["school_id"] == "hutjena"
    assert len(out["sync_key"]) == 64 and out["school_id"] == "hutjena"
    with pytest.raises(enroll.EnrollError, match="already used"):
        enroll.redeem(str(tmp_path), code, "tegra-ubuntu", MASTER, _issue)


def test_wrong_node_or_expired_code_is_refused_and_spent(tmp_path):
    _registered(tmp_path)
    code = enroll.make_code(str(tmp_path), "hutjena", "tegra-ubuntu")
    with pytest.raises(enroll.EnrollError, match="another node"):
        enroll.redeem(str(tmp_path), code, "intruder", MASTER, _issue)
    with pytest.raises(enroll.EnrollError, match="already used"):          # spent by the failed try
        enroll.redeem(str(tmp_path), code, "tegra-ubuntu", MASTER, _issue)
    old = enroll.make_code(str(tmp_path), "hutjena", "tegra-ubuntu", ttl_s=60)
    with pytest.raises(enroll.EnrollError, match="expired"):
        enroll.redeem(str(tmp_path), old, "tegra-ubuntu", MASTER, _issue, now=time.time() + 120)
    with pytest.raises(ValueError):
        enroll.make_code(str(tmp_path), "hutjena", "x; rm -rf /")
    with pytest.raises(ValueError):
        enroll.make_code(str(tmp_path), "hutjena", "n", ttl_s=48 * 3600)


def test_reenrolment_revokes_the_old_nodes_tokens(tmp_path):
    d = str(tmp_path)
    _registered(d)
    sub = enroll.subject("hutjena", "tegra-ubuntu")
    old_iat = int(time.time()) - 3600
    assert not enroll.token_revoked(d, sub, old_iat)
    enroll.redeem(d, enroll.make_code(d, "hutjena", "tegra-ubuntu"), "tegra-ubuntu", MASTER, _issue)
    assert enroll.token_revoked(d, sub, old_iat)                    # the replaced node's token
    assert not enroll.token_revoked(d, sub, int(time.time()))       # the new token
    enroll.revoke_before(d, sub, time.time() + 1)                   # node-revoke: every token, the new one too
    assert enroll.token_revoked(d, sub, int(time.time()))
    assert not enroll.token_revoked(d, "edge:pomnsoe:x", old_iat)


def test_core_refuses_a_revoked_node_token(tmp_path, monkeypatch):
    import asyncio

    from fastapi import HTTPException

    from v1.identity import config as id_config
    from v1.identity.tokens import issue_token
    from v1.knowledge import auth, config
    monkeypatch.setattr(id_config, "IDENTITY_SECRET", "s" * 32)
    monkeypatch.setattr(config, "EDGE_PACKAGE_DIR", str(tmp_path))
    tok = issue_token("edge:hutjena:tegra-ubuntu", ["edge_node"], "service", 600, {"school_id": "hutjena"})
    p = asyncio.run(auth.require_principal("Bearer " + tok))
    assert p.school_id == "hutjena"
    enroll.revoke_before(str(tmp_path), "edge:hutjena:tegra-ubuntu", time.time() + 1)
    with pytest.raises(HTTPException) as e:
        asyncio.run(auth.require_principal("Bearer " + tok))
    assert e.value.status_code == 401


def test_enrolment_writes_credentials_into_the_env_file_keeping_the_rest(tmp_path):
    env = tmp_path / "edge.env"
    env.write_text("NEXA_EDGE_MODE=true\nNEXA_EDGE_CORE_TOKEN=old\nNEXA_GENERAL_MODEL=nexa-chat-precise\n")
    os.chmod(env, 0o640)
    enroll.update_env(str(env), {"NEXA_EDGE_CORE_TOKEN": "new", "NEXA_EDGE_SYNC_KEY": "k" * 64})
    text = env.read_text()
    assert "NEXA_EDGE_CORE_TOKEN=new" in text and "old" not in text and "NEXA_EDGE_SYNC_KEY=" + "k" * 64 in text
    assert "NEXA_EDGE_MODE=true" in text and "NEXA_GENERAL_MODEL=nexa-chat-precise" in text
    assert oct(env.stat().st_mode & 0o777) == "0o640"


# ---- recovery ------------------------------------------------------------------------------------

def test_check_finds_a_damaged_database(tmp_path):
    good = tmp_path / "registry.db"
    sqlite3.connect(good).execute("CREATE TABLE t (x)").connection.commit()
    (tmp_path / "outbox.sqlite").write_bytes(b"SQLite format 3\x00" + b"\x00" * 50 + b"garbage" * 200)
    rows = {r["item"]: r for r in recover.check(str(tmp_path))}
    assert rows["registry.db"]["ok"] and not rows["outbox.sqlite"]["ok"]
    assert rows["package"]["ok"] is False and rows["package"]["detail"] == "no package installed"


def test_outbox_reset_keeps_unsent_records_under_their_ids(tmp_path):
    ob = Outbox(str(tmp_path / "outbox.sqlite"))
    ids = [ob.enqueue("reports", "report", {"version": n}) for n in range(3)]
    old_epoch = ob.epoch
    r = recover.reset_outbox(str(tmp_path))
    assert r["requeued"] == 3 and r["new_epoch"] != old_epoch and os.path.exists(r["moved_aside"])
    new = Outbox(str(tmp_path / "outbox.sqlite"))
    assert [b["id"] for b in new.due_batch()] == ids
    # Core keeps a record once, even when the same id arrives again under the new epoch.
    ib = Inbox(str(tmp_path / "inbox.sqlite"))
    first = ib.receive("hut", "hutjena", old_epoch, [{"stream": "reports", "seq": 1, "id": ids[0], "kind": "report",
                                                       "payload": {"version": 0}}])
    again = ib.receive("hut", "hutjena", new.epoch, new.due_batch())
    assert first["results"][0]["status"] == "committed"
    assert [x["status"] for x in again["results"]][0] == "duplicate"


def test_outbox_reset_survives_an_unreadable_file(tmp_path):
    (tmp_path / "outbox.sqlite").write_bytes(b"not a database at all" * 100)
    r = recover.reset_outbox(str(tmp_path))
    assert r["requeued"] == 0 and r["moved_aside"] and Outbox(str(tmp_path / "outbox.sqlite")).status()["pending"] == 0


# ---- profile (configuration backup without secrets) ---------------------------------------------

def test_profile_keeps_settings_and_drops_secrets(tmp_path):
    etc = tmp_path / "etc"
    (etc / "nexa-edge").mkdir(parents=True)
    (etc / "nexa-v0").mkdir()
    (etc / "nexa-edge" / "edge.env").write_text(
        "NEXA_EDGE_SCHOOL_ID=hutjena\nNEXA_EDGE_CORE_TOKEN=eyJabc.def.ghi\nNEXA_EDGE_SYNC_KEY=" + "a" * 64 +
        "\nNEXA_IDENTITY_SECRET=x\nNEXA_GENERAL_MODEL=nexa-chat-precise\nNEXA_EDGE_CORE_URL=http://127.0.0.1:18103\n")
    (etc / "nexa-v0" / "v0.env").write_text("NEXA_DB_PASSWORD=hunter2\nNEXA_IMAGES=off\nNEXA_SCHOOL_ID=hutjena\n"
                                            "NEXA_INGEST_TOKEN=abc\nSOMETHING=" + "Zx9" * 20 + "\n")
    (etc / "nexa-edge" / "harden.env").write_text('ADMIN_SOURCES="10.10.50.10"\n')
    (etc / "nexa-edge" / "admin.json").write_text(json.dumps({"windows": ["Sat-Sun 00:00-24:00"]}))
    (etc / "os-release").write_text('PRETTY_NAME="Ubuntu 22.04.5 LTS"\n')
    # Every source the node reads is present, so no field name or value can trip the secret check by accident
    # (Hutjena, 26 Dec: a field named host_key_fingerprints did, and no profile was written).
    (etc / "nexa-edge" / "tunnel").mkdir()
    (etc / "nexa-edge" / "tunnel" / "ssh_config").write_text(
        "Host *\n  IdentityFile /etc/nexa-edge/tunnel/id_tunnel\nHost nexa-jump\n  HostName 203.0.113.5\n  User ubuntu\n"
        "Host nexa-core\n  HostName 100.64.0.9\n  User admin\n")
    (etc / "nexa-edge" / "tunnel" / "known_hosts").write_text("203.0.113.5 ssh-ed25519 AAAA\n")
    (etc / "ssh" / "sshd_config.d").mkdir(parents=True)
    (etc / "ssh" / "sshd_config.d" / "01-nexa-hardening.conf").write_text(
        "PasswordAuthentication yes\nPubkeyAuthentication yes\nPermitRootLogin no\nAllowUsers nvidia\n")

    def run(cmd, **kw):
        out = {"ollama": "NAME ID SIZE MODIFIED\nllama3.1:8b-instruct-q5_K_M 8f3a2b1c4d5e 5.7 GB 2 weeks ago\n"}.get(cmd[0], "")
        if cmd[:2] == ["ollama", "--version"]:
            out = "ollama version is 0.5.7\n"
        if cmd[0] == "ssh-keygen":
            out = "256 SHA256:pVRp0fVg2aoEV23DCb6rqiezpUtz8UQSBNdItQwMEIs 203.0.113.5 (ED25519)\n"
        return types.SimpleNamespace(returncode=0, stdout=out, stderr="")
    p = profile.collect(str(tmp_path / "home"), "hutjena", run=run, etc=str(etc), api=None)
    blob = json.dumps(p)
    for secret in ("eyJabc", "a" * 64, "hunter2", "NEXA_IDENTITY_SECRET", "NEXA_INGEST_TOKEN", "Zx9Zx9"):
        assert secret not in blob, secret
    assert p["edge_env"]["NEXA_EDGE_SCHOOL_ID"] == "hutjena" and p["v0_env"]["NEXA_IMAGES"] == "off"
    assert p["firewall"]["settings"] == {"ADMIN_SOURCES": "10.10.50.10"}
    assert p["ollama"]["version"] == "0.5.7"
    assert p["models"] == [{"name": "llama3.1:8b-instruct-q5_K_M", "digest": "8f3a2b1c4d5e"}]
    assert p["admin"]["windows"] == ["Sat-Sun 00:00-24:00"]
    assert p["tunnel"]["nexa-core"] == {"hostname": "100.64.0.9", "user": "admin"}
    assert p["tunnel"]["trusted_hosts"] == ["SHA256:pVRp0fVg2aoEV23DCb6rqiezpUtz8UQSBNdItQwMEIs"]
    assert "PasswordAuthentication yes" in p["ssh"]["hardening"]
    assert not profile.contains_secret(p)
    # core keeps it, and refuses one that carries a secret
    stored = validate("node_profile", p)
    assert stored["edge_env"]["NEXA_EDGE_SCHOOL_ID"] == "hutjena"
    with pytest.raises(Rejected):
        validate("node_profile", {**p, "edge_env": {"NEXA_EDGE_CORE_TOKEN": "eyJa.b.c"}})


def test_core_returns_the_latest_profile_of_a_node(tmp_path):
    ib = Inbox(str(tmp_path / "inbox.sqlite"))
    base = {"schema": profile.SCHEMA, "school": "hutjena", "node": "tegra-ubuntu"}
    for n in (1, 2):
        ib.receive("hut", "hutjena", "e1", [{"stream": "profile", "seq": n, "id": f"p{n}", "kind": "node_profile",
                                              "payload": {**base, "versions": {"package": n}}}])
    assert ib.profile("hutjena")["versions"]["package"] == 2
    assert ib.profile("hutjena", "tegra-ubuntu")["versions"]["package"] == 2
    assert ib.profile("pomnsoe") is None


# ---- scripts --------------------------------------------------------------------------------------

DEPLOY = Path(__file__).resolve().parents[1] / "edge" / "deploy"


def test_validate_restore_is_valid_and_read_only():
    src = (DEPLOY / "validate_restore.sh").read_text()
    subprocess.run(["bash", "-n", str(DEPLOY / "validate_restore.sh")], check=True)
    for bad in ("rm -rf", "systemctl restart", "systemctl stop", "ufw allow", "ufw --force", "apt-get", "chmod", "> /etc"):
        assert bad not in src, bad
    assert "recover check" in src and "security_audit.sh" in src and "data_boundary_check.sh" in src
    assert 'RESULT known-good' in src


def test_rebuild_script_never_shows_or_copies_a_secret():
    src = (DEPLOY / "rebuild.sh").read_text()
    subprocess.run(["bash", "-n", str(DEPLOY / "rebuild.sh")], check=True)
    steps = "preflight packages ollama edge enrol tunnel package v0 key lessons harden validate".split()
    for s in steps:
        assert f"\n{s})" in src, s
    # secrets are read without echo and never printed
    assert 'read -rsp "enrolment code: " CODE' in src and "read -rsp" in src.split("key)")[1]
    for leak in ('echo "$CODE', 'echo "$K', 'echo "$PW', "echo $K", "cat \"$TUN/id_tunnel\"", "scp ", "rsync "):
        assert leak not in src, leak
    assert 'cat "$TUN/id_tunnel.pub"' in src                       # only the public key is shown
    assert "permitopen=" in src and "restrict," in src               # and its use is limited at the far end
    # the chat's own secrets are made on the node
    assert "NEXA_DB_PASSWORD \"$(rand_hex" in src and "NEXA_INGEST_TOKEN \"$(rand_hex" in src


def test_pinned_models_and_settings_are_in_the_repo():
    m = json.loads((DEPLOY / "models.json").read_text())
    assert m["ollama_version"] and all(len(x["digest"]) == 12 for x in m["models"])
    assert {x["name"] for x in m["models"]} >= {"llama3.1:8b-instruct-q5_K_M", "nomic-embed-text:latest"}
    conf = (DEPLOY / "ollama-nexa-edge.conf").read_text()
    assert "OLLAMA_NUM_PARALLEL=2" in conf and "PATH=" not in conf
    unit = (DEPLOY / "nexa-v0.service").read_text()
    assert "User=nexa" in unit and "EnvironmentFile=/etc/nexa-v0/v0.env" in unit


def test_profile_reads_models_from_ollamas_api_and_firewall_from_ufw(tmp_path):
    """Hutjena, 27 Dec: as a root service the Ollama CLI has no $HOME and printed nothing, and the node had
    been hardened before harden.env existed."""
    etc = tmp_path / "etc"
    (etc / "nexa-edge").mkdir(parents=True)
    ufw = ("Status: active\n\nTo Action From\n-- ------ ----\n"
           "22/tcp                     ALLOW       10.10.50.10                # NEXA admin SSH\n"
           "22/tcp on tailscale0       ALLOW       Anywhere                   # NEXA admin SSH (tailnet)\n"
           "8000/tcp                   ALLOW       10.10.50.0/24              # NEXA chat\n"
           "8103/tcp                   ALLOW       10.10.50.10                # NEXA knowledge (LMS)\n")

    def run(cmd, **kw):
        return types.SimpleNamespace(returncode=0 if cmd[0] == "ufw" else 1, stdout=ufw if cmd[0] == "ufw" else "", stderr="")

    def api(path):
        return {"/api/tags": {"models": [{"name": "nomic-embed-text:latest", "digest": "0a109f422b47" + "0" * 52},
                                         {"name": "llama3.1:8b-instruct-q5_K_M", "digest": "27fe1b0ab52c" + "1" * 52}]},
                "/api/version": {"version": "0.32.0"}}[path]
    p = profile.collect(str(tmp_path / "home"), "hutjena", run=run, etc=str(etc), api=api)
    assert p["models"] == [{"name": "llama3.1:8b-instruct-q5_K_M", "digest": "27fe1b0ab52c"},
                           {"name": "nomic-embed-text:latest", "digest": "0a109f422b47"}]
    assert p["ollama"]["version"] == "0.32.0"
    assert p["firewall"]["settings"] == {"ADMIN_SOURCES": "10.10.50.10", "CHAT_SOURCES": "10.10.50.0/24",
                                         "LMS_SOURCES": "10.10.50.10"}
    assert p["firewall"]["settings_from"] == "ufw rules" and not profile.contains_secret(p)
    m = json.loads((DEPLOY / "models.json").read_text())        # the digests match the approved list's form
    assert {x["digest"] for x in m["models"]} >= {x["digest"] for x in p["models"]}


def test_chat_packages_are_locked():
    lock = [ln for ln in (DEPLOY / "v0-requirements.lock").read_text().splitlines() if ln and not ln.startswith("#")]
    assert len(lock) > 100 and all("==" in ln for ln in lock)
    names = {ln.split("==")[0].lower() for ln in lock}
    assert {"fastapi", "uvicorn", "chromadb", "langchain-ollama", "mysql-connector-python"} <= names
