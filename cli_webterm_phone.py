"""airuleset webterm: the page a phone gets (#1287, #1659; mockup `webterm-phone-v2`).

The tabs, the key bar and a terminal of 176 columns are of no use under a thumb. On a
touch-only device the page is the conversation of one project instead:

* the head: the project (opens the list, those that wait for the owner first) and the
  next one that waits;
* the conversation in the terminal's letters (`cli_webterm_phone_draw`): the messages
  of the session's transcript (`/phone-history`). Claude's screen (`/phone-read`) gives
  the state line; it is drawn itself only when it is no prompt: a dialog, a shell;
* the options of an open question, or of a dialog, as buttons;
* one row: the menu (Stop while Claude works), a box that grows, and one button, the
  microphone, which sends when there is text. The dictation writes into the box.

The whole terminal is in the menu; its key bar is the old one, for a dialog's arrows.
Everything goes in through the tab's own xterm, so no write path is added: `term.paste`
for a text, the typed path of the key bar for a key. Nothing typed for one project can
reach another: each keeps its own unsent text.

Text is set through `textContent`, never markup: pane and transcript are untrusted.

PURE CONSTANT LEAF, the `cli_webterm_keybar` contract: no imports, no defs. Rendered
behind the key bar's script and `cli_webterm_phone_draw`. Live only with `CFG.phone_read`.
"""

