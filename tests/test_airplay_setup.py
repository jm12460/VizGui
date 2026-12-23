"""Exercise setup pairing without accessing a network or saved settings."""
import asyncio
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication, QDialog

from vizgui.ui import dialogs


@pytest.mark.parametrize('mode', ['auto', '1'])
@pytest.mark.parametrize('accept', [True, False])
def test_pairing_adds_target_only_after_success(monkeypatch, accept, mode):
    app = QApplication.instance() or QApplication([])
    setup = dialogs.SetupDialog.__new__(dialogs.SetupDialog)
    QDialog.__init__(setup)
    setup.b_airplay = Mock()
    setup.tgt_status = Mock()
    setup.targets = []
    setup._refresh = Mock()
    pending_dialogs = []
    calls = []
    class Runner:
        def call(self, coro, timeout=20):
            return asyncio.run(coro)
        def close(self): calls.append('loop closed')
    class Pair:
        @classmethod
        async def create(cls, device, selected_mode):
            assert selected_mode == mode
            return cls()
        async def begin(self): return True
        async def finish(self, pin):
            assert pin == '1234'
            return 'private-credential'
        async def close(self): calls.append('pair closed')
    async def find(*args): return object()
    def run(fn, done=None):
        try:
            result = fn()
        except Exception as exc:
            result = {'error': str(exc)}
        if done: done(result)
    monkeypatch.setattr(dialogs.airplay, 'LoopThread', Runner)
    monkeypatch.setattr(dialogs.airplay, 'PairingSession', Pair)
    monkeypatch.setattr(dialogs.airplay, 'find_device', find)
    monkeypatch.setattr(dialogs, 'run_async', run)
    monkeypatch.setattr(dialogs, 'show_dialog', lambda dialog: pending_dialogs.append(dialog))
    setup._pair_airplay({'name': 'TV', 'address': '192.0.2.1', 'identifier': 'device-id'}, mode)
    assert setup.targets == []
    if accept:
        pending_dialogs[0].setTextValue('1234')
        pending_dialogs[0].accept()
        target = {'type': 'airplay', 'name': 'TV', 'addr': '192.0.2.1',
                  'identifier': 'device-id', 'airplay_credentials': 'private-credential'}
        if mode == '1':
            target['airplay_protocol'] = '1'
        assert setup.targets == [target]
    else:
        pending_dialogs[0].reject()
        assert setup.targets == []
    assert calls == ['pair closed', 'loop closed']
    setup.deleteLater()
    app.processEvents()


def test_legacy_pairing_rejects_tv_without_advertised_v1(monkeypatch):
    app = QApplication.instance() or QApplication([])
    setup = dialogs.SetupDialog.__new__(dialogs.SetupDialog)
    QDialog.__init__(setup)
    setup.tgt_status = Mock()
    setup.b_airplay = Mock()
    monkeypatch.setattr(dialogs, 'run_async', Mock())
    setup._pair_airplay({'name': 'TV', 'video_v1': False}, '1')
    dialogs.run_async.assert_not_called()
    assert 'does not advertise AirPlay 1' in setup.tgt_status.setText.call_args.args[0]
    setup.deleteLater()
    app.processEvents()


def _classic_setup(monkeypatch, probe_result):
    setup = dialogs.SetupDialog.__new__(dialogs.SetupDialog)
    QDialog.__init__(setup)
    setup.tgt_status = Mock()
    setup.b_by_addr = Mock()
    setup.targets = [{'type': 'cast', 'name': 'Basement TV', 'addr': '192.0.2.10'}]
    setup._refresh = Mock()
    typed, probed = [], []
    monkeypatch.setattr(dialogs, 'text_input',
                        lambda parent, title, label, accepted: accepted(typed.pop(0)))
    monkeypatch.setattr(dialogs, 'probe_tv', lambda text: probed.append(text) or probe_result)
    monkeypatch.setattr(dialogs, 'run_async', lambda work, done: done(work()))
    return setup, typed, probed


def test_classic_add_by_address(monkeypatch):
    QApplication.instance() or QApplication([])
    device = {'name': 'Den TV', 'addr': '192.0.2.21', 'cast_port': '8009', 'uuid': 'u-21'}
    setup, typed, probed = _classic_setup(monkeypatch, {'ok': True, 'device': device})
    typed.append('192.0.2.21')
    setup._add_by_address()
    assert setup.targets[-1] == {'type': 'cast', 'name': 'Den TV', 'addr': '192.0.2.21',
                                 'cast_port': '8009', 'uuid': 'u-21'}
    assert 'Added Den TV' in setup.tgt_status.setText.call_args.args[0]
    for text in ('192.0.2.10', 'nonsense'):              # duplicate, invalid: never probed
        typed.append(text)
        setup._add_by_address()
    assert probed == ['192.0.2.21'] and len(setup.targets) == 2
    assert 'IP address' in setup.tgt_status.setText.call_args.args[0]


def test_classic_add_by_address_unreachable(monkeypatch):
    QApplication.instance() or QApplication([])
    setup, typed, _ = _classic_setup(monkeypatch, {'ok': False, 'error': 'Nothing answered at 192.0.2.30:8009.'})
    typed.append('192.0.2.30')
    setup._add_by_address()
    assert len(setup.targets) == 1
    assert setup.tgt_status.setText.call_args.args[0].startswith('Nothing answered')


def test_classic_empty_scan_mentions_add_by_address(monkeypatch):
    QApplication.instance() or QApplication([])
    setup = dialogs.SetupDialog.__new__(dialogs.SetupDialog)
    QDialog.__init__(setup)
    setup.tgt_status = Mock()
    setup.b_scan = Mock()
    setup._scan_done({'devices': [], 'error': None, 'message': ''})
    text = setup.tgt_status.setText.call_args.args[0]
    assert '“Scan for Cast devices”' in text and 'Add by address…' in text
