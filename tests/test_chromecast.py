import types
from unittest import mock

from vizgui import chromecast


def test_scan_parse():
    out = ('1) device="E60-E3" device_name="Basement Display" '
           'address="10.0.0.105:8009" uuid="abc123"\n'
           '2) device="Chromecast" device_name="Office" '
           'address="10.0.0.9:8009" uuid="def456"\n')
    with mock.patch.object(chromecast.subprocess, "run",
                           return_value=types.SimpleNamespace(stdout=out, returncode=0)):
        devs = chromecast.scan_cast_devices()
    assert len(devs) == 2
    assert devs[0]["name"] == "Basement Display"
    assert devs[0]["addr"] == "10.0.0.105"
    assert devs[0]["cast_port"] == "8009"
    assert devs[1]["addr"] == "10.0.0.9"


def test_scan_empty_on_error():
    with mock.patch.object(chromecast.subprocess, "run", side_effect=OSError):
        assert chromecast.scan_cast_devices() == []


def test_scan_skips_lines_without_address():
    out = 'no devices found\n'
    with mock.patch.object(chromecast.subprocess, "run",
                           return_value=types.SimpleNamespace(stdout=out, returncode=0)):
        assert chromecast.scan_cast_devices() == []


def test_gc_returns_gracefully_without_device():
    # no cast device configured -> don't invoke go-chromecast with a None address
    with mock.patch.object(chromecast.subprocess, "run",
                           side_effect=AssertionError("must not run gc without a device")):
        for device in (None, {}, {"addr": None}):
            ok, msg = chromecast.gc("status", device=device)
            assert ok is False and "no cast device" in msg


# ---- discover(): why a scan found nothing (beta readiness P1-3) ----------

def _run(**result):
    return mock.patch.object(chromecast.subprocess, "run",
                             return_value=types.SimpleNamespace(**result))


def test_discover_missing_binary_says_install():
    with mock.patch.object(chromecast.subprocess, "run", side_effect=FileNotFoundError):
        scan = chromecast.discover()
    assert scan["error"] == chromecast.MISSING and scan["devices"] == []
    assert "go-chromecast isn't installed" in scan["message"]
    assert "TV" not in scan["message"].split(".")[0]      # not blamed on the TV


def test_discover_timeout_is_not_no_devices():
    timeout = chromecast.subprocess.TimeoutExpired(["go-chromecast", "ls"], 8)
    with mock.patch.object(chromecast.subprocess, "run", side_effect=timeout):
        scan = chromecast.discover()
    assert scan["error"] == chromecast.TIMEOUT
    assert "didn't finish within 8 seconds" in scan["message"]


def test_discover_failed_scan_reports_go_chromecast_error():
    # go-chromecast exits 1 when discovery itself breaks, on stdout, in colour.
    out = "\x1b[0;31merror\x1b[0m: unable to discover chromecast devices: no multicast interface\n"
    with _run(stdout=out, stderr="", returncode=1):
        scan = chromecast.discover()
    assert scan["error"] == chromecast.FAILED
    assert "unable to discover chromecast devices: no multicast interface" in scan["message"]
    assert "\x1b" not in scan["message"]


def test_discover_nothing_found_is_a_successful_scan():
    # ...and exits 0 with an "error:" line when the network has no devices.
    out = "\x1b[0;31merror\x1b[0m: no cast devices found on network\n"
    with _run(stdout=out, stderr="", returncode=0):
        scan = chromecast.discover()
    assert scan == {"devices": [], "error": None, "message": ""}


def test_discover_other_os_error_is_a_failure():
    with mock.patch.object(chromecast.subprocess, "run", side_effect=PermissionError("denied")):
        scan = chromecast.discover()
    assert scan["error"] == chromecast.FAILED and "denied" in scan["message"]
