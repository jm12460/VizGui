"""Phone playback links grant access only to a selected source file."""
import json
import urllib.error
import urllib.request
from types import SimpleNamespace
from unittest import mock

import pytest

from vizgui import config, webremote


@pytest.fixture
def media_server(tmp_path):
    movie = tmp_path / 'movie.mp4'
    movie.write_bytes(b'0123456789')
    with mock.patch.object(config, 'CFG', {'web': {'token': 'secret'}, 'sources': [{'kind': 'local', 'path': str(tmp_path)}]}), \
         mock.patch.object(webremote, 'source_path', return_value=str(tmp_path)):
        server = webremote.start_web_server(object(), 0)
        try:
            yield f'http://127.0.0.1:{server.server_port}', movie, server
        finally:
            server.shutdown()
            server.server_close()


def fetch(url, *, data=None, headers=None, method=None):
    return urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers or {}, method=method), timeout=3)


def ticket(base, path, token='secret'):
    body = json.dumps({'path': str(path)}).encode()
    with fetch(base + '/api/media', data=body, headers={'X-Viz-Token': token, 'Content-Type': 'application/json'}) as response:
        return json.load(response)['url']


def test_ticket_requires_auth_and_confined_file(media_server, tmp_path):
    base, movie, _ = media_server
    with pytest.raises(urllib.error.HTTPError) as err:
        ticket(base, movie, 'wrong')
    assert err.value.code == 401
    outside = tmp_path.parent / 'outside.mp4'
    outside.write_bytes(b'x')
    with pytest.raises(urllib.error.HTTPError) as err:
        ticket(base, outside)
    assert err.value.code == 400
    with pytest.raises(urllib.error.HTTPError) as err:
        fetch(base + '/media/not-a-ticket')
    assert err.value.code == 404


def test_a_stream_to_resume_comes_with_the_place_of_whoever_asks(media_server):
    base, movie, server = media_server
    asked = []
    server.win = SimpleNamespace(web_place=lambda path, who, sure: asked.append((path, who)) or 122)

    def ask(**body):
        with fetch(base + '/api/media', data=json.dumps({'path': str(movie), **body}).encode(),
                   headers={'X-Viz-Token': 'secret', 'Content-Type': 'application/json'}) as response:
            return json.load(response)
    assert ask(saved=True)['pos'] == 122 and asked == [(str(movie), 'main')]
    assert 'pos' not in ask() and 'pos' not in ask(saved='yes') and len(asked) == 1


def test_media_range_head_and_expiry(media_server):
    base, movie, server = media_server
    url = ticket(base, movie)
    with fetch(base + url, headers={'Range': 'bytes=2-5'}) as response:
        assert response.status == 206
        assert response.headers['Content-Range'] == 'bytes 2-5/10'
        assert response.read() == b'2345'
    with fetch(base + url, headers={'Range': 'bytes=-3'}) as response:
        assert response.read() == b'789'
    with fetch(base + url, method='HEAD') as response:
        assert response.headers['Content-Length'] == '10'
        assert response.read() == b''
    with pytest.raises(urllib.error.HTTPError) as err:
        fetch(base + url, headers={'Range': 'bytes=99-'})
    assert err.value.code == 416
    with server.media_lock:
        server.media_tickets[url.rsplit('/', 1)[-1]] = (str(movie), 0)
    with pytest.raises(urllib.error.HTTPError) as err:
        fetch(base + url)
    assert err.value.code == 404


def test_media_handler_without_network(tmp_path, monkeypatch):
    import io
    import threading
    import types

    movie = tmp_path / 'video.mp4'
    movie.write_bytes(b'abcdefghij')
    monkeypatch.setattr(webremote, 'web_path_ok', lambda path: path == str(movie))
    handler = object.__new__(webremote._WebHandler)
    handler.server = types.SimpleNamespace(media_lock=threading.Lock(), media_tickets={'ticket': (str(movie), float('inf'), '')})
    handler.connection = types.SimpleNamespace(gettimeout=lambda: 15, settimeout=lambda s: None)
    handler.headers = {'Range': 'bytes=2-5'}
    handler.wfile = io.BytesIO()
    response = {}
    handler.send_response = lambda code: response.update(code=code)
    handler.send_header = lambda name, value: response.update({name: value})
    handler.end_headers = lambda: None
    handler._media('ticket')
    assert response['code'] == 206
    assert response['Content-Range'] == 'bytes 2-5/10'
    assert handler.wfile.getvalue() == b'cdef'


