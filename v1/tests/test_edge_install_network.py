"""NEXA-M5-001 section 7: the school-node installer stops when the node has no gateway and warns on DHCP.

The network step is run for real under the installer's `set -euo pipefail`, with stand-in `ip` and
`nmcli` commands, so a pipeline that dies of SIGPIPE (Hutjena, 21 Dec 2026: the installer ended silently
after "== network") fails here.
"""
import os
import stat
import subprocess

SRC = open(os.path.join(os.path.dirname(__file__), "..", "edge", "deploy", "install.sh"), encoding="utf-8").read()


def _network_step(tmp_path, routes: str, method: str = "manual", env_extra=None):
    net = SRC.index('echo "== network')
    code = SRC.index('echo "== service account') if 'echo "== service account' in SRC else SRC.index('echo "== code ->')
    script = "set -euo pipefail\n" + SRC[net:code] + 'echo "REACHED CODE STEP"\n'
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    # Many routes, so an early-exiting reader would leave the writer with a broken pipe.
    big = routes + "".join(f"10.{i // 250}.{i % 250}.0/24 dev eth0 proto kernel scope link\n" for i in range(5000))
    (bindir / "routes.txt").write_text(big)
    fakes = {
        "ip": f'#!/bin/bash\ncat "{bindir}/routes.txt"\n',
        "nmcli": ('#!/bin/bash\nif [ "$1" = -t ]; then for i in $(seq 1 3000); do echo "conn$i:dev$i"; done; '
                  'echo "Wired:eth0"; else echo ' + method + '; fi\n'),
    }
    for name, body in fakes.items():
        p = bindir / name
        p.write_text(body)
        p.chmod(p.stat().st_mode | stat.S_IEXEC)
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", **(env_extra or {})}
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, timeout=60)


def test_installer_checks_the_network_before_installing():
    net = SRC.index("== network")
    assert net < SRC.index("== code ->")
    block = SRC[net:SRC.index("== code ->")]
    assert "exit 2" in block and "NEXA_EDGE_ALLOW_NO_GATEWAY" in block
    assert "ipv4.method" in block and "manual" in block


def test_network_step_passes_with_a_gateway_and_static_address(tmp_path):
    r = _network_step(tmp_path, "default via 10.10.50.1 dev eth0 proto static\n")
    assert r.returncode == 0, r.stderr
    assert "REACHED CODE STEP" in r.stdout and "WARNING" not in r.stdout


def test_network_step_warns_on_dhcp_and_continues(tmp_path):
    r = _network_step(tmp_path, "default via 10.10.50.1 dev eth0 proto dhcp\n", method="auto")
    assert r.returncode == 0, r.stderr
    assert "gets its address by DHCP" in r.stdout and "REACHED CODE STEP" in r.stdout


def test_network_step_stops_without_a_gateway(tmp_path):
    r = _network_step(tmp_path, "")
    assert r.returncode == 2 and "no default route" in r.stdout and "REACHED CODE STEP" not in r.stdout
    r = _network_step(tmp_path, "", env_extra={"NEXA_EDGE_ALLOW_NO_GATEWAY": "1"})
    assert r.returncode == 0 and "REACHED CODE STEP" in r.stdout