PHONE_CSS = """/* #1659: the phone's page. Off until the script finds a touch-only device on a
   gateway with /phone-read (body.wt-phone); body.wt-term shows the whole terminal. */
#phone, #phonehead, #phonelist { display: none; }
body.wt-phone { position: relative; touch-action: pan-x pan-y; }
body.wt-phone #tabbar, body.wt-phone:not(.wt-term) #keybar { display: none; }
body.wt-phone button { -webkit-tap-highlight-color: transparent; touch-action: manipulation; }
body.wt-phone #phonehead { display: flex; flex: 0 0 auto; align-items: center; gap: 8px; height: 48px;
  padding: 0 6px 0 4px; border-bottom: 1px solid #2b2b2b; font: 15px/1.4 system-ui, sans-serif; }
#phonehead button { border: 0; background: none; color: #F2F2F2; font: inherit; }
#phoneproj { display: flex; align-items: center; gap: 8px; min-width: 0; height: 48px; padding: 0 10px; }
#phoneproj span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 17px; font-weight: 600; }
#phoneproj i { flex: 0 0 auto; width: 0; height: 0; margin-top: 5px; border: 5px solid transparent; border-top-color: #8a8a8a; }
#phonehead #phonenext { flex: 0 0 auto; margin-left: auto; height: 36px; padding: 0 12px; border: 1px solid #5c2a30;
  border-radius: 18px; color: #ff8f99; font-size: 14px; white-space: nowrap; }
#phonenext:empty { display: none; }
body.wt-phone:not(.wt-term) #phone { display: flex; flex-direction: column; position: absolute; inset: 0;
  z-index: 1; background: #0C0C0C; color: #CCCCCC; font: 15px/1.4 system-ui, sans-serif; }
#phonelog { flex: 1 1 0; min-height: 0; margin: 0; padding: 12px 12px 6px; overflow-y: auto;
  font: 14px/1.45 "Cascadia Mono", Consolas, "DejaVu Sans Mono", Menlo, monospace;
  color: #CCCCCC; background: #0C0C0C; white-space: pre-wrap; overflow-wrap: anywhere;
  overscroll-behavior: contain; -webkit-overflow-scrolling: touch; user-select: text; -webkit-user-select: text; }
#phonedownat { position: relative; flex: 0 0 0; }
#phonedown { display: none; position: absolute; right: 12px; bottom: 8px; height: 40px;
  padding: 0 14px; border: 1px solid #3f3f3f; border-radius: 20px; background: #333333;
  color: #F2F2F2; font-size: 14px; }
#phonedown.on { display: block; }
#phoneans { flex: 0 0 auto; display: flex; flex-direction: column; gap: 6px; max-height: 45%; overflow-y: auto; padding: 6px 8px 2px; }
#phoneans:empty { display: none; }
#phoneans div { padding: 2px 4px; color: #F2F2F2; }
#phoneans button { flex: 0 0 auto; display: flex; align-items: center; gap: 10px; min-height: 44px; padding: 8px 12px;
  border: 1px solid #3f3f3f; border-radius: 10px; background: #1b1b1b; color: #F2F2F2; font: inherit; text-align: left; }
#phoneans button span { color: #8a8a8a; }
#phonestate { flex: 0 0 auto; padding: 4px 14px; color: #E74856; font-size: 13px; }
#phonestate:empty { display: none; }
#phonestat { flex: 0 0 auto; display: flex; gap: 14px; min-height: 26px; padding: 3px 14px 5px; color: #8a8a8a;
  font-size: 12.5px; overflow: hidden; white-space: nowrap; }
#phonestat span { white-space: pre; }
#phonestat button { padding: 0; border: 0; background: none; color: #d7a65f; font: inherit; }
#phonestat :empty { display: none; }
#phonestat em { overflow: hidden; text-overflow: ellipsis; font-style: normal; color: #CCCCCC; }
#phonebar, #phonefind { flex: 0 0 auto; display: flex; align-items: flex-end; gap: 6px;
  padding: 6px 8px calc(8px + env(safe-area-inset-bottom)); }
#phoneboxw { flex: 1 1 auto; min-width: 0; display: flex; align-items: flex-end; border: 1px solid #3f3f3f;
  border-radius: 22px; background: #1b1b1b; }
#phonebox { flex: 1 1 auto; min-width: 0; height: 46px; max-height: 190px; padding: 12px 14px 10px; border: 0; outline: 0;
  resize: none; background: none; color: #F2F2F2; font: 16px/1.4 system-ui, sans-serif; }
#phonebox::placeholder, #phoneq::placeholder { color: #6e6e6e; }
#phonelev { display: none; flex: 0 0 4px; height: 24px; margin: 0 0 11px 12px; border-radius: 2px; background: #2b2b2b; overflow: hidden; }
#phonelev i { display: block; width: 100%; height: 100%; background: #E74856; transform: scaleY(0); transform-origin: bottom; }
#phonebar.rec #phoneboxw { border-color: #E74856; }
#phonebar.rec #phonelev { display: block; }
.pb { flex: 0 0 auto; display: flex; align-items: center; justify-content: center; width: 48px; height: 48px; padding: 0;
  border: 1px solid #3f3f3f; border-radius: 24px; background: #1b1b1b; color: #F2F2F2; }
.pb svg { display: none; width: 22px; height: 22px; fill: currentColor; }
.pb[data-is="mic"] .mic, .pb[data-is="go"] .go, .pb[data-is="more"] .more, .pb[data-is="stop"] .stop,
.pb[data-is="x"] .x { display: block; }
.pb[data-is="go"] { border-color: #3B78FF; background: #3B78FF; color: #fff; }
#phonemore { width: 36px; border-color: transparent; background: none; color: #8a8a8a; }
#phonemore[data-is="stop"], #phonemore[data-is="x"] { color: #E74856; }
#phonemenu { position: absolute; left: 8px; bottom: 66px; z-index: 1; display: none; flex-direction: column; min-width: 210px;
  border: 1px solid #3f3f3f; border-radius: 14px; background: #202020; overflow: hidden; }
#phonemenu.on { display: flex; }
#phonemenu > * { display: flex; align-items: center; height: 48px; padding: 0 16px; border: 0; border-top: 1px solid #2c2c2c;
  background: none; color: #F2F2F2; font: 16px system-ui, sans-serif; text-decoration: none; }
#phonemenu > :first-child { border-top: 0; }
body.wt-phone.wt-list #phonelist { display: flex; flex-direction: column; position: absolute; inset: 0; z-index: 5;
  background: #0C0C0C; font: 17px/1.3 system-ui, sans-serif; }
#phonerows { flex: 1 1 auto; min-height: 0; overflow-y: auto; padding: 4px 0; overscroll-behavior: contain; }
#phonerows h3 { margin: 14px 16px 4px; color: #8a8a8a; font-size: 13px; font-weight: 500; }
#phonerows button { display: flex; align-items: center; width: 100%; min-height: 50px; padding: 0 16px; border: 0;
  background: none; color: #F2F2F2; font: inherit; text-align: left; }
#phonerows em { margin-left: auto; color: #ff8f99; font-size: 14px; font-style: normal; }
#phonefind { border-top: 1px solid #2b2b2b; }
#phoneq { flex: 1 1 auto; min-width: 0; height: 46px; padding: 0 16px; border: 1px solid #3f3f3f; border-radius: 23px;
  outline: 0; background: #1b1b1b; color: #F2F2F2; font: 16px system-ui, sans-serif; }
"""

