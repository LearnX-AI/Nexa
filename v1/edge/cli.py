"""NEXA-M2-009 school edge tool.

Core NEXA (DGX), with the knowledge service environment loaded:

    python -m v1.edge.cli build --school pomnsoe [--no-teacher-only] [--subjects Biology,Physics] [--grades 11,12]
    python -m v1.edge.cli school-key --school pomnsoe --out ~/pomnsoe.key     # provision a school server

School server:

    python -m v1.edge.cli install nexa-edge-pomnsoe-v3-full.tar.gz   # from a file (scp, USB)
    python -m v1.edge.cli pull                                    # from core NEXA
    python -m v1.edge.cli rollback
    python -m v1.edge.cli status

Environment: NEXA_EDGE_MASTER_KEY (core, 64 hex), NEXA_EDGE_PACKAGE_DIR (core);
NEXA_EDGE_HOME, NEXA_EDGE_SCHOOL_ID, NEXA_EDGE_SYNC_KEY, NEXA_EDGE_CORE_URL,
NEXA_EDGE_CORE_TOKEN (school server).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time
import os
import sys


def _master() -> bytes:
    k = os.environ.get("NEXA_EDGE_MASTER_KEY", "")
    if len(k) != 64:
        sys.exit("NEXA_EDGE_MASTER_KEY must be 64 hex characters (python3 -c 'import secrets;print(secrets.token_hex(32))')")
    return bytes.fromhex(k)


async def _build(a) -> int:
    from ..knowledge import config, embeddings
    from ..knowledge.store import get_store
    from .package import PROBE_TEXTS, Policy, build, collect, school_key
    out = a.out or config.EDGE_PACKAGE_DIR
    if not out:
        sys.exit("set NEXA_EDGE_PACKAGE_DIR or --out")
    store = get_store()
    await store.open()
    try:
        iid = await store.active_index_id()
        rec = await store.get_index(iid) if iid else None
        if rec is None:
            sys.exit("no active index on core NEXA")
        pol = Policy(school_id=a.school, province=a.province, include_teacher_only=not a.no_teacher_only,
                     subjects=[x for x in (a.subjects or "").split(",") if x],
                     grades=[int(x) for x in (a.grades or "").split(",") if x],
                     languages=[x for x in (a.languages or "").split(",") if x])
        reg = None
        if config.REGISTRY_URL and config.REGISTRY_URL != "memory":
            from ..knowledge.ingestion.registry import Registry
            reg = Registry(config.REGISTRY_URL)

        def embedding_text_of(cid: str):
            c = reg.get_chunk(cid) if reg else None
            return (c or {}).get("embedding_text")
        items, skipped = await collect(store, iid, pol, embedding_text_of)
    finally:
        await store.close()
    probes, _ = await embeddings._gateway(list(PROBE_TEXTS), rec.logical, None)
    root = os.path.join(out, a.school)
    prev = None
    versions = sorted(int(n[1:]) for n in os.listdir(root) if n.startswith("v") and n[1:].isdigit()) \
        if os.path.isdir(root) else []
    if versions:
        with open(os.path.join(root, f"v{versions[-1]}", "full", "manifest.json")) as fh:
            prev = json.load(fh)
    version = (versions[-1] + 1) if versions else 1
    index = {"index_id": rec.index_id, "fingerprint": rec.fingerprint, "logical": rec.logical,
             "version": rec.version, "runtime": rec.runtime, "dim": rec.dim, "prefix_scheme": rec.prefix_scheme}
    res = build(items, policy=pol, index=index, version=version, out_root=out, key=school_key(_master(), a.school),
                probes=probes, skipped=skipped, previous=prev)
    for r in res:
        m = r.manifest
        size = sum(f["bytes"] for f in m["files"].values())
        extra = ""
        if r.kind == "delta":
            extra = f", {len(m['delta']['changed'])} changed/new sources, {len(m['delta']['removed'])} withdrawn"
        print(f"{r.kind:5} v{m['version']}: {m['stats']['sources']} sources, {m['stats']['chunks']} chunks, "
              f"{size / 1e6:.1f} MB{extra}\n      {r.bundle}")
    print("excluded:", json.dumps(skipped))
    return 0


def _school_key(a) -> int:
    from .package import school_key
    k = school_key(_master(), a.school).hex()
    fd = os.open(a.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(f"NEXA_EDGE_SYNC_KEY={k}\n")
    print(f"wrote the sync key for {a.school} to {a.out} (mode 600); copy it to the school server's env file")
    return 0


async def _edge(a) -> int:
    from ..knowledge import config
    from . import sync
    from .web import embed_probe, reembed_fn, sync_key
    home, school = config.EDGE_HOME, config.EDGE_SCHOOL_ID
    if not school:
        sys.exit("NEXA_EDGE_SCHOOL_ID is not set")
    probe = None if a.no_probe else embed_probe
    try:
        if a.cmd == "install":
            r = await sync.install_bundle(home, a.bundle, sync_key(), school, probe, reembed=reembed_fn())
            print(f"installed v{r.version} ({r.kind}{f' from v{r.from_version}' if r.from_version else ''}): "
                  f"{r.sources} sources, {r.chunks} chunks")
            last = (sync.history(home, 1) or [{}])[-1]
            if last.get("vectors") == "local":
                print(f"  re-embedded {last.get('reembedded')} chunks with this server's model "
                      f"(its vectors differ from core's: probe cosine {last.get('probe_cosine')})")
        elif a.cmd == "pull":
            r = await sync.pull(home, config.EDGE_CORE_URL, config.EDGE_CORE_TOKEN, sync_key(), school, probe,
                                reembed=reembed_fn())
            print("up to date" if r is None else f"installed v{r.version} ({r.kind}): {r.sources} sources")
        elif a.cmd == "rollback":
            print(f"now serving v{sync.rollback(home)}")
    except sync.SyncError as exc:
        print(f"not installed: {exc}", file=sys.stderr)
        return 1
    return 0


def _status(a) -> int:
    from ..knowledge import config
    from .edgestore import current_version, package_dir
    from .sync import history
    v = current_version(config.EDGE_HOME)
    print(f"school {config.EDGE_SCHOOL_ID or '?'}: serving v{v}" if v else "no package installed")
    if v:
        with open(os.path.join(package_dir(config.EDGE_HOME, v), "manifest.json")) as fh:
            m = json.load(fh)
        print(f"  built {m['created_at']}, {m['stats']['sources']} sources, {m['stats']['chunks']} chunks, "
              f"model {m['index']['fingerprint']}")
    for h in history(config.EDGE_HOME, 8):
        print("  ", json.dumps(h))
    return 0


def _admin(a) -> int:
    """On core NEXA: issue, list and follow signed operator commands (NEXA-M5-008)."""
    from ..knowledge import config
    from . import web
    from .admin import ACTIONS, make_command, sign_command
    base = os.path.join(config.EDGE_PACKAGE_DIR, "admin")
    if a.action == "actions":
        for n, (disruptive, args) in ACTIONS.items():
            print(f"  {n:20} {'disruptive (maintenance window)' if disruptive else 'safe':34} args: {', '.join(sorted(args)) or '-'}")
        return 0
    if a.action == "issue":
        if not (a.school and a.do and a.key):
            print("issue needs --school, --do and --key (the operator's SSH private key)")
            return 2
        args = dict(kv.split("=", 1) for kv in (a.arg or []))
        cmd = make_command(a.school, a.do, args, node=a.node or "*", ttl_s=int(a.ttl_hours * 3600),
                           issued_by=a.by or os.environ.get("USER", ""), emergency=a.emergency)
        env = sign_command(cmd, os.path.expanduser(a.key))
        d = os.path.join(base, a.school)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, f"{cmd['id']}.json"), "w") as fh:
            json.dump(env, fh, indent=1)
        print(f"issued {cmd['action']} {json.dumps(cmd['args'])} for {a.school}/{cmd['node']}: id {cmd['id']}, "
              f"valid until {cmd['expires_at']}{' (EMERGENCY: ignores the maintenance window)' if cmd['emergency'] else ''}")
        return 0
    if a.action == "list":
        for school in sorted(os.listdir(base)) if os.path.isdir(base) else []:
            if a.school and school != a.school:
                continue
            for env in web.core_admin_commands(school):
                c = env["command"]
                print(f"  {school:10} {c['id'][:12]} {c['action']:18} {json.dumps(c['args']):30} until {c['expires_at']} by {c['issued_by']}")
        return 0
    rows = web.core_inbox().admin_results(a.school or None, limit=a.limit)
    for r in rows:
        print(f"  {r.get('at')} {str(r.get('school')):10} {str(r.get('node')):14} {str(r.get('id'))[:12]} "
              f"{str(r.get('action')):18} {str(r.get('status')):8} {str(r.get('detail') or '').splitlines()[0][:70] if r.get('detail') else ''}")
    if not rows:
        print("no results yet")
    return 0


def _release(a) -> int:
    """On core NEXA: build and sign a code release for school nodes (NEXA-M5-008)."""
    from ..knowledge import config
    from .admin import build_release
    m = build_release(a.repo, a.commit, os.path.join(config.EDGE_PACKAGE_DIR, "releases"), os.path.expanduser(a.key))
    print(f"release {m['release']} ({m['commit']}): {m['size'] // 1024} KB, sha256 {m['sha256'][:16]}..., signed")
    print(f"install on a node with: edge.cli admin issue --school <school> --do update_code --arg release={m['release']} --key {a.key}")
    return 0


def _enroll_code(a) -> int:
    """On core NEXA: a one-time code for (re)enrolling a school node (NEXA-M5-009)."""
    from ..knowledge import config
    from .enroll import make_code
    try:
        code = make_code(config.EDGE_PACKAGE_DIR, a.school, a.node, int(a.ttl_min * 60), _actor())
    except ValueError as exc:
        print(f"refused: {exc}")
        return 1
    print(f"enrolment code for {a.school}/{a.node}, valid {a.ttl_min:g} minutes, once:\n\n    {code}\n")
    print("On the node, as root:  edge.cli enroll --code <code>   (read it out or type it; do not email or paste it)")
    return 0


def _node_revoke(a) -> int:
    """On core NEXA: stop every token of a school node, e.g. when it is lost or replaced (NEXA-M5-009)."""
    from ..knowledge import config
    from .enroll import revoke_before, subject
    from .registry import Registry
    sub = subject(a.school, a.node)
    now = time.time() + 1
    revoke_before(config.EDGE_PACKAGE_DIR, sub, now)
    Registry.at(config.EDGE_PACKAGE_DIR).on_revoked(a.school, a.node, actor=_actor(), at=now)
    print(f"revoked every token of {sub}; enrol a node again with a new code to give it a new token")
    return 0


def _actor() -> str:
    """Who ran the command, for the registry's audit log (the login behind sudo, if any)."""
    return os.environ.get("SUDO_USER") or os.environ.get("USER") or "unknown"


