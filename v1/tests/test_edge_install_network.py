"""NEXA-M5-001 section 7: the school-node installer stops when the node has no gateway and warns on DHCP."""
import os

SRC = open(os.path.join(os.path.dirname(__file__), "..", "edge", "deploy", "install.sh"), encoding="utf-8").read()


def test_installer_checks_the_network_before_installing():
    net = SRC.index("== network")
    assert net < SRC.index("== code ->")
    block = SRC[net:SRC.index("== code ->")]
    assert "grep -q '^default '" in block and "exit 2" in block and "NEXA_EDGE_ALLOW_NO_GATEWAY" in block
    assert "ipv4.method" in block and "manual" in block