# Raw string: the `\s`/`\n` escapes below must reach the browser as JS escapes.
PHONE_HTML = r"""<div id="phonehead"><button id="phoneproj" type="button"><span></span><i></i></button><button id="phonenext" type="button"></button></div>
<div id="phone">
<div id="phonelog" tabindex="0"><div id="phonehist"></div><div id="phonesaid"></div><pre id="phonescreen"></pre></div>
<div id="phonedownat"><button id="phonedown" type="button" aria-label="Nadol">&#8595;</button></div>
<div id="phoneans"></div>
<div id="phonestate"></div>
<div id="phonestat"><button type="button"></button><span></span><em></em></div>
<div id="phonebar">
<button id="phonemore" class="pb" type="button" data-is="more"><svg class="more" viewBox="0 0 24 24"><path d="M12 7a2 2 0 1 0 0-4 2 2 0 0 0 0 4zm0 7a2 2 0 1 0 0-4 2 2 0 0 0 0 4zm0 7a2 2 0 1 0 0-4 2 2 0 0 0 0 4z"/></svg><svg class="stop" viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="2"/></svg><svg class="x" viewBox="0 0 24 24"><path d="M18.3 7.1 16.9 5.7 12 10.6 7.1 5.7 5.7 7.1l4.9 4.9-4.9 4.9 1.4 1.4 4.9-4.9 4.9 4.9 1.4-1.4-4.9-4.9z"/></svg></button>
<div id="phoneboxw"><div id="phonelev"><i></i></div><textarea id="phonebox" rows="1" placeholder="Napíš…" aria-label="Správa"></textarea></div>
<button id="phoneact" class="pb" type="button" data-is="go"><svg class="mic" viewBox="0 0 24 24"><path d="M12 15a4 4 0 0 0 4-4V6a4 4 0 0 0-8 0v5a4 4 0 0 0 4 4zm7-4a1 1 0 0 0-2 0 5 5 0 0 1-10 0 1 1 0 0 0-2 0 7 7 0 0 0 6 6.9V20H8.5a1 1 0 0 0 0 2h7a1 1 0 0 0 0-2H13v-2.1A7 7 0 0 0 19 11z"/></svg><svg class="go" viewBox="0 0 24 24"><path d="M12 4l7 7-1.6 1.6-4.4-4.4V20h-2V8.2l-4.4 4.4L5 11z"/></svg></button>
</div>
<div id="phonemenu"><button type="button" data-m="stop">Zastaviť</button><button type="button" data-m="paste">Vložiť skopírované</button><button type="button" data-m="terminal">Celý terminál</button></div>
</div>
<div id="phonelist"><div id="phonerows"></div>
<div id="phonefind"><input id="phoneq" type="text" placeholder="Hľadať projekt" aria-label="Hľadať projekt" autocomplete="off" autocapitalize="none" spellcheck="false"><button id="phonelistx" class="pb" type="button" data-is="x" aria-label="Zavrieť"><svg class="x" viewBox="0 0 24 24"><path d="M18.3 7.1 16.9 5.7 12 10.6 7.1 5.7 5.7 7.1l4.9 4.9-4.9 4.9 1.4 1.4 4.9-4.9 4.9 4.9 1.4-1.4-4.9-4.9z"/></svg></button></div></div>
<script>
// #1287, #1659: see cli_webterm_phone.py.
const PHONE_POLL_MS = 1500;
const PHONE_HISTORY_MS = 5000;      // the gateway reads a transcript at most this often
const PHONE_SAID_MS = 12000;        // by then a message that Claude took stands in the transcript
const PHONE_TOLD_MS = 6000;
const PHONE_DONE_MS = 600000;       // an answered project is offered again only when its count was surely read anew
// ---- C: what Claude's screen says ----
// Claude's prompt stands between two rules and its footer under them. Without that frame
// (a dialog, a list, a shell) the screen is its own content and is shown whole.
function phoneScreen(lines) {
  const text = lines.map(phoneLineText), rule = (k) => /^\s*[─━]{24}/.test(text[k] || '');
  const out = { framed: false, top: lines.length, busy: false, took: '', counts: [], draft: '', choices: [] };
  let at = text.length - 1;
  while (at > 0 && !(/^[❯›]/.test(text[at]) && rule(at - 1))) at--;
  let end = at + 1;
  while (end < text.length && !rule(end)) end++;
  if (at < 1 || end >= text.length) { out.choices = phoneChoices(text); return out; }
  out.framed = true;
  out.top = at - 1;
  // what somebody left unsent in the prompt; Claude's own suggestion is dim
  out.draft = lines.slice(at, end).map((l) => l.filter((r) => !(r.s && r.s.d)).map((r) => r.t).join('')).join(' ')
    .replace(/^[❯›]/, '').replace(/[\s\u00a0]+/g, ' ').trim();
  const foot = text.slice(end + 1).join('\n');
  ['I', 'U', 'W'].forEach((k) => {
    const m = new RegExp('(?:^|[\\s·])' + k + ' (\\d+)').exec(foot);
    if (m) out.counts.push(k + ' ' + m[1]);
  });
  out.busy = /\besc to interrupt\b/.test(foot);
  for (let k = at - 2; out.busy && k >= 0 && k > at - 14; k--) {
    const m = /^[^\s\w●⎿❯›] \S.*…(?: \((\d[\dhms ]*))?/.exec(text[k]);
    if (m) { out.took = phoneTook(m[1] || ''); break; }
  }
  return out;
}
function phoneTook(t) {              // "48m 3s" -> "48 min"
  const h = /(\d+)h/.exec(t), m = /(\d+)m/.exec(t), s = /(\d+)s/.exec(t);
  return h ? h[1] + ' h' + (m ? ' ' + m[1] + ' min' : '') : m ? m[1] + ' min' : s ? s[1] + ' s' : '';
}
function phoneChoices(text) {        // the numbered lines of a dialog; its cursor tells it from a list
  let out = [], cursor = false;
  text.forEach((t) => {
    const m = /^\s*([❯›]?)\s*(\d)\. (\S.*)$/.exec(t);
    if (!m) return;
    if (m[2] === '1') { out = []; cursor = false; }
    if (+m[2] !== out.length + 1) return;
    out.push({ n: m[2], t: m[3].trim(), best: false });
    cursor = cursor || !!m[1];
  });
  return cursor && out.length > 1 ? out : [];
}
// The open question: the newest message with a ❓ line that the owner has not answered
// yet, with the list of options over that line. A newer question without options takes the buttons away, because
// a bare number would answer that one.
function phoneAsk(msgs) {
  const mark = /^[\s>*]*❓[\s*]*(?:NEEDS YOU|ASKED)?[\s*:]*/;
  let ask = null;
  for (let k = msgs.length - 1; k >= 0 && msgs[k].r !== 'u'; k--) {
    const lines = msgs[k].t.split('\n');
    let q = lines.length - 1;
    while (q >= 0 && !mark.test(lines[q])) q--;
    if (q < 0) continue;
    const said = lines[q].replace(mark, '').replace(/\*\*|`/g, '').trim();
    if (ask !== null && said !== ask) return null;
    ask = said;
    const list = [];
    for (let l = q - 1, other = 0; l >= 0 && (list.length || other < 3); l--) {
      const m = /^\s*(?:[•*-]|\d+[.)])\s+(.*)$/.exec(lines[l]);
      if (m) list.unshift(m[1]);
      else if (/^\S/.test(lines[l])) { if (list.length) break; other++; }   // a line of its own ends the list
    }
    if (list.length > 1 && list.length < 10) return { ask: ask, list: list.map((t, i) => phoneOption(t, i + 1)), far: k < msgs.length - 1 };
  }
  return null;
}
function phoneOption(line, n) {      // "**1 — Áno (odporúčam)** — čo sa stane" -> 1, "Áno"
  const best = /\(odporúčam[^)]*\)/i.test(line);
  let t = line.replace(/\*\*|`|\s*\(odporúčam[^)]*\)/gi, '').trim();
  const own = /^(\d)\s*[.):=–—-]+\s*/.exec(t);
  if (own) t = t.slice(own[0].length);
  t = t.split(/\s[—–]\s|[.:;]\s/)[0].trim();
  return { n: own ? own[1] : String(n), t: t, best: best };
}
function phoneMany(n, one, few, many) { return n === 1 ? one : n < 5 ? few : many; }
function phoneAtEnd(log) { return log.scrollHeight - log.scrollTop - log.clientHeight < 40; }
// ttyd drops what is typed into a closed socket. The page marks the tab only seconds later,
// so its notice counts too (#1627: also for a spoken prompt).
function wtDead(f, i) {
  const tab = document.querySelector('.tab[data-idx="' + i + '"]');
  if (tab && tab.classList.contains('wt-offline')) return true;
  const el = f.contentWindow.term.element;
  return !!el && Array.from(el.querySelectorAll('div')).some((n) => n.style.fontSize === 'xx-large' &&
    n.style.opacity !== '0' && /Reconnect(?!ed)|Connection Closed/.test(n.textContent));
}
function phoneToEnd(log) { log.scrollTop = log.scrollHeight; }
function phoneSelecting() {           // a redraw would drop the owner's selection
  const s = window.getSelection && window.getSelection();
  return !!(s && !s.isCollapsed);
}
// #1659: how often each control is used, by name only, so the next look at this page
// stands on numbers. Sent in a bundle; what does not arrive is kept for the next one.
let wtUsed = {};
function wtUse(name) { wtUsed[name] = (wtUsed[name] || 0) + 1; }
function wtUseSend() {
  const sent = wtUsed;
  if (!CFG.phone_read || !Object.keys(sent).length) return;
  wtUsed = {};
  fetch('/phone-use', { method: 'POST', keepalive: true, headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(sent) }).then((r) => { if (!r.ok) throw new Error(r.status); })
    .catch(() => { Object.keys(sent).forEach((k) => { wtUsed[k] = (wtUsed[k] || 0) + sent[k]; }); });
}
document.addEventListener('visibilitychange', () => { if (document.hidden) wtUseSend(); });
setInterval(wtUseSend, 60000);
// ---- D: the page ----
(function () {
  if (!CFG.phone_read || !document.getElementById('phone')) return;
  if (!(window.matchMedia && window.matchMedia(KEYBAR_MEDIA).matches)) return;
  const $ = (id) => document.getElementById(id);
  const log = $('phonelog'), hist = $('phonehist'), said = $('phonesaid'), screen = $('phonescreen');
  const down = $('phonedown'), answers = $('phoneans'), state = $('phonestate'), stat = $('phonestat');
  const bar = $('phonebar'), box = $('phonebox'), act = $('phoneact'), more = $('phonemore'), menu = $('phonemenu');
  const list = $('phonerows'), find = $('phoneq'), lev = document.querySelector('#phonelev i');
  // One project's page: what was read, the unsent text, what was sent and is not in the
  // transcript yet, and the question that was answered.
  const views = {}, done = {};
  let v = null, following = true, told = 0;

  function view(i) {
    return views[i] || (views[i] = { i: i, hist: phoneEl('div'), msgs: [], next: 0, histAt: 0, reading: false,
      raw: null, lines: [], see: phoneScreen([]), failed: false, drawn: null, draft: '', said: [], saidAt: 0, answered: null });
  }
  function terminal() {
    const f = made[current];
    return f && f.contentWindow && f.contentWindow.term;
  }
  function tell(line) {                        // a notice; the next one or the time takes it away
    clearTimeout(told);
    told = line ? setTimeout(() => tell(''), PHONE_TOLD_MS) : 0;
    state.textContent = line || (v && v.failed ? 'Text tohto okna sa nedá načítať.' : '');
  }
  function grow() {
    box.style.height = '';
    if (box.scrollHeight > box.clientHeight) box.style.height = Math.min(box.scrollHeight, 190) + 'px';
  }

  // ---- drawing ----
  function drawRow() {
    const rec = bar.classList.contains('rec');
    const go = rec || !!box.value.trim() || !window.wtVoice;
    act.dataset.is = go ? 'go' : 'mic';
    act.setAttribute('aria-label', go ? 'Poslať' : 'Nadiktovať');
    more.dataset.is = rec ? 'x' : v.see.busy ? 'stop' : 'more';
    more.setAttribute('aria-label', rec ? 'Zrušiť' : v.see.busy ? 'Zastaviť' : 'Viac');
  }
  function drawState() {                       // its elements stay: a new one would swallow a press
    const see = v.see, [work, counts, draft] = stat.children;
    work.textContent = see.busy ? 'pracuje' + (see.took ? ' ' + see.took : '') + ' ›' : '';
    counts.textContent = see.busy ? '' : see.counts.join('   ');
    draft.textContent = see.draft ? '› ' + see.draft : '';
  }
  function drawAnswers() {
    const ask = v.see.choices.length ? { ask: '', list: v.see.choices, key: true } : v.see.framed ? phoneAsk(v.msgs) : null;
    const key = ask ? JSON.stringify([ask.ask, ask.list, ask.far, v.i]) : '';
    const show = key && key !== v.answered;
    if (answers.dataset.key === (show ? key : '')) return;
    answers.dataset.key = show ? key : '';
    answers.textContent = '';
    if (!show) return;
    if (ask.far && ask.ask) answers.appendChild(phoneEl('div', '', ask.ask));
    ask.list.forEach((o) => {
      const b = phoneEl('button'), t = phoneEl('div', '', o.t);
      b.type = 'button';
      if (o.best) { t.appendChild(document.createTextNode(' ')); t.appendChild(phoneEl('span', '', 'odporúčam')); }
      b.append(phoneEl('b', '', o.n), t);
      b.addEventListener('click', () => {
        if (!ask.key && /^iné(?:\s|$)/i.test(o.t)) { box.focus(); return; }
        wtUse(ask.key ? 'choice' : 'option');
        if (!(ask.key ? press(o.n) : say(o.n))) return;
        v.answered = key;
        drawAnswers();
      });
      answers.appendChild(b);
    });
  }
  function draw() {
    if (!v) return;
    const see = v.see;
    if (v.said.length && see.framed && !see.busy && Date.now() - v.saidAt > PHONE_SAID_MS) { v.said = []; drawSaid(); }
    // the whole screen without a frame; over the frame only where no transcript is read
    const upTo = !see.framed ? v.lines.length : v.msgs.length ? 0 : see.top;
    const key = upTo ? upTo + v.raw : '';
    if (v.drawn !== key && !phoneSelecting()) {
      phoneRender(phoneTidy(v.lines.slice(0, upTo).map((l) => l.map((r) => ({ t: r.t, s: r.s })))), screen);
      v.drawn = key;
    }
    drawAnswers();
    drawState();
    drawRow();
    if (!told) tell('');
    if (following) phoneToEnd(log);
    down.classList.toggle('on', !phoneAtEnd(log));
  }
  function drawSaid() {
    said.textContent = '';
    v.said.forEach((t) => said.appendChild(phoneMsg({ r: 'u', t: t })));
  }

  // ---- reading ----
  // Claude runs fullscreen, so its pane holds one screen: the conversation comes from the
  // session's transcript, appended in order, never drawn again.
  async function readHistory(p, s) {
    if (Date.now() - p.histAt < PHONE_HISTORY_MS) return;
    p.histAt = Date.now();
    let d = { ok: false };
    try {
      const r = await fetch('/phone-history?id=' + encodeURIComponent(s.id) + '&since=' + p.next,
                            { cache: 'no-store', signal: AbortSignal.timeout(20000) });
      if (r.ok) d = await r.json();
    } catch (e) { /* the next history tick retries */ }
    if (!d.ok) return;
    if (d.first > p.next) { p.hist.textContent = ''; p.msgs = []; p.next = d.first; }
    d.msgs.forEach((m) => {
      p.hist.appendChild(phoneMsg(m));
      p.msgs.push(m);
      if (m.r === 'u') { p.said.shift(); p.answered = null; }
    });
    p.next += d.msgs.length;
    if (p === v && d.msgs.length) { drawSaid(); draw(); }
  }
  async function refresh() {
    const i = current, s = CFG.sessions[i];
    if (!s || !window.wtPhoneOn || document.hidden) return;
    if (!v || v.i !== i) open(i);
    const p = v;
    readHistory(p, s);
    if (p.reading) return;                     // a slow read is waited for, never overtaken
    p.reading = true;
    let d = { ok: false };
    try {
      const r = await fetch('/phone-read?id=' + encodeURIComponent(s.id),
                            { cache: 'no-store', signal: AbortSignal.timeout(20000) });
      if (r.ok) d = await r.json();
    } catch (e) { /* offline or timed out: told below, the next tick retries */ }
    p.reading = false;
    p.failed = !d.ok;
    if (d.ok && d.text !== p.raw) {
      p.raw = d.text;
      p.lines = phoneAnsiLines(d.text);
      p.see = phoneScreen(p.lines);
    }
    if (p === v) draw();
  }

  // ---- one project ----
  function open(i) {                           // never another project's text over this box
    if (v) v.draft = box.value;
    v = view(i);
    v.drawn = null;
    following = true;
    hist.replaceChildren(v.hist);
    screen.textContent = '';
    box.value = v.draft;
    menu.classList.remove('on');
    if (window.getSelection) window.getSelection().removeAllRanges();
    drawSaid();
    grow();
    tell('');
    head();
    draw();
  }
  function go(i) {
    document.body.classList.remove('wt-list');
    find.blur();
    activate(i);
  }
  function press(key) {                        // one key, as typed; false: the window is not connected
    const f = made[current], term = terminal();
    if (!term || wtDead(f, current)) {
      tell('Okno nie je pripojené, text ostáva tu.');
      reviveTerminal(f, current);
      return false;
    }
    keybarSend(term, key);
    setTimeout(refresh, 300);
    return true;
  }
  function say(text) {
    const f = made[current], term = terminal();
    if (v.see.choices.length) { tell('Najprv vyber jednu z možností.'); return false; }   // Enter would pick one
    if (!term || wtDead(f, current)) return press('');
    term.paste(text);
    press('\r');
    v.said.push(text);
    v.saidAt = Date.now();
    v.histAt = 0;
    done[v.i] = Date.now();
    following = true;
    drawSaid();
    head();
    draw();
    return true;
  }
  function send() {
    if (!box.value.trim() || !say(box.value)) return;
    box.value = '';
    grow();
    drawRow();
  }

  // ---- which projects wait ----
  const name = (i) => tabName(CFG.sessions[i]);
  const byName = (a, b) => name(a).localeCompare(name(b), 'sk', { numeric: true, sensitivity: 'base' });
  function waits(i) {
    const n = (window.wtU || {})[CFG.sessions[i].id];
    return n > 0 && !(Date.now() - done[i] < PHONE_DONE_MS) ? n : 0;
  }
  function head() {
    const others = CFG.sessions.map((s, i) => i).filter((i) => i !== current && waits(i));
    const n = others.length, next = $('phonenext');
    $('phoneproj').firstChild.textContent = CFG.sessions[current] ? name(current) : '';
    next.textContent = n ? n + phoneMany(n, ' ďalší čaká ›', ' ďalšie čakajú ›', ' ďalších čaká ›') : '';
    if (document.body.classList.contains('wt-list')) rows();
  }
  function nextWaiting() {                     // round by name, so a repeated press visits them all
    const all = CFG.sessions.map((s, i) => i).filter((i) => i === current || waits(i)).sort(byName);
    return all[(all.indexOf(current) + 1) % all.length];
  }
  function rows() {
    const plain = (t) => t.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    const want = plain(find.value.trim());
    const all = CFG.sessions.map((s, i) => i).filter((i) => plain(name(i)).includes(want)).sort(byName);
    const key = JSON.stringify(all.map((i) => [i, waits(i)]));
    if (list.dataset.key === key) return;
    list.dataset.key = key;
    list.textContent = '';
    const group = (title, ids) => {
      if (ids.length) list.appendChild(phoneEl('h3', '', title));
      ids.forEach((i) => {
        const b = phoneEl('button', '', name(i)), n = waits(i);
        b.type = 'button';
        if (n) b.appendChild(phoneEl('em', '', n + phoneMany(n, ' otázka', ' otázky', ' otázok')));
        b.addEventListener('click', () => { wtUse('open'); go(i); });
        list.appendChild(b);
      });
    };
    group('Čakajú na teba', all.filter(waits));
    group('Ostatné', all.filter((i) => !waits(i)));
  }

  function setOn(on) {                         // false: the whole terminal with its keys
    window.wtPhoneOn = on;
    document.body.classList.toggle('wt-term', !on);
    menu.classList.remove('on');
    if (on) { following = true; refresh(); draw(); } else focusTerminal(made[current], current);
  }

  // The dictation writes into the box while the conversation is shown (cli_webterm_voice.py).
  let before = '';
  window.wtPhoneVoice = {
    begin() { before = box.value; tell(''); bar.classList.add('rec'); drawRow(); },
    words(t) {
      box.value = before + (before && t && !/\s$/.test(before) ? ' ' : '') + t;
      grow();
      box.scrollTop = box.scrollHeight;
    },
    level(x) { lev.style.transform = 'scaleY(' + x + ')'; },
    end(why) { bar.classList.remove('rec'); drawRow(); if (why) tell(why); },
    send: send,
  };
  window.wtPhoneTab = () => { head(); if (window.wtPhoneOn) refresh(); };     // another project was opened
  window.wtPhoneHead = head;                                                  // the counts were read anew

  // Terminal text is not page text: a pinch would only bring the old problem back.
  const meta = document.querySelector('meta[name="viewport"]');
  if (meta) meta.content += ', maximum-scale=1, user-scalable=no';
  document.body.classList.add('wt-phone');
  document.getElementById('frames').before($('phonehead'));
  document.getElementById('frames').appendChild($('phone'));
  const back = phoneEl('button', '', '‹ Text'), costs = $('costs');
  back.type = 'button';
  back.id = 'phoneback';
  $('keybar').prepend(back);
  if (costs) {                                 // #1658: its link stands in the hidden bar
    const a = phoneEl('a', '', 'Náklady');
    a.href = costs.href;
    a.target = '_blank';
    a.rel = 'noopener';
    a.dataset.m = 'costs';
    menu.appendChild(a);
  }

  // A press must not take the focus (and the phone's keyboard) from the box.
  [bar, menu, answers].forEach((el) => el.addEventListener('mousedown', (e) => {
    if (e.target.closest('button')) e.preventDefault();
  }));
  back.addEventListener('click', () => { wtUse('text'); setOn(true); });
  $('phoneproj').addEventListener('click', () => {
    wtUse('list');
    find.value = '';
    document.body.classList.add('wt-list');
    rows();
    list.scrollTop = 0;
  });
  stat.firstChild.addEventListener('click', () => { wtUse('working'); setOn(false); });
  $('phonelistx').addEventListener('click', () => { find.blur(); document.body.classList.remove('wt-list'); });
  find.addEventListener('input', rows);
  $('phonenext').addEventListener('click', () => { wtUse('next'); go(nextWaiting()); });
  act.addEventListener('click', () => {
    const voice = window.wtVoice;
    if (voice && voice.on()) { wtUse('voice-send'); voice.finish('send'); }
    else if (box.value.trim()) { wtUse('send'); send(); }
    else if (voice) voice.start();
  });
  more.addEventListener('click', () => {
    if (more.dataset.is === 'x') { wtUse('voice-drop'); window.wtVoice.drop(); }
    else if (more.dataset.is === 'stop') { wtUse('stop'); press('\x1b'); }
    else menu.classList.toggle('on');
  });
  menu.addEventListener('click', async (e) => {
    const what = e.target.closest('[data-m]');
    if (!what) return;
    wtUse(what.dataset.m);
    menu.classList.remove('on');
    if (what.dataset.m === 'stop') press('\x1b');
    else if (what.dataset.m === 'terminal') setOn(false);
    else if (what.dataset.m === 'paste') {
      try { box.value += await navigator.clipboard.readText(); } catch (err) { box.focus(); }
      grow();
      drawRow();
    }
  });
  box.addEventListener('input', () => { grow(); drawRow(); });
  box.addEventListener('pointerdown', () => {  // a touch of the words ends the dictation, to correct them
    if (window.wtVoice && window.wtVoice.on()) window.wtVoice.finish('put');
  });
  log.addEventListener('pointerdown', () => menu.classList.remove('on'));
  // Only the owner's scroll moves `following`. The keyboard shrinks the log, and a scroll
  // event of the moment before must not be taken for theirs.
  let tall = 0;
  log.addEventListener('scroll', () => {
    if (log.clientHeight !== tall) return;
    following = phoneAtEnd(log);
    down.classList.toggle('on', !following);
  });
  new ResizeObserver(() => { tall = log.clientHeight; if (following) phoneToEnd(log); }).observe(log);
  down.addEventListener('click', () => { following = true; phoneToEnd(log); });
  document.addEventListener('visibilitychange', refresh);
  setInterval(refresh, PHONE_POLL_MS);
  setOn(true);
  addEventListener('load', () => { if (v) drawRow(); });       // the dictation's script stands behind this one
})();
</script>"""