def _registry(a) -> int:
    """On core NEXA: the national register of school nodes and their lifecycle (NEXA-M6-001)."""
    from ..knowledge import config
    from . import registry as R
    from .enroll import revoke_before, revocations
    if not config.EDGE_PACKAGE_DIR:
        print("NEXA_EDGE_PACKAGE_DIR is not set: run this on core NEXA")
        return 2
    reg, actor = R.Registry.at(config.EDGE_PACKAGE_DIR), _actor()
    try:
        if a.action == "add":
            n = reg.register(a.school, a.node, actor=actor, role=a.role, hardware=a.hardware, cohort=a.cohort,
                             capabilities=a.capabilities.split(",") if a.capabilities else None,
                             school_name=a.school_name, region=a.region, notes=a.notes)
            print(f"registered {n['node_id']}  {n['school_id']}/{n['hostname']}  {n['role']} {n['hardware']} "
                  f"cohort={n['cohort']}  state={n['state']}\nNext: edge.cli enroll-code --school {a.school} --node {a.node}")
        elif a.action == "adopt":
            n = reg.adopt(a.school, a.node, actor=actor, role=a.role, hardware=a.hardware, cohort=a.cohort,
                          school_name=a.school_name, region=a.region, notes=a.notes,
                          enrolled_at=_enrolled_at(config.EDGE_PACKAGE_DIR, a.school, a.node))
            print(f"adopted {n['node_id']}  {n['school_id']}/{n['hostname']} as active (trust: {R.Registry.trust(n)})")
        elif a.action == "set":
            n = reg.update(reg.find(a.ref)["node_id"], actor=actor, cohort=a.cohort, hardware=a.hardware,
                           capabilities=a.capabilities.split(",") if a.capabilities is not None else None,
                           school_name=a.school_name, region=a.region, notes=a.notes, reason=a.reason or "")
            print(json.dumps({k: n[k] for k in ("node_id", "cohort", "hardware", "capabilities")}))
        elif a.action in ("suspend", "decommission"):
            if not a.reason:
                print("--reason is required (it goes in the audit log)")
                return 2
            n = reg.find(a.ref)
            revoke_before(config.EDGE_PACKAGE_DIR, n["subject"], time.time() + 1)     # its tokens stop now
            n = getattr(reg, a.action)(n["node_id"], actor=actor, reason=a.reason)
            print(f"{n['node_id']} {n['state']}; every token of {n['subject']} is refused from now on")
        elif a.action == "reactivate":
            n = reg.reactivate(reg.find(a.ref)["node_id"], actor=actor, reason=a.reason or "")
            print(f"{n['node_id']} is planned again; give it a new enrolment code")
        elif a.action == "target":
            reg.set_cohort_target(a.cohort_name, a.release or None, actor=actor)
            print(f"cohort {a.cohort_name} target release: {a.release or '(none)'}")
        elif a.action == "events":
            ev = reg.events(node_id=reg.find(a.ref)["node_id"] if a.ref else None, school_id=a.school or None,
                            limit=a.limit)
            for e in reversed(ev):
                print(f"{time.strftime('%Y-%m-%d %H:%M', time.gmtime(e['at']))}  {e['event']:18} "
                      f"{e['node_id'] or '-':16} {e['school_id'] or '-':10} {e['actor']:10} {json.dumps(e['detail'])[:110]}")
        elif a.action == "verify":
            v = reg.verify()
            print(("OK   " if v["ok"] else "BAD  ") + json.dumps(v))
            return 0 if v["ok"] else 1
        else:                                   # list / status
            from . import web
            try:
                health = web.core_inbox().fleet(a.school or None)
            except Exception:
                health = []
            rows = reg.status(health, a.school or None, revocations=revocations(config.EDGE_PACKAGE_DIR))
            if a.json:
                print(json.dumps({"summary": R.summary(rows), "nodes": rows}, indent=1))
                return 0
            s = R.summary(rows)
            print(f"{s['nodes']} nodes, {s['schools']} schools; needs attention: {s['needs_attention']}; "
                  f"status {s['by_status']}; trust {s['by_trust']}")
            print(f"{'STATUS':13} {'NODE ID':16} {'SCHOOL':10} {'HOST':14} {'HARDWARE':20} {'COHORT':7} {'TRUST':9} "
                  f"{'LAST':6} {'CODE':10} FLAGS")
            for r in rows:
                age = r["age_s"]
                last = "-" if age is None else f"{age // 60}m" if age < 3600 else f"{age // 3600}h" if age < 172800 \
                    else f"{age // 86400}d"
                print(f"{r['status']:13} {r['node_id'] or '-':16} {r['school_id'] or '?':10} {(r['hostname'] or '?')[:14]:14} "
                      f"{(r['hardware'] or '-')[:20]:20} {r['cohort'] or '-':7} {r['trust']:9} {last:6} "
                      f"{str(r['code'] or '-')[:10]:10} {','.join(r['flags'])}")
    except R.RegistryError as exc:
        print(f"refused: {exc}")
        return 1
    return 0


