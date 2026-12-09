from unittest import mock

from vizgui import net, platforms


def test_lan_cidr_delegates_to_platform_with_local_ip():
    with mock.patch.object(net, "local_ip", return_value="10.0.0.5"), \
         mock.patch.object(platforms, "lan_cidr", return_value="10.0.0.0/24") as m:
        assert net.lan_cidr() == "10.0.0.0/24"
    m.assert_called_once_with("10.0.0.5")


def test_local_ip_prefers_address_that_reaches_the_tv():
    routes = {"10.0.0.105": "10.0.0.140", "8.8.8.8": "10.2.0.2"}
    assert net.local_ip(targets=["10.0.0.105"], interfaces=[], probe=routes.get) == "10.0.0.140"


def test_local_ip_skips_vpn_and_virtual_interfaces():
    ifaces = [("lo", "127.0.0.1", 8), ("proton0", "10.2.0.2", 32),
              ("virbr0", "192.168.122.1", 24), ("enp8s0", "10.0.0.140", 24)]
    vpn_default = {"8.8.8.8": "10.2.0.2"}.get
    assert net.local_ip(targets=[], interfaces=ifaces, probe=vpn_default) == "10.0.0.140"
    wg = [("wg0", "10.8.0.2", 24), ("wlp7s0", "192.168.1.20", 24)]
    assert net.local_ip(targets=[], interfaces=wg, probe=lambda d: "10.8.0.2") == "192.168.1.20"


def test_local_ip_falls_back_to_default_route_then_loopback():
    assert net.local_ip(targets=[], interfaces=[], probe=lambda d: "192.168.1.9") == "192.168.1.9"
    assert net.local_ip(targets=[], interfaces=[], probe=lambda d: None) == "127.0.0.1"
    lan = [("eth0", "192.168.1.9", 24), ("eth1", "192.168.2.9", 24)]
    assert net.local_ip(targets=[], interfaces=lan, probe=lambda d: "192.168.2.9") == "192.168.2.9"


def test_interface_addresses_parses_ip_output(monkeypatch):
    out = ("1: lo    inet 127.0.0.1/8 scope host lo\n"
           "2: enp8s0    inet 10.0.0.140/24 brd 10.0.0.255 scope global enp8s0\n"
           "9: proton0    inet 10.2.0.2/32 scope global proton0\n")
    monkeypatch.setattr(net.shutil, "which", lambda _: "/usr/bin/ip")
    run = mock.Mock(return_value=mock.Mock(stdout=out))
    assert net._interface_addresses(run=run) == [
        ("lo", "127.0.0.1", 8), ("enp8s0", "10.0.0.140", 24), ("proton0", "10.2.0.2", 32)]
