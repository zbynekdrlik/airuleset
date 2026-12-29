#!/usr/bin/env python3
"""Soniox stt-async-v6 file transcription with NATIVE speaker diarization — the PRIMARY
transcription path for requirement-bearing Slovak meetings.

Why this exists (the "use something better than whisper" mandate, twice from the user):
local whisper-large-v3-turbo mangles Slovak business terms and needs a caption track for
"who spoke". Soniox stt-async-v6 (1) transcribes Slovak materially better, (2) does native
speaker diarization (no caption track required), and (3) is a cloud API so it runs from dev1
with NO dev2 GPU contention. This is the same vendor the voiceagent already uses in prod.

It is dependency-light (urllib only) so it runs anywhere python3 does.

IMPORTANT — do NOT reuse the voiceagent bakery Soniox context here. That context locks the
vocabulary to CENTRUM bread terms and would BIAS an ERP meeting transcript toward
bakery words. This script ships its own optional Slovak-ERP context (Money/Odoo domain).

Usage:
  SONIOX_API_KEY=... python3 transcribe_soniox.py <audio.wav> <out_dir> [lang=sk] [context=erp|none|<terms file>]

Writes into <out_dir> (the shared contract, asr_contract.py — the ElevenLabs and Gemini
adapters write the same files, #1155):
  transcript.txt      — human-readable, "[mm:ss] Speaker N: text" per segment
  transcript.json     — {model, language, tokens, segments}
  speaker_turns.json  — [{speaker, start_s, end_s, text}]  (Phase 3 consumes this directly)
  summary.json        — {duration_s, n_tokens, n_segments, speakers, model}
  done | error        — terminal markers (same crash-aware watch pattern as transcribe.py)
"""
from __future__ import annotations

import getpass
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from asr_contract import (ERP_TERMS, context_terms, describe_error, fail, reset_markers,
                          write_contract)

SONIOX_BASE = "https://api.soniox.com/v1"
ASYNC_MODEL = "stt-async-v6"          # newest async model (verify against GET /v1/models)
POLL_INTERVAL_S = 5.0
POLL_MAX = 600                        # ~50 min ceiling for a long meeting


# --- optional Slovak ERP context (Money/Odoo). NOT the bakery context. -------------------
ERP_CONTEXT: dict[str, Any] = {
    "general": [
        {"key": "domain", "value": "Odoo ERP + Money — obchodné oddelenie, slovenčina"},
    ],
    "terms": ERP_TERMS,
    "text": (
        "Pracovná porada o obchodnom oddelení firmy. Hovorí sa o prenose dát "
        "z programu Money do Odoo: ponuky, objednávky, faktúry, zálohové faktúry, "
        "materiál, dodávatelia a výroba. Zachovaj slovenské odborné výrazy presne."
    ),
}


def _req(method: str, path: str, api_key: str, *, data: bytes | None = None,
         content_type: str | None = None, timeout: int = 300) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {api_key}"}
    if content_type:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(SONIOX_BASE + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read()
    return json.loads(body) if body else {}


def _upload(path: Path, api_key: str) -> str:
    boundary = "----meetinganalysissoniox"
    parts = [
        (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
         f'filename="{path.name}"\r\nContent-Type: audio/wav\r\n\r\n').encode(),
        path.read_bytes(),
        f"\r\n--{boundary}--\r\n".encode(),
    ]
    out = _req("POST", "/files", api_key, data=b"".join(parts),
               content_type=f"multipart/form-data; boundary={boundary}", timeout=600)
    return out["id"]


def _create(file_id: str, api_key: str, *, lang: str,
            context: dict[str, Any] | None) -> str:
    """Create the async transcription. Robust: if the API rejects the diarization flag or the
    context (400), retry without it rather than dying — a slightly poorer transcript beats none.
    """
    base = {
        "model": ASYNC_MODEL,
        "file_id": file_id,
        "language_hints": [lang],
        "enable_speaker_diarization": True,
        "client_reference_id": "meeting-analysis " + getpass.getuser(),     # the key is shared, this says whose it was
    }
    attempts = []
    if context:
        attempts.append({**base, "context": context})
    attempts.append(base)                                   # no context
    attempts.append({k: v for k, v in base.items()          # no diarization flag
                     if k != "enable_speaker_diarization"})
    last_err: Exception | None = None
    for body in attempts:
        try:
            created = _req("POST", "/transcriptions", api_key,
                           data=json.dumps(body).encode(), content_type="application/json")
            if "enable_speaker_diarization" not in body:
                print("WARN: created WITHOUT speaker diarization (API rejected the flag)",
                      flush=True)
            elif "context" not in body:
                print("WARN: created WITHOUT ERP context (API rejected it)", flush=True)
            return created["id"]
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:300]
            print(f"create attempt failed ({e.code}): {detail}", flush=True)
            last_err = e
    raise RuntimeError(f"soniox create failed on all attempts: {last_err}")


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) < 2:
        print("usage: transcribe_soniox.py <audio.wav> <out_dir> [lang]"
              " [context=erp|none|<terms file>]")
        return 2
    audio = Path(args[0])
    out = Path(args[1])
    lang = args[2] if len(args) > 2 else "sk"
    ctx_arg = args[3] if len(args) > 3 else "erp"
    reset_markers(out)

    api_key = os.environ.get("SONIOX_API_KEY", "").strip()
    if not api_key:
        return fail(out, "SONIOX_API_KEY not set")
    if not audio.exists():
        return fail(out, f"audio missing: {audio}")
    try:
        terms = context_terms(ctx_arg)
    except ValueError as e:
        return fail(out, str(e))
    # the built-in ERP context keeps its domain text; a term file sends terms only
    context = (None if terms is None
               else ERP_CONTEXT if ctx_arg.lower() == "erp" else {"terms": terms})

    try:
        print(f"uploading {audio.name} ({audio.stat().st_size/1e6:.1f} MB)…", flush=True)
        file_id = _upload(audio, api_key)
        print(f"file_id={file_id}; creating transcription ({ASYNC_MODEL}, diarization on)…",
              flush=True)
        tid = _create(file_id, api_key, lang=lang, context=context)
        print(f"transcription id={tid}; polling…", flush=True)

        status: dict[str, Any] = {}
        for i in range(POLL_MAX):
            status = _req("GET", f"/transcriptions/{tid}", api_key)
            st = status.get("status")
            if st in ("completed", "error"):
                break
            if i % 6 == 0:                                  # ~ every 30 s
                print(f"…{st} ({i*POLL_INTERVAL_S:.0f}s)", flush=True)
            time.sleep(POLL_INTERVAL_S)
        if status.get("status") != "completed":
            msg = f"{status.get('status')} {status.get('error_message')}"
            (out / "error").write_text(msg)
            print(f"ERROR: transcription did not complete: {msg}", flush=True)
            return 1

        transcript = _req("GET", f"/transcriptions/{tid}/transcript", api_key)
        tokens = list(transcript.get("tokens") or [])
        # best-effort cleanup of server-side objects
        for p in (f"/transcriptions/{tid}", f"/files/{file_id}"):
            try:
                _req("DELETE", p, api_key)
            except Exception:
                pass

        write_contract(out, model=ASYNC_MODEL, language=lang, tokens=tokens)
        return 0
    except Exception as e:                                   # noqa: BLE001 — mark + surface, never hang
        return fail(out, describe_error(e))


if __name__ == "__main__":
    raise SystemExit(main())