def _enrolled_at(package_dir: str, school: str, node: str):
    """When a node was last enrolled, from the enrolment log (NEXA-M5-009), for adopting it."""
    p = os.path.join(package_dir, "enroll", "enroll-log.jsonl")
    at = None
    try:
        for ln in open(p):
            e = json.loads(ln)
            if e.get("school") == school and e.get("node") == node and e.get("event") == "enrolled":
                at = e["at"]
    except OSError:
        pass
    return at


def _enroll(a) -> int:
    """On a (re)built school node, as root: fetch this node's credentials from core with a one-time code."""
    import socket

    import httpx

    from ..knowledge import config
    from .enroll import update_env
    node = a.node or socket.gethostname()
    url = config.EDGE_CORE_URL.rstrip("/") + "/v1/edge/enroll"
    r = httpx.post(url, json={"code": a.code, "node": node}, timeout=30)
    if r.status_code != 200:
        print(f"refused by core: {r.status_code} {r.json().get('detail') if r.headers.get('content-type', '').startswith('application/json') else r.text[:200]}")
        return 1
    b = r.json()
    update_env(a.env, {"NEXA_EDGE_CORE_TOKEN": b["core_token"], "NEXA_EDGE_SYNC_KEY": b["sync_key"],
                       "NEXA_EDGE_SCHOOL_ID": b["school_id"]})
    print(f"enrolled as {b['subject']}; token valid until "
          f"{time.strftime('%Y-%m-%d', time.gmtime(b['expires_at']))}; credentials written to {a.env} "
          "(not shown). Restart: systemctl restart nexa-edge-gateway nexa-edge-knowledge")
    return 0


