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
#phoneans { flex: 0 1 auto; min-height: 0; display: flex; flex-direction: column; gap: 6px; max-height: 45%; overflow-y: auto; padding: 6px 8px 2px; }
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
const PHONE_READ_MS = 6000;         // a read of it may be this old: the gateway keeps one for five seconds
const PHONE_CHOSE_MS = 4000;        // a dialog that still stands then did not take the key, or is the next one
const PHONE_TOLD_MS = 6000;
const PHONE_DONE_MS = 180000;       // an answer reaches the count of questions within this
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
    out.push({ n: m[2], t: m[3].trim(), best: false, on: !!m[1] });
    cursor = cursor || !!m[1];
  });
  return cursor && out.length > 1 ? out : [];
}
// The open question: the newest message with a ❓ line that the owner has not answered
// yet, with the list of options over that line. Buttons only for a list that says it is
// one: a recommended option, or a number or letter in front of each. A newer question
// without them takes the buttons away, because a bare number would answer that one.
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
    const list = phoneOptions(lines.slice(0, q));
    if (list.length) return { ask: ask, list: list, far: k < msgs.length - 1 };
  }
  return null;
}
function phoneOptions(lines) {       // [{n: what is sent, t: what it says, best}], [] when it is no choice
  const rows = [];
  let edge = Infinity, kind = '';
  for (let l = lines.length - 1, other = 0; l >= 0 && (rows.length || other < 3); l--) {
    const m = /^(\s*)([•*-]|\d+[.)])\s+(.*)$/.exec(lines[l]), deep = m && m[1].length;
    if (m) {
      const sign = /\d/.test(m[2]) ? '1' : m[2];
      if (deep === edge && sign !== kind) break;                  // another list stands right over it
      if (deep < edge) { edge = deep; kind = sign; }
      rows.unshift({ in: deep, t: m[3] });
    } else if (/^\S/.test(lines[l])) { if (rows.length) break; other++; }   // a line of its own ends the list
  }
  const best = /\s*\(odporúčam[^)]*\)/i;
  const list = rows.filter((r) => r.in === edge).map(   // what is set deeper explains an option
    (r) => ({ best: best.test(r.t), t: r.t.replace(/\*\*|`/g, '').replace(best, '').trim() }));
  const own = list.map((o) => /^([1-9A-F])(?:\s*[.):=]|\s+[–—-])\s*(?=\S)/.exec(o.t));
  const named = own.every((m) => m) && new Set(own.map((m) => m[1])).size === own.length;
  if (list.length < 2 || list.length > 9 || !(named || list.some((o) => o.best))) return [];
  return list.map((o, i) => ({ n: named ? own[i][1] : String(i + 1), best: o.best,
    t: (named ? o.t.slice(own[i][0].length) : o.t).split(/\s[—–]\s|[.:;]\s/)[0].replace(/[\s.:;,]+$/, '') }));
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
  // One project's page. `since` numbers the openings of the page (also a phone that woke):
  // what was read before the last one is shown, but nothing is answered by it. `saw` holds
  // what was read since then, `restAt` since when Claude is seen at rest. `said` is sent and
  // not in the transcript yet.
  const views = {}, done = {};
  let v = null, following = true, told = 0, then = null;
  function view(i) {
    return views[i] || (views[i] = { i: i, id: CFG.sessions[i].id, hist: phoneEl('div'), msgs: [], of: '', next: 0,
      since: 0, asked: {}, saw: {}, talkAt: 0, raw: null, lines: [], see: phoneScreen([]), drawn: null,
      readAt: 0, restAt: 0, said: [], chose: null });
  }
  const drafts = tabStore('wtPhoneDrafts') || {};              // also over a page the phone threw away
  function keep(id, text) {
    if ((drafts[id] || '') === text) return;
    if (text) drafts[id] = text; else delete drafts[id];
    tabStore('wtPhoneDrafts', drafts);
  }
  function tell(line) {                        // a notice; the next one or the time takes it away
    clearTimeout(told);
    told = line ? setTimeout(() => tell(''), PHONE_TOLD_MS) : 0;
    const lost = v && (v.saw.screen === false || (v.saw.talk === false && v.msgs.length));
    state.textContent = line || (lost ? 'Text tohto okna sa nedá načítať.' : '');
  }
  function grow() {
    box.style.height = '';
    if (box.scrollHeight > box.clientHeight) box.style.height = Math.min(box.scrollHeight, 190) + 'px';
  }
  function write(text) { box.value = text; keep(v.id, text); grow(); drawRow(); }

  // ---- drawing ----
  function drawRow() {
    const rec = bar.classList.contains('rec');
    const go = rec || !!box.value.trim() || !window.wtVoice;
    act.dataset.is = go ? 'go' : 'mic';
    act.setAttribute('aria-label', go ? 'Poslať' : 'Nadiktovať');
    const stop = v.see.busy && v.saw.screen;   // read since it was opened: Esc would close a dialog
    more.dataset.is = rec ? 'x' : stop ? 'stop' : 'more';
    more.setAttribute('aria-label', rec ? 'Zrušiť' : stop ? 'Zastaviť' : 'Viac');
  }
  function drawState() {                       // its elements stay: a new one would swallow a press
    const see = v.see, [work, counts, draft] = stat.children;
    work.textContent = see.busy ? 'pracuje' + (see.took ? ' ' + see.took : '') + ' ›' : '';
    counts.textContent = see.busy ? '' : see.counts.join('   ');
    draft.textContent = see.draft ? '› ' + see.draft : '';
  }
  function drawAnswers() {
    const choices = v.see.choices, now = Date.now();
    if (v.chose && (v.chose.key !== JSON.stringify(choices) || now - v.chose.at > PHONE_CHOSE_MS)) v.chose = null;
    let ask = null;
    if (!v.saw.screen) ask = null;
    else if (choices.length) ask = v.chose ? null : { ask: '', list: choices, key: true };
    else if (v.see.framed && v.saw.talk && v.said.every((m) => m.lost)) ask = phoneAsk(v.msgs);
    const key = ask ? JSON.stringify([v.i, ask]) : '';
    if (answers.dataset.key === key) return;
    answers.dataset.key = key;
    answers.textContent = '';
    if (!ask) return;
    if (ask.far && ask.ask) answers.appendChild(phoneEl('div', '', ask.ask));
    ask.list.forEach((o) => {
      const b = phoneEl('button'), t = phoneEl('div', '', o.t);
      b.type = 'button';
      if (o.best) { t.appendChild(document.createTextNode(' ')); t.appendChild(phoneEl('span', '', 'odporúčam')); }
      b.append(phoneEl('b', '', o.n), t);
      b.addEventListener('click', () => {
        if (!ask.key && /^iné(?:\s|$)/i.test(o.t)) { box.focus(); return; }
        wtUse(ask.key ? 'choice' : 'option');
        if (ask.key) {
          if (press(o.n)) v.chose = { key: JSON.stringify(choices), at: Date.now() };
        } else if (v.see.draft) tell('V okne je rozpísaný iný text, odpoveď by sa k nemu prilepila.');
        else say(o.n);
        drawAnswers();
      });
      answers.appendChild(b);
    });
  }
  function draw() {
    if (!v) return;
    const see = v.see;
    settle();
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
  // What was sent waits under the conversation until the transcript has it. Claude rests
  // and a read that began well after that does not have it: it did not arrive, and a touch
  // puts it back into the box. A command leaves no message; what went into a shell has no transcript.
  function settle() {
    if (!v.saw.screen || !v.said.length) return;
    const now = Date.now(), before = JSON.stringify(v.said);
    const late = (m) => v.restAt > 0 && v.readAt > v.restAt + PHONE_READ_MS && v.readAt > m.at + PHONE_SAID_MS;
    v.said = v.said.filter((m) => !(m.shell ? now - m.at > PHONE_SAID_MS : v.see.framed && late(m) && /^[/!#]/.test(m.t)));
    v.said.forEach((m) => { m.lost = m.lost || (!m.shell && v.see.framed && late(m)); });
    if (JSON.stringify(v.said) === before) return;
    if (v.said.some((m) => m.lost)) delete done[v.i];
    drawSaid();
  }
  function drawSaid() {
    said.textContent = '';
    v.said.forEach((m) => {
      const e = said.appendChild(phoneMsg({ r: 'u', t: m.t }));
      if (!m.lost) return;
      e.classList.add('lost');
      e.setAttribute('role', 'button');
      e.appendChild(phoneEl('span', '', 'Neprišla. Ťukni a vráti sa do riadku.'));
      e.addEventListener('click', () => {
        if (window.wtVoice) window.wtVoice.leave();
        v.said = v.said.filter((x) => x !== m);
        write(box.value ? m.t + '\n' + box.value : m.t);
        drawSaid();
        draw();
      });
    });
  }

  // ---- reading ----
  // One read of a kind at a time, a slow one is waited for. One that was asked for before
  // the page was opened anew says nothing about now: its answer is dropped.
  async function ask(p, kind, path) {
    const since = p.since;
    if (p.asked[kind] === since) return null;
    p.asked[kind] = since;
    let d = { ok: false };
    try {
      const r = await fetch(path, { cache: 'no-store', signal: AbortSignal.timeout(20000) });
      if (r.ok) d = await r.json();
    } catch (e) { /* offline or timed out: told below, the next tick retries */ }
    if (p.since !== since) return null;
    p.asked[kind] = 0;
    p.saw[kind] = !!d.ok;
    return d;
  }
  const flat = (t) => t.replace(/\s+/g, ' ').trim();
  // Claude runs fullscreen, so its pane holds one screen: the conversation comes from the
  // session's transcript, appended in order, never drawn again.
  async function readTalk(p) {
    const at = Date.now();
    if (p.saw.talk !== undefined && at - p.talkAt < PHONE_HISTORY_MS) return;
    const d = await ask(p, 'talk', '/phone-history?id=' + encodeURIComponent(p.id) + '&since=' + p.next + '&of=' + p.of);
    if (!d) return;
    p.talkAt = at;
    if (d.ok) {
      p.readAt = at;
      if (d.of !== p.of || d.from !== p.next) {                // another conversation, or too old a page
        p.hist.textContent = '';
        p.msgs = [];
        p.of = d.of;
        p.next = d.from;
      }
      d.msgs.forEach((m) => {
        p.hist.appendChild(phoneMsg(m));
        p.msgs.push(m);
        if (m.r !== 'u') return;
        const t = flat(m.t);                                   // Claude joins what waited for it
        p.said = p.said.filter((x) => !t.includes(flat(x.t).slice(0, 500)));
      });
      p.next += d.msgs.length;
    }
    if (p === v) { drawSaid(); draw(); }
  }
  async function readScreen(p) {
    const d = await ask(p, 'screen', '/phone-read?id=' + encodeURIComponent(p.id));
    if (!d) return;
    if (d.ok && d.text !== p.raw) {
      p.raw = d.text;
      p.lines = phoneAnsiLines(d.text);
      p.see = phoneScreen(p.lines);
    }
    p.restAt = p.see.framed && !p.see.busy && !p.see.choices.length ? p.restAt || Date.now() : 0;
    if (p === v) draw();
  }
  function refresh() {
    if (!CFG.sessions[current] || !window.wtPhoneOn || document.hidden) return;
    if (!v || v.i !== current) open(current);
    readTalk(v);
    readScreen(v);
  }
  let openings = 0;
  function anew(p) { p.since = ++openings; p.saw = {}; p.restAt = 0; }

  // ---- one project ----
  function open(i) {                           // never another project's text over this box
    v = view(i);
    anew(v);
    v.drawn = null;
    following = true;
    hist.replaceChildren(v.hist);
    screen.textContent = '';
    menu.classList.remove('on');
    if (window.getSelection) window.getSelection().removeAllRanges();
    drawSaid();
    write(drafts[v.id] || '');
    tell('');
    head();
    draw();
  }
  function go(i) {
    document.body.classList.remove('wt-list');
    find.blur();
    if (window.wtVoice && window.wtVoice.sending()) then = i;     // the last words are still to come, then it is sent
    else activate(i);
  }
  function live() {                            // this project's terminal, or null with a notice
    const f = made[v.i], term = f && f.contentWindow && f.contentWindow.term;
    if (term && !wtDead(f, v.i)) return term;
    tell('Okno nie je pripojené, text ostáva tu.');
    reviveTerminal(f, v.i);
    return null;
  }
  function press(key) {                        // one key, as typed; false: it was not sent
    const term = live();
    if (!term) return false;
    keybarSend(term, key);
    setTimeout(refresh, 300);
    return true;
  }
  function say(text) {
    const on = v.see.choices.find((c) => c.on);
    // Enter would pick an option of a dialog, unless the cursor stands on the one for a text
    if (v.saw.screen === false) { tell('Text okna sa nedá načítať, napíš to v celom okne.'); return false; }
    if (!v.saw.screen) { tell('Okno sa ešte načítava, skús to o chvíľu.'); return false; }
    if (v.see.choices.length && !(on && /^Type something/i.test(on.t))) { tell('Najprv vyber jednu z možností.'); return false; }
    const term = live();
    if (!term) return false;
    term.paste(text);
    keybarSend(term, '\r');
    setTimeout(refresh, 300);
    if (on) return true;                       // the dialog's own answer is no message
    v.said.push({ t: text, at: Date.now(), lost: false, shell: !v.see.framed });
    v.talkAt = 0;                              // read the transcript at once
    done[v.i] = { at: Date.now(), n: (done[v.i] ? done[v.i].n : 0) + 1 };
    following = true;
    drawSaid();
    head();
    draw();
    return true;
  }
  function send() {                            // false: nothing was sent
    const ok = !!box.value.trim() && say(box.value);
    if (ok) write('');
    return ok;
  }

  // ---- which projects wait ----
  const name = (i) => tabName(CFG.sessions[i]);
  const byName = (a, b) => name(a).localeCompare(name(b), 'sk', { numeric: true, sensitivity: 'base' });
  function waits(i) {                          // the count is minutes old: what was answered since is taken off
    const u = window.wtU || {}, n = (u.u || {})[CFG.sessions[i].id] || 0;
    if (done[i] && u.ts * 1000 > done[i].at + PHONE_DONE_MS) delete done[i];
    return Math.max(0, n - (done[i] ? done[i].n : 0));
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
    if (!on && window.wtVoice) window.wtVoice.leave();
    document.body.classList.toggle('wt-term', !on);
    menu.classList.remove('on');
    if (on) { following = true; if (v) anew(v); refresh(); draw(); } else focusTerminal(made[current], current);
  }

  // The dictation writes into the box while the conversation is shown (cli_webterm_voice.py).
  let before = '';
  window.wtPhoneVoice = {
    begin() { then = null; before = box.value; tell(''); bar.classList.add('rec'); drawRow(); },
    line(t) { box.placeholder = t; },
    words(t) {
      write(before + (before && t && !/\s$/.test(before) ? ' ' : '') + t);
      box.scrollTop = box.scrollHeight;
    },
    level(x) { lev.style.transform = 'scaleY(' + x + ')'; },
    end(why) {
      bar.classList.remove('rec');
      box.placeholder = 'Napíš…';
      drawRow();
      if (why) { then = null; tell(why); }
    },
    send() {
      const i = then;
      then = null;
      if (send() && i !== null) activate(i);   // what was not sent stays in sight
    },
  };
  window.wtPhoneTab = () => { head(); refresh(); };            // another project was opened
  window.wtPhoneHead = head;                                   // the counts were read anew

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
    if (voice && voice.sending()) return;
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
      try { write(box.value + await navigator.clipboard.readText()); } catch (err) { box.focus(); }
    }
  });
  box.addEventListener('input', () => {        // what is typed is never written over by the dictation
    if (window.wtVoice) window.wtVoice.leave();
    write(box.value);
  });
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
  document.addEventListener('visibilitychange', () => {        // the phone woke: what stands there is old
    if (!document.hidden && v) { anew(v); draw(); }
    refresh();
  });
  setInterval(refresh, PHONE_POLL_MS);
  setOn(true);
  addEventListener('load', () => { if (v) drawRow(); });       // the dictation's script stands behind this one
})();
</script>"""
