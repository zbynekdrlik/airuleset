"""airuleset webterm: the short-lived key for a spoken prompt (#1627).

The page streams the microphone straight to Soniox (`cli_webterm_voice`), so it needs
a key. Ours never leaves this box: the gateway asks Soniox for a temporary one that
opens a single stream, must be used within a minute, and whose stream ends after ten.
A stolen one is therefore worth one dictation.

Stdlib only. The gateway owns the login and the same-origin check; this module never
logs a key, nor the text of an answer that could carry one.
"""
import asyncio
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

KEY_NAME = "SONIOX_API_KEY"
MINT_URL = "https://api.soniox.com/v1/auth/temporary-api-key"
STREAM_URL = "wss://stt-rt.soniox.com/transcribe-websocket"
MODEL = "stt-rt-v6"
OPEN_WITHIN_S = 60
MAX_SPEECH_S = 600
HTTP_TIMEOUT_S = 10
# More than a person speaks: a page that asks in a loop stops costing anything.
MAX_KEYS, PER_S = 30, 600


def read_key(env_file):
    """The value of ``SONIOX_API_KEY=…`` in ``env_file`` (the shape of `~/.soniox.env`)."""
    for line in Path(env_file).expanduser().read_text(encoding="utf-8").splitlines():
        name, eq, value = line.strip().partition("=")
        if eq and name.replace("export ", "").strip() == KEY_NAME and value.strip(" \"'"):
            return value.strip(" \"'")
    raise ValueError("no %s in the key file" % KEY_NAME)


def _post(url, key, body):
    req = urllib.request.Request(
        url, method="POST", data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json",
                 "User-Agent": "airuleset-webterm"})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as r:
        return json.loads(r.read().decode("utf-8"))


class VoiceKeys:
    """``await answer()`` -> ``(HTTP status line, dict)`` for `POST /voice-key`."""

    def __init__(self, env_file, post=_post, now=time.monotonic):
        self.env_file, self._post, self._now, self._given = env_file, post, now, []

    def _mint(self):
        got = self._post(MINT_URL, read_key(self.env_file), {
            "usage_type": "transcribe_websocket", "expires_in_seconds": OPEN_WITHIN_S,
            "single_use": True, "max_session_duration_seconds": MAX_SPEECH_S,
            "client_reference_id": "airuleset-webterm"})
        key = got.get("api_key") if isinstance(got, dict) else None
        if not isinstance(key, str) or not key:
            raise ValueError("no key in the answer")
        return key

    async def answer(self):
        now = self._now()
        self._given = [t for t in self._given if now - t < PER_S]
        if len(self._given) >= MAX_KEYS:
            return "429 Too Many Requests", {"error": "limit"}
        self._given.append(now)
        try:
            key = await asyncio.get_running_loop().run_in_executor(None, self._mint)
        except urllib.error.HTTPError as e:
            return self._refused("Soniox answered HTTP %d" % e.code)
        except (OSError, ValueError) as e:      # no network, no key file, a strange answer
            return self._refused(type(e).__name__)
        return "200 OK", {"key": key, "url": STREAM_URL, "model": MODEL, "max_s": MAX_SPEECH_S}

    @staticmethod
    def _refused(why):
        import sys
        sys.stderr.write("webterm-gateway: no voice key: %s\n" % why)
        return "502 Bad Gateway", {"error": why}
