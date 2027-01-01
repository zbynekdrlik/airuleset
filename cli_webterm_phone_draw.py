"""airuleset webterm: the phone view's drawing of text (#1287, its own leaf since #1659).

Two sources, one look (the xterm palette and the terminal's letters):

* a pane as `capture-pane -e` gives it: `phoneAnsiLines` reads the colours as one
  stream, `phoneTidy` joins what the 176 columns broke, `phoneRender` makes the spans;
* a message of the transcript: `phoneMsg` with a small markdown subset and links.

Text is set through `textContent`, never markup: both are untrusted output.

PURE CONSTANT LEAF, the `cli_webterm_keybar` contract: no imports, no defs. Rendered
in front of `cli_webterm_phone`, whose page uses it.
"""

PHONE_DRAW_CSS = """#phonelog .m { position: relative; margin: 0 0 1.42em; padding-left: 2ch; }
#phonelog .m .mk { position: absolute; left: 0; top: 0; }
#phonelog .m.a .mk { color: #FFFFFF; }
#phonelog .m.u { background: #3A3A3A; color: #F2F2F2; }
#phonesaid .lost { cursor: pointer; }
#phonesaid .lost span:last-child { display: block; color: #E74856; }
#phonelog .mc { color: #AFD7FF; }
#phonelog .mcode { color: #949494; }
#phonelog a { color: #7fb0ff; text-decoration: underline; text-underline-offset: 3px; }
#phonescreen { margin: 0; padding: 0; border: 0; font: inherit;
  white-space: pre-wrap; overflow-wrap: anywhere; }
"""

