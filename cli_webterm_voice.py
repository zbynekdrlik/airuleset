"""airuleset webterm: a spoken prompt (#1627, owner 29.12.2026).

A microphone button at the prompt (also `Ctrl+Space`) opens a strip under the
terminal: at the right end of the rule over Claude's prompt, on a phone at the right end of the
key bar, under the thumb (#1659). The page streams the microphone to Soniox and shows the words as they
come. "Vložiť" (or `Ctrl+Space` again) puts them into the open window's prompt,
unsent, so they can be corrected; "Odoslať" (or Enter) also presses Enter; "Zrušiť"
(or Esc) drops them. On the phone's page there is no strip: its one button starts and
sends, and the words grow in its box (`wtPhoneVoice`, #1659).

The key comes from `POST /voice-key` (`cli_webterm_voice_key`): one stream, one minute
to open it. It travels in the WebSocket protocols list, the only place a browser has
for it (Soniox refuses the `api_key` field of the start message from 15.1.2027).
The sound is raw 16-bit mono from an `AudioWorklet`: `MediaRecorder` gives MP4 on an
iPhone, which the live service does not take. What is said before the connection
stands is kept and sent first, so nobody has to wait for a signal.

The text goes in through the tab's own xterm, as the phone box does it (`term.paste`,
Enter through `keybarSend`), and it is `textContent` on the page, never markup.

PURE CONSTANT LEAF, the `cli_webterm_keybar` contract: no imports, no defs. Rendered
behind the phone script (which has `keybarSend`), only for a lane with a voice key.
"""

VOICE_CSS = """/* #1627: the spoken prompt. The strip lies over the terminal's last rows, so the
   fixed grid is never refitted while somebody speaks. */
#mic { position: absolute; right: 14px; bottom: var(--at); z-index: 4; display: flex; align-items: center;
  justify-content: center; width: 30px; height: 28px; padding: 0; border: 1px solid #2b2b2b;
  border-radius: 6px; background: #1b1b1b; color: #9a9a9a; cursor: pointer; }
#mic:hover { background: #262626; color: #F2F2F2; }
#mic.on { color: #E74856; border-color: #E74856; }
#keybar #mic { position: sticky; right: 0; bottom: auto; margin-left: auto; width: 52px; height: 44px;
  color: #F2F2F2; box-shadow: -6px 0 0 #0C0C0C, 6px 0 0 #0C0C0C; }
#keybar #mic.on { color: #E74856; border-color: #E74856; }
#mic svg { width: 16px; height: 16px; fill: currentColor; }
#keybar #mic svg { width: 20px; height: 20px; }
#voice { display: none; }
#voice.on { display: flex; position: absolute; left: 0; right: 0; bottom: 0; z-index: 3;
  align-items: flex-end; gap: 10px; padding: 10px 12px; background: #1b1b1b;
  border-top: 1px solid #3f3f3f; color: #F2F2F2; font: 15px/1.4 system-ui, sans-serif; }
#mic + #voice.on { padding-right: 56px; }          /* the button stays on top: the same press ends it */
#voicemeter { flex: 0 0 6px; height: 34px; border-radius: 3px; background: #2b2b2b;
  overflow: hidden; display: flex; align-items: flex-end; }
#voicemeter i { display: block; width: 100%; height: 100%; background: #E74856;
  transform: scaleY(0); transform-origin: bottom; }
#voicetext { flex: 1 1 auto; min-width: 0; }
#voiceto { color: #9a9a9a; font-size: 12px; overflow: hidden; text-overflow: ellipsis;
  white-space: nowrap; }
#voicewords { max-height: 40vh; overflow-y: auto; overflow-wrap: anywhere; min-height: 1.4em; }
#voicewords .soft { color: #9a9a9a; }
#voice button { flex: 0 0 auto; height: 34px; padding: 0 12px; border: 1px solid #3f3f3f;
  border-radius: 6px; background: #262626; color: #F2F2F2; font: inherit; font-size: 14px;
  cursor: pointer; }
#voice #voicesend { border-color: #3B78FF; background: #3B78FF; color: #fff; }
@media (max-width: 700px) {
  #voice.on { flex-wrap: wrap; }
  #voicetext { flex-basis: calc(100% - 20px); }
  #voice button { height: 44px; flex: 1 1 0; }
}
"""

