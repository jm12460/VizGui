from vizgui import devices


def test_describe_user_agents():
    assert devices.describe("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0) Version/18.0 "
                            "Mobile/15E148 Safari/604.1") == "iPhone · Safari"
    assert devices.describe("Mozilla/5.0 (iPhone) CriOS/140.0 Mobile Safari/604.1") \
        == "iPhone · Chrome"
    assert devices.describe("Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 "
                            "Chrome/140.0 Mobile Safari/537.36") == "Android · Chrome"
    assert devices.describe("Mozilla/5.0 (Android 15; Mobile; rv:140.0) Gecko Firefox/140.0") \
        == "Android · Firefox"
    assert devices.describe(None) == "Phone"


def test_names_are_cleaned_and_devices_capped(monkeypatch):
    from vizgui import config
    monkeypatch.setattr(config, "CFG", {"web": {"token": "shared"}})
    token = devices.issue("evil\x1b[2Jname" + "x" * 100)
    name = devices.listing()[0]["name"]
    assert "\x1b" not in name and len(name) == 60
    for i in range(devices.MAX_DEVICES + 5):
        devices.issue(f"d{i}")
    assert len(devices.listing()) == devices.MAX_DEVICES
    assert not devices.authorized(token)          # oldest dropped
    assert devices.authorized("shared") and not devices.authorized("")


def test_ago():
    assert devices.ago(None) == ""
    assert devices.ago(100, now=130) == "just now"
    assert devices.ago(0.5, now=600) == "9 min ago"
    assert devices.ago(1, now=1 + 7200) == "2 h ago"
    assert devices.ago(1, now=1 + 86400) == "1 day ago"


def test_setup_lists_and_removes_paired_devices(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from vizgui import config
    from vizgui.ui import dialogs
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(config, "CFG", {"web": {"token": "t", "pin": "123456", "port": 8950},
                                        "sources": [], "targets": []})
    phone = devices.issue("iPhone · Safari")
    laptop = devices.issue("Desktop · laptop", "desktop")
    dialog = dialogs.SetupDialog(None)
    rows = [dialog.dev_list.item(i).text() for i in range(dialog.dev_list.count())]
    assert rows[0].startswith("📱  iPhone · Safari") and rows[1].startswith("💻  Desktop")
    assert not dialog.b_dev_remove.isEnabled()
    dialog.dev_list.setCurrentRow(0)
    monkeypatch.setattr(dialogs, "confirm", lambda parent, title, text, yes: yes())
    dialog._remove_device()
    assert dialog.dev_list.count() == 1
    assert not devices.authorized(phone) and devices.authorized(laptop)