# Raw string: the escapes below must reach the browser as JS escapes.
PHONE_DRAW_HTML = r"""<script>
// #1287: see cli_webterm_phone_draw.py.
const PHONE_GRID_NEAR_FULL = CFG.term_cols - 6;    // a line this long continues below
// ---- A: `capture-pane -e` -> DOM. Escape-only: the text never becomes markup,
// colours come from the palette or from clamped numbers, never from the pane.
// A line is a list of runs {t, s}: s = null (plain) or a copy of the SGR state.
// tmux carries the state across lines, so the whole capture is one stream.
const PHONE_ANSI_KEYS = ['black', 'red', 'green', 'yellow', 'blue', 'magenta', 'cyan', 'white',
  'brightBlack', 'brightRed', 'brightGreen', 'brightYellow', 'brightBlue', 'brightMagenta',
  'brightCyan', 'brightWhite'];
const PHONE_PLAIN = { b: false, d: false, i: false, u: false, v: false, fg: null, bg: null };
// CSI (SGR when it ends in m), OSC (to BEL / ST / the end), any other ESC sequence
// (intermediates + one final byte, e.g. `ESC ( B`). An unfinished one at the end is
// dropped; an unfinished OSC stops at the line end, never eats the screen below it.
const PHONE_ESC_RE = /\x1b\[([0-?]*)([ -\/]*)([@-~]|$)|\x1b\][^\x07\x1b\n]*(?:\x07|\x1b\\)?|\x1b[ -\/]*[0-~]?/g;
const PHONE_C0_RE = /[\x00-\x08\x0b-\x1f\x7f]/g;
function phoneRgb(r, g, b) { return 'rgb(' + r + ',' + g + ',' + b + ')'; }
function phoneByte(x) { const n = /^\d{1,3}$/.test(x || '') ? +x : -1; return n <= 255 ? n : -1; }
function phoneColor256(n) {
  if (!Number.isInteger(n) || n < 0 || n > 255) return null;
  if (n < 16) return CAMPBELL_THEME[PHONE_ANSI_KEYS[n]];
  if (n < 232) {
    const v = [0, 95, 135, 175, 215, 255], k = n - 16;
    return phoneRgb(v[Math.floor(k / 36)], v[Math.floor(k / 6) % 6], v[k % 6]);
  }
  const g = 8 + (n - 232) * 10;
  return phoneRgb(g, g, g);
}
function phoneTrue(c) { return c.some((x) => x < 0) ? null : phoneRgb(c[0], c[1], c[2]); }
// 38/48 at p[i]: [colour or null, params used]. `38;5;n`, `38;2;r;g;b`, colon forms.
function phoneExtColor(p, i) {
  const sub = p[i].split(':');
  if (sub.length > 1) {
    if (sub[1] === '5') return [phoneColor256(phoneByte(sub[2])), 1];
    if (sub[1] === '2') return [phoneTrue((sub.length >= 6 ? sub.slice(3, 6) : sub.slice(2, 5)).map(phoneByte)), 1];
    return [null, 1];
  }
  if (p[i + 1] === '5') return [phoneColor256(phoneByte(p[i + 2])), 3];
  if (p[i + 1] === '2') return [phoneTrue([p[i + 2], p[i + 3], p[i + 4]].map(phoneByte)), 5];
  return [null, p.length - i];
}
function phoneSgr(st, params) {
  const p = params.split(';');
  for (let i = 0; i < p.length;) {
    const head = p[i].split(':')[0], c = head === '' ? 0 : +head;
    let used = 1;
    if (c === 0) Object.assign(st, PHONE_PLAIN);
    else if (c === 1) st.b = true;
    else if (c === 2) st.d = true;
    else if (c === 3) st.i = true;
    else if (c === 4) st.u = p[i] !== '4:0';
    else if (c === 7) st.v = true;
    else if (c === 22) { st.b = false; st.d = false; }
    else if (c === 23) st.i = false;
    else if (c === 24) st.u = false;
    else if (c === 27) st.v = false;
    else if (c >= 30 && c <= 37) st.fg = phoneColor256(c - 30);
    else if (c >= 90 && c <= 97) st.fg = phoneColor256(c - 82);
    else if (c >= 40 && c <= 47) st.bg = phoneColor256(c - 40);
    else if (c >= 100 && c <= 107) st.bg = phoneColor256(c - 92);
    else if (c === 39) st.fg = null;
    else if (c === 49) st.bg = null;
    else if (c === 38 || c === 48 || c === 58) {   // 58: underline colour, read and dropped
      const r = phoneExtColor(p, i);
      used = r[1];
      if (c === 38) st.fg = r[0]; else if (c === 48) st.bg = r[0];
    }
    i += used;
  }
}
function phoneAnsiLines(raw) {
  const st = Object.assign({}, PHONE_PLAIN), lines = [[]];
  const plain = () => !(st.b || st.d || st.i || st.u || st.v || st.fg || st.bg);
  const text = (t) => {
    t.replace(PHONE_C0_RE, '').split('\n').forEach((part, k) => {
      if (k) lines.push([]);
      if (part) lines[lines.length - 1].push({ t: part, s: plain() ? null : Object.assign({}, st) });
    });
  };
  let at = 0, m;
  PHONE_ESC_RE.lastIndex = 0;
  while ((m = PHONE_ESC_RE.exec(raw)) !== null) {
    text(raw.slice(at, m.index));
    if (m[3] === 'm' && !m[2] && /^[\d;:]*$/.test(m[1])) phoneSgr(st, m[1]);
    at = PHONE_ESC_RE.lastIndex;
    if (m[0] === '') PHONE_ESC_RE.lastIndex++;
  }
  text(raw.slice(at));
  return lines;
}
function phoneLineText(l) { return l.map((r) => r.t).join(''); }
// trimEnd/trimStart, never a whitespace-to-end regex: quadratic on a long space run.
function phoneTrimEnd(l) {
  while (l.length) {
    const r = l[l.length - 1], t = r.t.trimEnd();
    if (t) { r.t = t; return; }
    l.pop();
  }
}
function phoneTrimStart(l) {
  while (l.length) {
    const t = l[0].t.trimStart();
    if (t) { l[0].t = t; return; }
    l.shift();
  }
}
// The pane is drawn for 176 columns. Rejoin what Claude broke at that width, and
// cut full-width rules, which would wrap into several rows. Works on the runs'
// visible text, so an escape is never split or counted.
function phoneTidy(lines) {
  const out = [];
  let open = false;
  lines.forEach((line) => {
    phoneTrimEnd(line);
    const vis = phoneLineText(line);
    const rule = /^[\s─━═╌-]{24,}$/.test(vis);
    let cur = line;
    if (rule) {
      const first = line.find((r) => r.t.trim());
      cur = [{ t: vis.trim().slice(0, 24), s: first ? first.s : null }];
    }
    if (open && !rule && vis.trim()) {
      phoneTrimStart(cur);
      out[out.length - 1].push({ t: ' ', s: null }, ...cur);
    } else out.push(cur);
    open = phoneLineText(cur).length >= PHONE_GRID_NEAR_FULL;
  });
  while (out.length && !phoneLineText(out[out.length - 1]).trim()) out.pop();
  return out;
}
function phoneStyled(s, t) {
  const sp = document.createElement('span');
  sp.textContent = t;
  let fg = s.fg, bg = s.bg;
  if (s.v) { const f = fg || CAMPBELL_THEME.foreground; fg = bg || CAMPBELL_THEME.background; bg = f; }
  if (fg) sp.style.color = fg;
  if (bg) sp.style.backgroundColor = bg;
  if (s.b) sp.style.fontWeight = 'bold';
  if (s.d) sp.style.opacity = '0.6';
  if (s.i) sp.style.fontStyle = 'italic';
  if (s.u) sp.style.textDecoration = 'underline';
  return sp;
}
function phoneRender(lines, parent) {
  const frag = document.createDocumentFragment();
  lines.forEach((l, k) => {
    if (k) frag.appendChild(document.createTextNode('\n'));
    l.forEach((r) => frag.appendChild(r.s ? phoneStyled(r.s, r.t) : document.createTextNode(r.t)));
  });
  parent.textContent = '';
  parent.appendChild(frag);
}
// ---- B: a transcript message drawn like Claude's terminal does it ----
function phoneEl(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
function phoneText(text, parent) {       // an address becomes a link, the sentence's own mark after it does not
  text.split(/(https?:\/\/[^\s<>"'`*|]+)/).forEach((part, k) => {
    let end = k % 2 ? part.length : 0;
    while (end && (/[.,;:!?\]]/.test(part[end - 1]) || (part[end - 1] === ')' && !part.includes('(')))) end--;
    if (end) {
      const a = phoneEl('a', '', part.slice(0, end));
      a.href = part.slice(0, end);
      a.target = '_blank';
      a.rel = 'noopener';
      parent.appendChild(a);
    }
    if (part.length > end) parent.appendChild(document.createTextNode(part.slice(end)));
  });
}
function phoneInline(text, parent) {     // **bold** and `code`; odd parts are the matches
  text.split(/(\*\*[^*\n]+\*\*|`[^`\n]+`)/).forEach((part, k) => {
    if (!part) return;
    const mark = k % 2 ? (part[0] === '*' ? 2 : 1) : 0;
    const to = mark ? phoneEl(mark === 2 ? 'b' : 'span', mark === 2 ? '' : 'mc') : parent;
    if (mark) parent.appendChild(to);
    phoneText(mark ? part.slice(mark, -mark) : part, to);
  });
}
function phoneMd(text, parent) {
  let code = null;
  text.split('\n').forEach((line) => {
    if (/^\s*```/.test(line)) {
      if (code) code = null;
      else { code = phoneEl('div', 'mcode', ''); parent.appendChild(code); }
      return;
    }
    if (code) { code.textContent += (code.textContent ? '\n' : '') + line; return; }
    const row = phoneEl('div', 'ml');
    const head = /^#{1,6}\s+(.*)$/.exec(line), item = /^(\s*)([-*+•]|\d+[.)])\s+(.*)$/.exec(line);
    if (head) { const b = phoneEl('b'); phoneInline(head[1], b); row.appendChild(b); }
    else if (item) {
      const indent = item[1].length + item[2].length + 1;
      row.style.paddingLeft = indent + 'ch';
      row.style.textIndent = '-' + (item[2].length + 1) + 'ch';
      row.appendChild(document.createTextNode(item[2] + ' '));
      phoneInline(item[3], row);
    } else phoneInline(line || ' ', row);
    parent.appendChild(row);
  });
}
function phoneMsg(m) {
  const user = m.r === 'u', div = phoneEl('div', 'm ' + (user ? 'u' : 'a'));
  div.appendChild(phoneEl('span', 'mk', user ? '› ' : '● '));
  if (user) phoneText(m.t, div);
  else phoneMd(m.t, div);
  return div;
}
</script>"""