def test_a_removed_devices_links_stop_working(media_server, monkeypatch, tmp_path):
    from vizgui import devices
    monkeypatch.setattr(config, 'save_config', lambda cfg: None)
    base, movie, _ = media_server
    kept, lost = devices.issue('Kept phone'), devices.issue('Lost phone')
    links = {token: ticket(base, movie, token) for token in (kept, lost)}
    for link in links.values():
        with fetch(base + link) as response:
            assert response.read() == b'0123456789'
    devices.remove(next(d['id'] for d in devices.listing() if d['name'] == 'Lost phone'))
    with fetch(base + links[kept]) as response:
        assert response.read() == b'0123456789'
    with pytest.raises(urllib.error.HTTPError) as err:
        fetch(base + links[lost])
    assert err.value.code == 404


def test_a_removed_device_stops_getting_the_video_it_is_watching(media_server, monkeypatch, tmp_path):
    import http.client
    import time
    from vizgui import devices
    monkeypatch.setattr(config, 'save_config', lambda cfg: None)
    base, _, _ = media_server
    film = tmp_path / 'film.mp4'
    size = 48 * 1024 * 1024                       # more than the sockets hold
    with film.open('wb') as f:
        f.truncate(size)
    link = ticket(base, film, devices.issue('Lost phone'))
    with fetch(base + link) as response:
        response.read(1024)
        devices.remove(devices.listing()[0]['id'])
        time.sleep(1.1)
        with pytest.raises(http.client.IncompleteRead):
            response.read()


def test_new_pin_ends_links_except_for_the_desktop_on_this_computer(media_server):
    """"New PIN & QR" replaces the shared token. What this computer's own
    window is playing goes on; a phone paired with it long ago stops."""
    import types
    base, movie, _ = media_server
    link = ticket(base, movie)                    # asked for from this computer
    handler = object.__new__(webremote._WebHandler)
    handler.headers = {'X-Viz-Token': 'secret'}
    handler.client_address = ('192.0.2.7', 50000)
    handler.connection = types.SimpleNamespace(getsockname=lambda: ('192.0.2.1', 8950))
    phone = (str(movie), float('inf'), handler._link_owner())
    assert handler._link_good(phone)
    config.CFG['web']['token'] = 'a new one'
    assert not handler._link_good(phone)
    with fetch(base + link) as response:
        assert response.read() == b'0123456789'


def test_vlc_on_a_desktop_gets_links_for_every_video_type(media_server, tmp_path):
    """Phones' browsers play MP4/M4V/MOV; VLC on a desktop ("VLC on this PC")
    asks with player "vlc" and gets any video type, still only inside a source."""
    base, _, _ = media_server
    mkv = tmp_path / 'show.mkv'
    mkv.write_bytes(b'matroska')

    def ask(path, player=None):
        body = {'path': str(path)}
        if player:
            body['player'] = player
        with fetch(base + '/api/media', data=json.dumps(body).encode(),
                   headers={'X-Viz-Token': 'secret', 'Content-Type': 'application/json'}) as r:
            return json.load(r)
    with pytest.raises(urllib.error.HTTPError) as err:
        ask(mkv)                                           # a phone: refused
    assert err.value.code == 400
    url = ask(mkv, 'vlc')['url']
    with fetch(base + url, headers={'Range': 'bytes=0-3'}) as response:
        assert response.read() == b'matr'
    notes = tmp_path / 'notes.txt'
    notes.write_text('x')
    with pytest.raises(urllib.error.HTTPError):
        ask(notes, 'vlc')                                  # not a video
    outside = tmp_path.parent / 'outside.mkv'
    outside.write_bytes(b'x')
    with pytest.raises(urllib.error.HTTPError):
        ask(outside, 'vlc')                                # not in a source