async def _recover(a) -> int:
    """On a school node: find and repair damaged local state (NEXA-M5-009)."""
    from ..knowledge import config
    from . import recover, web
    key = web.sync_key()
    if a.action == "check":
        rows = recover.check(config.EDGE_HOME, key)
        for r in rows:
            print(f"{'OK  ' if r['ok'] else 'BAD '} {r['item']:28} {r['detail']}")
        bad = [r for r in rows if not r["ok"]]
        print("RESULT " + ("all sound" if not bad else f"{len(bad)} damaged: " + ", ".join(r["item"] for r in bad)))
        return 1 if bad else 0
    if a.action == "outbox":
        print(json.dumps(recover.reset_outbox(config.EDGE_HOME)))
        return 0
    r = await recover.refetch_package(config.EDGE_HOME, config.EDGE_CORE_URL, config.EDGE_CORE_TOKEN, key,
                                      config.EDGE_SCHOOL_ID, probe=web.embed_probe, reembed=web.reembed_fn())
    print(json.dumps(r))
    return 0


def _profile(a) -> int:
    """On core NEXA: a school node's latest configuration profile, without secrets (NEXA-M5-009)."""
    from . import web
    p = web.core_inbox().profile(a.school, a.node or None)
    if not p:
        print(f"no profile from {a.school} yet")
        return 1
    print(json.dumps(p, indent=1))
    return 0


