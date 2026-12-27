"""Subtitle and audio choices for "VLC on this PC" (localplay.py).

The server lists a file's tracks (/api/tracks), as it does for its own
targets. A choice opens the stream again at the same place with VLC's own
options, which count tracks by position: VLC can also switch while playing,
but by numbers that aren't the listed ones in every container (MPEG-TS).

A subtitle file next to the video is on the server, and VLC takes one from
disk only. So it's fetched first, over the client's own connection."""
import os
import tempfile
import urllib.request

from ..paths import log

OFF = "off"                       # as opposed to None: VLC decides (a default track shows)
MAX_BYTES = 16 * 1024 * 1024      # far above any text subtitles; a VobSub .sub is video-sized
TIMEOUT = 15


def listed(client, path):
    """{"audio": [...], "subs": [...]} the server offers for ``path``; empty
    from a server that's too old, or when it can't tell."""
    try:
        answer = client.media_tracks(path)
    except Exception as exc:      # noqa: BLE001 - it plays without a choice
        log.info("VLC on this PC: no track list from the server (%s)", exc)
        return {}
    if not isinstance(answer, dict) or not answer.get("ok"):
        return {}
    return {kind: [t for t in answer.get(kind) or [] if isinstance(t, dict)]
            for kind in ("audio", "subs")}


class SubtitleFiles:
    """Subtitle files fetched from the server, kept until the next or the end."""
    def __init__(self, client):
        self._client, self._folder = client, None

    def option(self, path, tracks, choice):
        """What VlcTarget.start takes as ``sub`` for the subtitle ``choice``
        (its "i", OFF or None). Raises OSError or ValueError if its file
        can't be had."""
        if choice is None or choice == OFF:
            return None if choice is None else False
        track = next((t for t in tracks.get("subs") or [] if t.get("i") == choice), None)
        if track is None:
            raise ValueError("no such subtitles")
        if not track.get("external"):
            return {"si": int(track["si"])}
        return {"external": self._fetch(path, str(track.get("label") or ""))}

    def _fetch(self, path, name):
        client = self._client
        link = client.request_media(path, subtitle=name)
        if not isinstance(link, dict) or not link.get("ok") or not link.get("url"):
            raise ValueError((link or {}).get("error") or "the server didn't give it")
        request = urllib.request.Request(client.stream_url(link["url"]))
        with client.open_stream(request, TIMEOUT) as response:
            data = response.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("too large for text subtitles")
        self.close()
        self._folder = tempfile.TemporaryDirectory(prefix="vizgui-subtitles-",
                                                   ignore_cleanup_errors=True)
        ending = os.path.splitext(name)[1].lower()
        local = os.path.join(self._folder.name, "subtitles" + (ending if ending[1:].isalnum() else ""))
        with open(local, "wb") as f:
            f.write(data)
        return local

    def close(self):
        folder, self._folder = self._folder, None
        if folder is not None:
            folder.cleanup()
