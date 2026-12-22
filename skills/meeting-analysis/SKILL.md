---
name: meeting-analysis
description: Analyze meeting/call recordings multimodally — Soniox stt-async-v5 transcription + screenshare reading. Load for recorded calls.
user-invocable: true
---

# Multimodal Meeting Analysis

A recorded meeting has three channels: what was said, who said it, and what was on the shared screen. Requirements often live only on the screen, so an analysis of the audio alone is incomplete. This procedure transcribes with Soniox, reads every distinct screen, writes the notes, checks them for gaps, and improves the method.

## Rules

0. **Interpretation stays in the main session.** Phases 4-6 (reading screens, correlation, synthesis, questions) stay in main, whole and without sampling. A subagent may do only the mechanical phases 1-3 (extract, asr, dedup). `block-meeting-analysis-delegation.sh` refuses any other dispatch.
1. **Read every distinct screen yourself** with the Read tool. Do not ask the owner what was shown.
2. **A shown document is a primary source.** Transcribe a requirements document, quote, invoice or specification word for word into `<name>_verbatim.md`.
3. **Redact the customer while you write.** Every name of a customer's person or company becomes `[redigované]` in the moment you write the line, also in verbatim text (Odberateľ columns, title blocks). Keep order and document codes (ZAK/OP/PV), dimensions, quantities, statuses and labels, and keep the names of our own side (team, products, vendors): they are context, not the leak.
4. **Capture everything.** When you are not sure that something is a requirement, write it down. What the client repeats weighs most.
5. **You choose the transcription.** Soniox `stt-async-v5` is the primary: better Slovak, speaker labels included, no GPU. Whisper on dev2 is the fallback when the Soniox key, network or account fails. The script carries an ERP vocabulary; do not reuse the bakery vocabulary of voiceagent, it bends the transcript toward bread words.

## Setup

Every Bash call is a new shell, so start each block with these lines:

```bash
SKILL=$HOME/devel/airuleset/skills/meeting-analysis
WORK=$HOME/uploads/acme-call/work        # one directory per meeting, a real topic
```

## Phase 0 — Receive the recording

Skip it when the file is already on the box. Otherwise give the owner an upload page:

```bash
mkdir -p "$WORK" && python3 ~/devel/airuleset/airuleset.py upload --dir "$(dirname "$WORK")" --ttl 14400
```

It prints one checked public URL and the path of its log. When the file has arrived, take the real path from `grep SAVED ~/.claude/upload-logs/upload-<port>.log` and check the size. The name is kept with spaces and diacritics (`nahrávka test (1).mp4`), so always quote it.

## Phases 1-3 — Mechanics

Main may run them itself or dispatch a worker with the WORK directory and the VIDEO path. The first line of that prompt is `MECHANICAL-ONLY: extract|asr|dedup` (the one that applies), and the prompt asks for no interpretation.

### Phase 1 — Extract

```bash
VIDEO="$HOME/uploads/acme-call/<saved-name>"
bash "$SKILL/scripts/extract.sh" "$VIDEO" "$WORK"
```

It writes `audio.wav`, `frames/f_*.jpg` (one per 8 s), `duration_s.txt`, and `subs.srt` or `subs.vtt` when the recording has text captions. An audio-only recording gives no frames; then skip the screens.

### Phase 2 — Transcribe with Soniox

The key comes from the environment, then `~/.soniox.env`, then the voiceagent file on dev1.

```bash
export SONIOX_API_KEY=${SONIOX_API_KEY:-$(grep -hoE 'SONIOX_API_KEY=[^[:space:]]+' "$HOME/.soniox.env" /home/newlevel/devel/voiceagent/.env 2>/dev/null | head -1 | cut -d= -f2)}
# a newer async model than v5? then tell the owner and update the script
curl -s https://api.soniox.com/v1/models -H "Authorization: Bearer $SONIOX_API_KEY" | grep -o 'stt-async-v[0-9]*' | sort -u | tail -1
cd "$WORK" && rm -f done error && setsid nohup python3 "$SKILL/scripts/transcribe_soniox.py" audio.wav "$WORK" sk erp >soniox.log 2>&1 < /dev/null &
```

Wait in the background; an hour of audio takes a few minutes:

```bash
for i in $(seq 1 60); do
  [ -f "$WORK/done" ]  && { echo DONE;  cat "$WORK/summary.json"; break; }
  [ -f "$WORK/error" ] && { echo ERROR; cat "$WORK/error"; tail -5 "$WORK/soniox.log"; break; }
  pgrep -f transcribe_soniox.py >/dev/null || { echo PROCESS_GONE; tail -8 "$WORK/soniox.log"; break; }
  sleep 30
done
```