# Raw string: the script's own escapes must reach the browser.
VOICE_HTML = r"""<div id="voice" role="dialog" aria-label="Diktovanie">
<div id="voicemeter"><i></i></div>
<div id="voicetext"><div id="voiceto"></div><div id="voicewords" aria-live="polite"></div></div>
<button id="voicesend" type="button" title="Enter">Odoslať</button>
<button id="voiceput" type="button" title="Ctrl+medzerník">Vložiť</button>
<button id="voicedrop" type="button" title="Esc">Zrušiť</button>
</div>
<script>
// #1627: see cli_webterm_voice.py.
const VOICE_RATE = 16000;
const VOICE_TAIL_MS = 300;          // a click comes while the last word still sounds
const VOICE_END_MS = 5000;          // the service answers the end of the sound within this
const VOICE_OPEN_MS = 15000;        // the key (the gateway waits 10 s for it) and the connection
const VOICE_MAX_MS = 600000;        // until the key says its own limit
const VOICE_TOLD_MS = 6000;         // a notice without words closes by itself
const VOICE_LANGUAGES = ['sk', 'en'];
const VOICE_GENERAL = [
  { key: 'domain', value: 'Software development' },
  { key: 'topic', value: 'Slovak instructions to a coding assistant, mixed with English technical terms and project names' },
];
const VOICE_TERMS = ['airuleset', 'webterm', 'Claude', 'autopilot', 'goal', 'prompt', 'commit', 'push',
  'pull request', 'merge', 'branch', 'deploy', 'release', 'staging', 'production', 'ticket', 'issue',
  'tiket', 'pätička', 'GitHub', 'GitHub Actions', 'runner', 'CI', 'E2E', 'Playwright', 'Docker', 'Rust',
  'Python', 'Odoo', 'OBS', 'NDI', 'Dante', 'Ableton', 'Resolume', 'Companion', 'MikroTik', 'Cloudflare',
  'Discord', 'OpenRouter', 'Soniox', 'Tailscale', 'peer', 'fleet', 'rig', 'strih', 'stream', 'SNV', 'PP',
  'dev1', 'dev2', 'subdev', 'gatekeeper'];
const VOICE_WORKLET = `class VoicePcm extends AudioWorkletProcessor {
  constructor() { super(); this.buf = new Int16Array(1600); this.n = 0; }
  process(inputs) {
    const c = inputs[0][0];
    if (c) for (let i = 0; i < c.length; i++) {
      this.buf[this.n++] = Math.max(-1, Math.min(1, c[i])) * 32767;
      if (this.n === this.buf.length) {
        this.port.postMessage(this.buf.slice(0));
        this.n = 0;
      }
    }
    return true;
  }
}
registerProcessor('voice-pcm', VoicePcm);`;
const VOICE_PROMPT_ROWS = 5;        // up to the top of Claude's prompt line: two footer lines, a rule and tmux's line are under it
const VOICE_WHY = {
  NotAllowedError: 'Prehliadač nemá povolený mikrofón pre túto stránku.',
  NotFoundError: 'Nenašiel som žiadny mikrofón.',
  NotReadableError: 'Mikrofón práve používa iný program.',
  mic: 'Mikrofón sa nepodarilo zapnúť.',
  limit: 'Priveľa diktovaní za sebou, skús to o pár minút.',
  key: 'Prepis reči je teraz nedostupný.',
  stream: 'Spojenie s prepisom sa prerušilo.',
  long: 'Dlhšie počúvať naraz neviem, text je tu.',
  silence: 'Nezachytil som žiadne slová.',
  offline: 'Okno nie je pripojené, text ostáva tu.',
};
(function () {
  const frames = document.getElementById('frames'), keys = document.getElementById('keybar');
  const strip = document.getElementById('voice');
  const words = document.getElementById('voicewords'), to = document.getElementById('voiceto');
  const meter = document.querySelector('#voicemeter i');
  const mic = document.createElement('button');
  mic.id = 'mic';
  mic.type = 'button';
  mic.title = 'Nadiktovať (Ctrl+medzerník)';
  mic.setAttribute('aria-label', 'Nadiktovať');
  mic.innerHTML = '<svg viewBox="0 0 16 16"><path d="M8 10.5a2.5 2.5 0 0 0 2.5-2.5V3.5a2.5 2.5 0 0 0-5 0V8A2.5 2.5 0 0 0 8 10.5zM12.5 8a.7.7 0 0 0-1.4 0 3.1 3.1 0 0 1-6.2 0 .7.7 0 0 0-1.4 0 4.5 4.5 0 0 0 3.8 4.4v1.4H5.6a.6.6 0 0 0 0 1.2h4.8a.6.6 0 0 0 0-1.2H8.7v-1.4A4.5 4.5 0 0 0 12.5 8z"/></svg>';
  mic.style.setProperty('--at', 100 * VOICE_PROMPT_ROWS / CFG.term_rows + '%');
  const touch = keys && window.matchMedia && window.matchMedia(KEYBAR_MEDIA);
  function place() { (touch && touch.matches ? keys : frames).appendChild(mic); frames.appendChild(strip); }
  if (touch) touch.addEventListener('change', place);           // a mouse at a tablet takes the key bar away
  place();

  // One dictation: {sure, maybe, queue, ws, open, stream, ctx, ending, how, to, line, timer, limit}.
  // `box` is the phone's page when it was started there: no strip, the words stand in its box.
  // `how` is set by the press that ends it. `to` is the window the words belong to from then
  // on, or from the moment they had to wait: Enter and Esc of the others stay their own.
  // Everything late (a permission, a key, an answer) checks that it is still `run`.
  let run = null;

  function draw() {
    if (run.box) { run.box.words(text(run)); return; }
    words.textContent = run.sure;
    if (run.maybe) {
      const soft = document.createElement('span');
      soft.className = 'soft';
      soft.textContent = run.maybe;
      words.appendChild(soft);
    }
    words.scrollTop = words.scrollHeight;
  }
  function name(i) { return CFG.sessions[i] ? CFG.sessions[i].alias : ''; }
  function label(r) {                          // first the window the next words go to
    if (r.box) { r.box.line(r.line); return; }
    const waits = r.ended && !r.how && text(r) && r.to !== current;
    to.textContent = waits ? name(current) + ' · text z okna ' + name(r.to)
      : name(r.to === undefined ? current : r.to) + ' · ' + r.line;
  }
  function tell(r, line) { r.line = line; label(r); }
  function level(r, x) { if (r.box) r.box.level(x); else meter.style.transform = 'scaleY(' + x + ')'; }
  function micOff(r) {
    clearTimeout(r.limit);
    if (r.stream) r.stream.getTracks().forEach((t) => t.stop());
    if (r.ctx && r.ctx.state !== 'closed') r.ctx.close();
    r.stream = r.ctx = null;
    level(r, 0);
    mic.classList.remove('on');
  }
  function wsOff(r) {
    const ws = r.ws;
    r.ws = null;
    r.open = false;
    if (ws) { ws.onopen = ws.onclose = ws.onmessage = ws.onerror = null; ws.close(); }
  }
  function close(r, why) {
    clearTimeout(r.timer);
    micOff(r);
    wsOff(r);
    if (run !== r) return;
    run = null;
    strip.classList.remove('on');
    if (r.box) r.box.end(why);
  }
  // The words stay on the page and wait for a new press; a notice without words goes away.
  function hold(r, why) {
    if (run !== r) return;
    if (r.box) { close(r, VOICE_WHY[why] || VOICE_WHY.stream); return; }      // the words are in the box already
    clearTimeout(r.timer);
    micOff(r);
    wsOff(r);
    r.ended = true;
    r.how = null;
    if (r.to === undefined) r.to = current;
    tell(r, VOICE_WHY[why] || VOICE_WHY.stream);
    if (!text(r)) r.timer = setTimeout(() => close(r), VOICE_TOLD_MS);
  }
  // No control character of an answer may reach a terminal.
  function text(r) { return (r.sure + r.maybe).replace(/[\s\x00-\x1f\x7f-\x9f]+/g, ' ').trim(); }

  function deliver(r) {
    const said = text(r), send = r.how === 'send', i = r.to;
    if (!said) { hold(r, r.heard ? 'silence' : 'stream'); return; }
    if (r.how === 'keep') { hold(r, 'long'); return; }
    if (r.box) { close(r); if (send) r.box.send(); return; }
    const f = made[i], term = f && f.contentWindow && f.contentWindow.term;
    if (!term || wtDead(f, i)) {
      hold(r, 'offline');
      reviveTerminal(f, i);
      return;
    }
    term.paste(said + (send ? '' : ' '));
    if (send) keybarSend(term, '\r');
    close(r);
    if (i === current) focusTerminal(f, i);
  }
  function end(r) {                            // an empty text frame ends the stream
    r.ws.send('');
    clearTimeout(r.timer);
    r.timer = setTimeout(() => hold(r, 'stream'), VOICE_END_MS);
  }
  function finish(how) {                       // 'put' | 'send' | 'keep' (the longest speech is over)
    const r = run;
    if (!r) return;
    if (r.how) {                               // a second press while the last words come
      if (r.how === 'keep') { r.to = current; label(r); }        // the time was up, this is the first press
      if (how === 'send' || r.how === 'keep') r.how = how;
      return;
    }
    if (r.ended ? !text(r) : !r.rate) { drop(); return; }       // nothing was heard
    r.how = how;
    r.to = current;
    if (r.ended) { deliver(r); return; }
    clearTimeout(r.limit);
    tell(r, 'dopisujem…');
    r.timer = setTimeout(() => {
      micOff(r);
      r.ending = true;
      if (r.open) end(r); else r.timer = setTimeout(() => hold(r, 'stream'), VOICE_OPEN_MS);
    }, VOICE_TAIL_MS);
  }
  function limit(r, ms) {
    clearTimeout(r.limit);
    if (!r.how && !r.ended) r.limit = setTimeout(() => finish('keep'), ms);
  }
  function frame(r, pcm) {
    if (run !== r || r.ended) return;
    let peak = 0;
    for (let i = 0; i < pcm.length; i += 8) peak = Math.max(peak, Math.abs(pcm[i]));
    level(r, Math.min(1, Math.sqrt(peak / 32767) * 1.2).toFixed(2));
    if (r.open) r.ws.send(pcm.buffer); else r.queue.push(pcm.buffer);
  }
  function answer(r, msg) {
    if (run !== r) return;
    const d = JSON.parse(msg.data);
    if (d.error_code) { hold(r, 'stream'); return; }
    r.maybe = '';
    (d.tokens || []).forEach((t) => {
      if (/^<\w+>$/.test(t.text)) return;      // the service's own marks
      if (t.is_final) r.sure += t.text; else r.maybe += t.text;
    });
    draw();
    if (d.finished) {
      clearTimeout(r.timer);
      wsOff(r);
      if (r.how) { r.ended = true; deliver(r); } else hold(r, 'stream');
    }
  }
  async function connect(r) {
    let k = null, why = 'key';
    try {
      const a = await fetch('/voice-key', { method: 'POST', cache: 'no-store',
        headers: { 'Content-Type': 'application/json' }, body: '{}' });
      if (a.ok) k = await a.json(); else if (a.status === 429) why = 'limit';
    } catch (e) { /* offline: told below */ }
    if (run !== r || r.ended) return;          // the microphone was refused meanwhile
    if (!k) { hold(r, why); return; }
    limit(r, k.max_s * 1000 - (Date.now() - r.at));
    const ws = r.ws = new WebSocket(k.url, ['soniox-api-key', k.key]);
    ws.binaryType = 'arraybuffer';
    ws.onmessage = (m) => answer(r, m);
    ws.onclose = ws.onerror = () => {
      if (run === r) hold(r, 'stream');
    };
    ws.onopen = () => {
      if (run !== r) return;
      r.start = () => {
        if (r.open || !r.rate) return;         // needs the microphone's rate first
        const own = CFG.sessions.map((s) => s.alias);
        ws.send(JSON.stringify({ model: k.model, audio_format: 'pcm_s16le', sample_rate: r.rate,
          num_channels: 1, language_hints: VOICE_LANGUAGES,
          context: { general: VOICE_GENERAL, terms: Array.from(new Set(own.concat(VOICE_TERMS))) } }));
        r.queue.forEach((b) => ws.send(b));
        r.queue = [];
        r.open = r.heard = true;
        if (r.ending) end(r);
      };
      r.start();
    };
  }
  // Closed, or the key failed, while the microphone was still starting: off with it.
  function over(r) {
    if (run === r && !r.ended) return false;
    micOff(r);
    return true;
  }
  async function listen(r) {
    try {
      r.ctx = new AudioContext({ sampleRate: VOICE_RATE });     // inside the tap: an iPhone starts it only there
      r.stream = await navigator.mediaDevices.getUserMedia({ audio: {
        channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
      if (over(r)) return;
      let src;
      try { src = r.ctx.createMediaStreamSource(r.stream); } catch (e) {   // Firefox: only the device's rate
        r.ctx.close();
        r.ctx = new AudioContext();
        src = r.ctx.createMediaStreamSource(r.stream);
      }
      const ctx = r.ctx;
      const url = URL.createObjectURL(new Blob([VOICE_WORKLET], { type: 'text/javascript' }));
      try { await ctx.audioWorklet.addModule(url); } finally { URL.revokeObjectURL(url); }
      if (over(r)) return;
      const node = new AudioWorkletNode(ctx, 'voice-pcm');
      node.port.onmessage = (m) => frame(r, m.data);
      src.connect(node).connect(ctx.destination);       // it gives silence; a loose end may not be run
      if (ctx.state === 'suspended') await ctx.resume();
      r.rate = ctx.sampleRate;
      if (over(r)) return;
      mic.classList.add('on');
      if (!r.how) tell(r, 'počúvam');
      if (r.start) r.start();
    } catch (e) { if (!over(r)) hold(r, VOICE_WHY[e.name] ? e.name : 'mic'); }    // a closed run throws too
  }
  function start() {
    const r = run = { sure: '', maybe: '', queue: [], ws: null, open: false, how: null, at: Date.now(),
      box: window.wtPhoneOn ? window.wtPhoneVoice : null };
    wtUse(touch && touch.matches ? 'mic' : 'pc-mic');
    if (r.box) r.box.begin(); else { strip.classList.add('on'); draw(); }
    tell(r, 'zapínam mikrofón…');
    limit(r, VOICE_MAX_MS);
    listen(r);
    connect(r);
  }
  function drop() {
    if (!run) return;
    if (run.box) run.box.words('');
    close(run);
    if (!window.wtPhoneOn) focusTerminal(made[current], current);
  }
  function toggle() { if (run) finish('put'); else start(); }
  window.wtVoiceTab = () => {                  // another window was opened; the phone's words stay with their own
    if (run && run.box) close(run); else if (run) label(run);
  };
  window.wtVoice = {                           // the phone's buttons; `leave`: the words stay in the box as they are
    on: () => !!(run && run.box), sending: () => !!(run && run.box && run.how === 'send'),
    start: start, finish: finish, drop: drop, leave: () => { if (run && run.box) close(run); },
  };

  // Called first by the page's key handler, in the page and inside every terminal.
  window.wtVoiceKey = (e) => {
    if (!e.isTrusted) return false;            // the page's own Enter, which reconnects a window
    const plain = !e.altKey && !e.shiftKey && !e.metaKey;
    const mine = run && plain && !e.ctrlKey && (run.to === undefined || run.to === current);
    const button = e.target.closest && e.target.closest('button');
    let act = null;
    if (e.code === 'Space' && e.ctrlKey && plain) act = toggle;
    else if (mine && e.key === 'Enter' && !button && (!run.ended || text(run))) act = () => finish('send');
    else if (mine && e.key === 'Escape') act = drop;
    if (!act) return false;
    e.preventDefault();
    e.stopPropagation();
    if (!e.repeat) act();
    return true;
  };
  // A tap must not take the focus (and the phone's keyboard) from the terminal.
  [mic, strip].forEach((el) => el.addEventListener('mousedown', (e) => {
    if (e.target.closest('button')) e.preventDefault();
  }));
  mic.addEventListener('click', toggle);
  document.getElementById('voicesend').addEventListener('click', () => finish('send'));
  document.getElementById('voiceput').addEventListener('click', () => finish('put'));
  document.getElementById('voicedrop').addEventListener('click', drop);
  window.addEventListener('pagehide', () => { if (run) close(run); });
})();
</script>"""