def _health(a) -> int:
    """On a school node: the health record it sends to core (NEXA-M5-008)."""
    from . import web
    h = web.node_health()
    if a.send:
        web.edge_outbox_store().enqueue("health", "node_health", h)
        print("queued for core (stream 'health')")
    print(json.dumps(h, indent=1))
    return 0


def _fleet(a) -> int:
    """On core NEXA: every school node's latest health and versions (NEXA-M5-008)."""
    from . import web
    rows = web.core_inbox().fleet(a.school or None)
    if a.json:
        print(json.dumps(rows if a.details else [{k: v for k, v in r.items() if k != "health"} for r in rows], indent=1))
        return 0
    if not rows:
        print("no health reports yet")
        return 0

    def age(s):
        return f"{s // 60}m" if s < 3600 else f"{s // 3600}h" if s < 172800 else f"{s // 86400}d"
    print(f"{'STATE':9} {'SCHOOL':10} {'NODE':14} {'LAST':5} {'CODE':10} {'CHAT':12} {'PKG':4} {'DISK':6} {'BACKLOG':7} PROBLEMS")
    for r in rows:
        print(f"{r['state']:9} {str(r['school'] or '?'):10} {str(r['node'] or '?')[:14]:14} {age(r['age_s']):5} "
              f"{str(r['code'] or '?')[:10]:10} {str(r['chat'] or '?'):12} {('v' + str(r['package'])) if r['package'] else '-':4} "
              f"{(str(r['disk_free_gb']) + 'G') if r['disk_free_gb'] is not None else '?':6} {str(r['outbox_pending'] or 0):7} "
              f"{'; '.join(r['problems']) or '-'}")
    return 0