The result is `transcript.txt`, `transcript.json`, `speaker_turns.json` and `summary.json`. On an error read the log and fix the cause. A `WARN` means the API refused speaker labels or the vocabulary and the script went on without them. Other providers and how to compare them: `scripts/AB_ASR.md`.

### Phase 2 fallback — Whisper on dev2

About 15–20 minutes for an hour of audio. The card (8 GB) is shared with production inference: start only with about 4000 MiB free and never stop another process on it.

```bash
D=newlevel@100.82.64.27
ssh $D 'python3 -c "import torch,transformers,accelerate,soundfile" || pip install --user "transformers>=4.40" accelerate soundfile'
ssh $D 'nvidia-smi --query-gpu=memory.free --format=csv,noheader; mkdir -p ~/asr'
rsync -a "$WORK/audio.wav" "$SKILL/scripts/transcribe.py" $D:~/asr/
ssh $D 'cd ~/asr && rm -f done error && PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True \
  setsid nohup python3 transcribe.py audio.wav . openai/whisper-large-v3-turbo sk >asr.log 2>&1 < /dev/null & echo launched'
```

Name the language (`sk`); detection mistakes Slovak for Czech or Polish. Wait as above on `~/asr/done`, `~/asr/error` and `pgrep -f transcribe.py`, with a limit of about twice the expected time. A process that is alive after the limit is still running, not dead. Then fetch the results: `rsync -a "$D:~/asr/transcript.*" "$D:~/asr/summary.json" "$WORK/"`. Speakers come from the captions here.

### Phase 3 — Distinct screens

`prep.py` also writes `speaker_turns.json` from the captions, so keep the better one from Soniox:

```bash
python3 -c 'import PIL' 2>/dev/null || pip install --user Pillow
[ -f "$WORK/speaker_turns.json" ] && cp "$WORK/speaker_turns.json" "$WORK/speaker_turns.soniox.json"
python3 "$SKILL/scripts/prep.py" "$WORK"
[ -f "$WORK/speaker_turns.soniox.json" ] && mv "$WORK/speaker_turns.soniox.json" "$WORK/speaker_turns.json"
```

It writes `frames_kept/scr_NNN_tSSSSS.jpg`, one per distinct screen. An hour gives dozens (413 frames became 57). If hundreds remain, raise the threshold: `prep.py "$WORK" 8 16`. If caption speakers come back as `["?"]`, add the printed label format to `SPK_PATTERNS` in the script. `t_sec` is accurate to ±8 s.

## Phase 4 — Read every screen

Open each `frames_kept/scr_*.jpg` and write `screen_inventory.md`: which system and screen it is, every field, column, value, status and button, the capability it implies, and what the speaker says about it at that time (`transcript.txt`, `speaker_turns.json`). Shown documents go word for word into `*_verbatim.md`.

The first line of `screen_inventory.md`, `NOTES.md` and `MAPPING.md` is the authorship stamp `Analysed-by: main <model>`, and the final report repeats it; `stop-check-meeting-analysis.sh` checks both. Run this from the session's directory, not from WORK:

```bash
PYTHONPATH=$HOME/devel/airuleset python3 -c 'import cli_authorship,os;print(cli_authorship.stamp_line("Analysed", os.getcwd()))'
```

## Phase 5 — Synthesis and completeness

Write `NOTES.md` (the summary, specification or decision log the owner asked for) and `MAPPING.md` (each requirement → its ticket and evidence). Then, before you report:

- **Redaction check.** Search every file you produced for a customer's name and redact what you find.
- **Completeness check.** Go through each screen and speaker turn again and tick where it landed; anything without a place is a gap to fix. For a large meeting one read-only `Explore` agent may search the finished files for what is missing; it writes nothing (when the delegation gate stops it, add `airuleset:meeting-delegation-ok completeness check` to the prompt). Repeat until nothing is missing.
- **Tickets.** Everything agreed and not done has a place on a ticket, with its evidence: time and speaker, the screen file, or the verbatim line.
- **Client board.** Agreements also go into each affected Odoo board task (`client-board-tasks.md` rule 16).

When the client complains about delivered work, first find out which version they used (`ssh <host> 'git -C <addon> rev-parse HEAD'` against the merge date): an old environment needs a deploy, not a new fix. Then sort each point: already fixed and waiting for a deploy; a regression (name the ticket that claimed it, what the call shows, and what is expected); unclear to the user, which is a real finding about labels and wording; or a new requirement that was never promised.

## Phase 6 — Improve the method

Ask what was slow, weak or missing in the method, not in the content, and end the report with one line `🔧 Self-improve: <lesson, or why nothing changes>`. In the airuleset session edit this skill or its scripts and commit. From any other project that repository is read-only: a defect that spoiled the result goes to airuleset as a ticket. A lesson about one client goes into that project's memory.

Deliver files to the owner as links: `python3 ~/devel/airuleset/airuleset.py share "$WORK/NOTES.md"`.
