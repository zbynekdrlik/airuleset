"""airuleset webterm: a spoken prompt (#1627, owner 29.12.2026).

A microphone button in the tab bar (also `Ctrl+Space`) opens a strip under the
terminal. The page streams the microphone to Soniox and shows the words as they
come. "Vložiť" (or `Ctrl+Space` again) puts them into the open window's prompt,
unsent, so they can be corrected; "Odoslať" (or Enter) also presses Enter; "Zrušiť"
(or Esc) drops them. In the phone's text view they go into its box.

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
#mic { flex: 0 0 auto; display: flex; align-items: center; justify-content: center;
  width: 34px; height: 28px; margin-left: 4px; padding: 0; border: 1px solid #2b2b2b;
  border-radius: 6px; background: #1b1b1b; color: #9a9a9a; cursor: pointer; }
#mic:hover { background: #262626; color: #F2F2F2; }
#mic.on { color: #E74856; border-color: #E74856; }
#mic svg { width: 16px; height: 16px; fill: currentColor; }
#voice { display: none; }
#voice.on { display: flex; position: absolute; left: 0; right: 0; bottom: 0; z-index: 3;
  align-items: flex-end; gap: 10px; padding: 10px 12px; background: #1b1b1b;
  border-top: 1px solid #3f3f3f; color: #F2F2F2; font: 15px/1.4 system-ui, sans-serif; }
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
const VOICE_TOLD_MS = 6000;         // a trouble without words closes by itself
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
const VOICE_WHY = {
  NotAllowedError: 'Prehliadač nemá povolený mikrofón pre túto stránku.',
  NotFoundError: 'Nenašiel som žiadny mikrofón.',
  NotReadableError: 'Mikrofón práve používa iný program.',
  mic: 'Mikrofón sa nepodarilo zapnúť.',
  limit: 'Priveľa diktovaní za sebou, skús to o pár minút.',
  key: 'Prepis reči je teraz nedostupný.',
  stream: 'Spojenie s prepisom sa prerušilo.',
  silence: 'Nezachytil som žiadne slová.',
  offline: 'Okno nie je pripojené, text ostáva tu.',
};
(function () {
  const frames = document.getElementById('frames'), bar = document.getElementById('tabbar');
  const strip = document.getElementById('voice');
  const words = document.getElementById('voicewords'), to = document.getElementById('voiceto');
  const meter = document.querySelector('#voicemeter i');
  frames.appendChild(strip);
  const mic = document.createElement('button');
  mic.id = 'mic';
  mic.type = 'button';
  mic.title = 'Nadiktovať (Ctrl+medzerník)';
  mic.setAttribute('aria-label', 'Nadiktovať');
  mic.innerHTML = '<svg viewBox="0 0 16 16"><path d="M8 10.5a2.5 2.5 0 0 0 2.5-2.5V3.5a2.5 2.5 0 0 0-5 0V8A2.5 2.5 0 0 0 8 10.5zM12.5 8a.7.7 0 0 0-1.4 0 3.1 3.1 0 0 1-6.2 0 .7.7 0 0 0-1.4 0 4.5 4.5 0 0 0 3.8 4.4v1.4H5.6a.6.6 0 0 0 0 1.2h4.8a.6.6 0 0 0 0-1.2H8.7v-1.4A4.5 4.5 0 0 0 12.5 8z"/></svg>';
  bar.appendChild(mic);

  // One dictation: {sure, maybe, queue, ws, open, stream, ctx, ending, how, timer}.
  // Everything late (a permission, a key, an answer) checks that it is still `run`.
  let run = null;

  function name() { const s = CFG.sessions[current]; return s ? s.alias : ''; }
  function draw() {
    words.textContent = run.sure;
    if (run.maybe) {
      const soft = document.createElement('span');
      soft.className = 'soft';
      soft.textContent = run.maybe;
      words.appendChild(soft);
    }
    words.scrollTop = words.scrollHeight;
  }
  function tell(text) { to.textContent = (name() ? name() + ' · ' : '') + text; }
  function micOff(r) {
    if (r.stream) r.stream.getTracks().forEach((t) => t.stop());
    if (r.ctx && r.ctx.state !== 'closed') r.ctx.close();
    r.stream = r.ctx = null;
    meter.style.transform = 'scaleY(0)';
    mic.classList.remove('on');
  }
  function wsOff(r) {
    const ws = r.ws;
    r.ws = null;
    r.open = false;
    if (ws) { ws.onopen = ws.onclose = ws.onmessage = ws.onerror = null; ws.close(); }
  }
  function close(r) {
    clearTimeout(r.timer);
    micOff(r);
    wsOff(r);
    if (run === r) { run = null; strip.classList.remove('on'); }
  }
  // Trouble: what was understood stays on the page and can still be put in.
  function trouble(r, why) {
    if (run !== r) return;
    clearTimeout(r.timer);
    micOff(r);
    wsOff(r);
    r.ended = true;
    r.how = null;
    tell(VOICE_WHY[why] || VOICE_WHY.stream);
    if (!text(r)) r.timer = setTimeout(() => close(r), VOICE_TOLD_MS);
  }
  function text(r) { return (r.sure + r.maybe).replace(/\s+/g, ' ').trim(); }

  function deliver(r) {
    const said = text(r), send = r.how === 'send';
    if (!said) { trouble(r, r.heard ? 'silence' : 'stream'); return; }
    if (window.wtPhoneOn) {
      const box = document.getElementById('phonebox');
      box.value += (box.value && !/\s$/.test(box.value) ? ' ' : '') + said;
      close(r);
      if (send) document.getElementById('phonesend').click();
      return;
    }
    const f = made[current], term = f && f.contentWindow && f.contentWindow.term;
    const tab = document.querySelector('.tab[data-idx="' + current + '"]');
    if (!term || (tab && tab.classList.contains('wt-offline'))) {   // ttyd drops input on a closed socket
      trouble(r, 'offline');
      reviveTerminal(f, current);
      return;
    }
    term.paste(said + (send ? '' : ' '));
    if (send) keybarSend(term, '\r');
    close(r);
    focusTerminal(f, current);
  }
  function finish(how) {                       // 'put' | 'send'
    const r = run;
    if (!r || r.how) return;
    r.how = how;
    if (r.ended) { deliver(r); return; }       // the service is done or gone: use what is there
    tell('dopisujem…');
    r.timer = setTimeout(() => {
      if (run !== r) return;
      micOff(r);
      r.ending = true;
      if (r.open) r.ws.send('');               // an empty text frame ends the stream
      r.timer = setTimeout(() => { if (run === r) deliver(r); }, VOICE_END_MS);
    }, VOICE_TAIL_MS);
  }
  function frame(r, pcm) {
    if (run !== r || r.ended) return;
    let peak = 0;
    for (let i = 0; i < pcm.length; i += 8) peak = Math.max(peak, Math.abs(pcm[i]));
    meter.style.transform = 'scaleY(' + Math.min(1, Math.sqrt(peak / 32767) * 1.2).toFixed(2) + ')';
    if (r.open) r.ws.send(pcm.buffer); else r.queue.push(pcm.buffer);
  }
  function answer(r, msg) {
    if (run !== r) return;
    const d = JSON.parse(msg.data);
    if (d.error_code) { trouble(r, 'stream'); return; }
    r.maybe = '';
    (d.tokens || []).forEach((t) => {
      if (/^<\w+>$/.test(t.text)) return;      // the service's own marks
      if (t.is_final) r.sure += t.text; else r.maybe += t.text;
    });
    draw();
    if (d.finished) {
      r.ended = true;
      wsOff(r);
      if (r.how) deliver(r); else trouble(r, 'stream');       // the longest allowed speech is over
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
    if (!k) { trouble(r, why); return; }
    const ws = r.ws = new WebSocket(k.url, ['soniox-api-key', k.key]);
    ws.binaryType = 'arraybuffer';
    ws.onmessage = (m) => answer(r, m);
    ws.onclose = ws.onerror = () => {
      if (run !== r) return;
      wsOff(r);
      if (r.how) { r.ended = true; deliver(r); } else trouble(r, 'stream');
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
        if (r.ending) ws.send('');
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
      tell('počúvam');
      if (r.start) r.start();
    } catch (e) { if (!over(r)) trouble(r, VOICE_WHY[e.name] ? e.name : 'mic'); }    // a closed run throws too
  }
  function start() {
    const r = run = { sure: '', maybe: '', queue: [], ws: null, open: false, how: null };
    strip.classList.add('on');
    draw();
    tell('zapínam mikrofón…');
    listen(r);
    connect(r);
  }
  function drop() {
    if (!run) return;
    close(run);
    if (!window.wtPhoneOn) focusTerminal(made[current], current);
  }
  function toggle() { if (!run) start(); else if (run.ended && !text(run)) drop(); else finish('put'); }

  // Called first by the page's key handler, in the page and inside every terminal.
  window.wtVoiceKey = (e) => {
    const plain = !e.altKey && !e.shiftKey && !e.metaKey;
    let act = null;
    if (e.code === 'Space' && e.ctrlKey && plain) act = toggle;
    else if (run && plain && !e.ctrlKey && e.key === 'Enter' && (!run.ended || text(run))) act = () => finish('send');
    else if (run && plain && !e.ctrlKey && e.key === 'Escape') act = drop;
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