async def _outbox(a) -> int:
    from . import web
    if a.action == "inbox":                       # on core NEXA: what each school has delivered
        st = web.core_inbox().verify(a.epoch) if a.epoch else web.core_inbox().status()
        print(json.dumps(st, indent=1))
        return 0
    ob = web.edge_outbox_store()
    if a.action == "enqueue-probe":
        for n in range(a.count):
            ob.enqueue("probe", "probe", {"n": n, "run": a.run, "at": int(time.time())})
        print(f"enqueued {a.count} probe record(s) on stream 'probe'")
    elif a.action == "send":
        web.Link.up = None                        # probe the link first, like the service does
        r = await web.outbox_cycle()
        print(json.dumps(r))
    elif a.action == "requeue":
        new = ob.requeue_dead(a.ids.split(",") if a.ids else None)
        print(f"requeued {len(new)} rejected record(s)")
    st = ob.status()
    if a.json:
        print(json.dumps(st, indent=1))
        return 0
    print(f"outbox (epoch {st['epoch'][:8]}): pending {st['pending']}, retrying {st['retrying']}, "
          f"rejected {st['dead']}, oldest pending {st['oldest_pending_age_s']}s, next attempt {st['next_attempt']}, "
          f"last acknowledged {st['last_acknowledged']}")
    for s_, c in sorted(st["streams"].items()):
        print(f"  {s_:10} " + ", ".join(f"{k} {v}" for k, v in c.items() if v))
    for f in st["retrying_records"]:
        print(f"  retrying {f['stream']}#{f['seq']} ({f['kind']}): attempts {f['attempts']}, next {f['next_attempt']}, "
              f"last error: {f['last_error']}")
    for d in st["dead_records"]:
        print(f"  REJECTED {d['stream']}#{d['seq']} ({d['kind']}) {d['id']}: {d['reason']}")
    return 0


async def _identity(a) -> int:
    """Node command line: the break-glass path for privileged identity work while offline,
    run as the node's service user and recorded in the identity audit (NEXA-M5-005)."""
    from ..knowledge import config
    from . import web
    if a.action == "core-revoke":                 # on core NEXA
        if not (a.school and (a.subject or a.email) and a.reason):
            sys.exit("--school, --subject or --email, and --reason are required")
        d = os.path.join(config.EDGE_PACKAGE_DIR, "identity")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, f"{a.school}-revocations.json")
        data = json.load(open(p)) if os.path.exists(p) else {"revocations": []}
        now = time.time()
        data["revocations"].append({"subject": a.subject, "email": a.email.lower(), "not_before": now,
                                    "until": now + a.hours * 3600 if a.hours else None, "reason": a.reason})
        with open(p + ".tmp", "w") as fh:
            json.dump(data, fh, indent=1)
        os.replace(p + ".tmp", p)
        print(f"core revocation recorded for {a.school}; its nodes apply it on their next reconnection")
        return 0
    st = web.identity_state()
    if a.action == "revoke":
        if not (a.subject or a.email) or not a.reason:
            sys.exit("--subject or --email, and --reason, are required")
        rec = st.revoke(subject=a.subject, email=a.email, reason=a.reason,
                        until=time.time() + a.hours * 3600 if a.hours else None)
        print(f"revoked: {json.dumps(rec)} (sessions issued before now are refused; sent to core when online)")
    elif a.action == "reconcile":
        print(json.dumps(st.reconcile(await web.fetch_core_revocations())))
    print(json.dumps(st.status(), indent=1, default=str))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--school", required=True)
    b.add_argument("--province")
    b.add_argument("--no-teacher-only", action="store_true")
    b.add_argument("--subjects")
    b.add_argument("--grades")
    b.add_argument("--languages")
    b.add_argument("--out")
    k = sub.add_parser("school-key")
    k.add_argument("--school", required=True)
    k.add_argument("--out", required=True)
    i = sub.add_parser("install")
    i.add_argument("bundle")
    for name in ("install", "pull"):
        (i if name == "install" else sub.add_parser("pull")).add_argument("--no-probe", action="store_true",
                                                                         help="skip the embedding model check")
    sub.add_parser("rollback").set_defaults(no_probe=True)
    sub.add_parser("status")
    idp = sub.add_parser("identity", help="offline identity state and revocations (NEXA-M5-005)")
    idp.add_argument("action", choices=["status", "revoke", "core-revoke", "reconcile"])
    idp.add_argument("--subject", default="")
    idp.add_argument("--email", default="")
    idp.add_argument("--reason", default="")
    idp.add_argument("--hours", type=float, default=0, help="revoke: also refuse new sign-ins for this many hours")
    idp.add_argument("--school", default="", help="core-revoke (on core): the school")
    o = sub.add_parser("outbox", help="store-and-forward queue to core NEXA (NEXA-M5-004)")
    o.add_argument("action", choices=["status", "send", "requeue", "enqueue-probe", "inbox"])
    o.add_argument("--ids", help="requeue: comma-separated record ids (default: all rejected)")
    o.add_argument("--count", type=int, default=1, help="enqueue-probe: how many probe records")
    o.add_argument("--run", default="", help="enqueue-probe: run label")
    o.add_argument("--json", action="store_true")
    o.add_argument("--epoch", help="inbox (on core): check one school server's epoch, stream by stream")
    ad = sub.add_parser("admin", help="on core: signed operator commands for school nodes (NEXA-M5-008)")
    ad.add_argument("action", choices=["actions", "issue", "list", "results"])
    ad.add_argument("--school", default="")
    ad.add_argument("--node", default="*", help="issue: one node's host name (default: every node of the school)")
    ad.add_argument("--do", default="", help="issue: the action (see 'admin actions')")
    ad.add_argument("--arg", action="append", help="issue: an action argument, name=value")
    ad.add_argument("--key", default="", help="issue: the operator's SSH private key")
    ad.add_argument("--by", default="", help="issue: who is issuing it (default: $USER)")
    ad.add_argument("--ttl-hours", type=float, default=24.0)
    ad.add_argument("--emergency", action="store_true", help="issue: run outside the maintenance window")
    ad.add_argument("--limit", type=int, default=30)
    rl = sub.add_parser("release", help="on core: build and sign a code release (NEXA-M5-008)")
    rl.add_argument("action", nargs="?", choices=["build"], default="build", help="build (the default)")
    rl.add_argument("--commit", required=True, help="git commit or ref, e.g. origin/main")
    rl.add_argument("--repo", default=".")
    rl.add_argument("--key", required=True, help="the operator's SSH private key")
    ec = sub.add_parser("enroll-code", help="on core: one-time code to (re)enrol a school node (NEXA-M5-009)")
    ec.add_argument("--school", required=True)
    ec.add_argument("--node", required=True, help="the node's host name")
    ec.add_argument("--ttl-min", type=float, default=60)
    nr = sub.add_parser("node-revoke", help="on core: stop every token of a school node (NEXA-M5-009)")
    nr.add_argument("--school", required=True)
    nr.add_argument("--node", required=True)
    rc = sub.add_parser("recover", help="on a school node: check and repair damaged local state (NEXA-M5-009)")
    rc.add_argument("action", choices=["check", "outbox", "package"])
    pf = sub.add_parser("profile", help="on core: a school node's configuration, without secrets (NEXA-M5-009)")
    pf.add_argument("--school", required=True)
    pf.add_argument("--node", default="")
    en = sub.add_parser("enroll", help="on a school node, as root: fetch credentials with a one-time code")
    en.add_argument("--code", required=True)
    en.add_argument("--node", default="", help="host name to enrol as (default: this host)")
    en.add_argument("--env", default="/etc/nexa-edge/edge.env")
    rg = sub.add_parser("registry", help="on core: the national register of school nodes (NEXA-M6-001)")
    rg.add_argument("action", nargs="?", default="list",
                    choices=["list", "add", "adopt", "set", "suspend", "reactivate", "decommission", "target",
                             "events", "verify"])
    rg.add_argument("ref", nargs="?", default="", help="node id, or school/hostname")
    rg.add_argument("release", nargs="?", default="", help="with 'target': the release the cohort should run")
    rg.add_argument("--school", default="")
    rg.add_argument("--node", default="", help="the node's host name")
    rg.add_argument("--role", default="mini", choices=["mini", "core"])
    rg.add_argument("--hardware", default=None)
    rg.add_argument("--cohort", default=None)
    rg.add_argument("--capabilities", default=None, help="comma-separated, replaces the approved set")
    rg.add_argument("--school-name", default=None)
    rg.add_argument("--region", default=None)
    rg.add_argument("--notes", default=None)
    rg.add_argument("--reason", default=None)
    rg.add_argument("--limit", type=int, default=100)
    rg.add_argument("--json", action="store_true")
    hp = sub.add_parser("health", help="this node's health record, as sent to core (NEXA-M5-008)")
    hp.add_argument("--send", action="store_true", help="also queue it for core now")
    fp = sub.add_parser("fleet", help="on core: every school node's health and versions (NEXA-M5-008)")
    fp.add_argument("--school", default="")
    fp.add_argument("--json", action="store_true")
    fp.add_argument("--details", action="store_true", help="with --json: include the full health records")
    a = ap.parse_args()
    if a.cmd == "health":
        return _health(a)
    if a.cmd == "enroll-code":
        return _enroll_code(a)
    if a.cmd == "registry":
        if a.action in ("add", "adopt"):
            a.hardware = a.hardware or ("dgx-spark" if a.role == "core" else "jetson-orin-nx-16gb")
            a.cohort = a.cohort or "pilot"
            if not (a.school and a.node):
                print("--school and --node are required")
                return 2
        if a.action == "target":
            a.cohort_name, a.release = a.ref, a.release
        return _registry(a)
    if a.cmd == "node-revoke":
        return _node_revoke(a)
    if a.cmd == "enroll":
        return _enroll(a)
    if a.cmd == "profile":
        return _profile(a)
    if a.cmd == "recover":
        return asyncio.run(_recover(a))
    if a.cmd == "admin":
        return _admin(a)
    if a.cmd == "release":
        return _release(a)
    if a.cmd == "fleet":
        return _fleet(a)
    if a.cmd == "outbox":
        return asyncio.run(_outbox(a))
    if a.cmd == "identity":
        return asyncio.run(_identity(a))
    if a.cmd == "build":
        return asyncio.run(_build(a))
    if a.cmd == "school-key":
        return _school_key(a)
    if a.cmd == "status":
        return _status(a)
    return asyncio.run(_edge(a))


if __name__ == "__main__":
    raise SystemExit(main())
