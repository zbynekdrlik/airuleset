"""``airuleset.py accounts verify <acct>`` — the go-live gate of a project
account (#1201).

fohmixer, the first #1184 project account, hit every gap in turn, each found
live by the owner: a tmux pane without ``~/.local/bin`` on PATH, no gh API, no
airuleset tickets, no CI secret sync, no toolchain (owner, 30.9.2026: „neviem
si predstavit ze tolko chyb budem riesit s kazdym targetom co zmigrujes pod
vlastny user!!!"). This gate runs every check AS the account, over its
``REMOTE_HOSTS`` ssh identity in a login shell, prints ONE line per check and
exits non-zero on any failure. A migration is not reported done without its
green output; it is the LAST step of the bootstrap's printed next steps.

Checks (``CHECKS``):

  tmux             the declared session exists, every pane is a LOGIN shell,
                   the login PATH has ``~/.local/bin`` and ``claude --version``
                   works; ``~/.bashrc`` holds the ``claude()`` launcher, no idle
                   pane shell predates it and a pane's running claude came
                   through it (#1267);
  gh-token         ``project-gh-token verify`` (own repo + airuleset issues write);
  secret-sync      the CI secret allow-list is declared (the request path);
  ruff / rust / playwright
                   each resolves OUTSIDE ``$HOME``: ruff, cargo/rustfmt/
                   cargo-clippy + ``rustup show home`` + ``cargo fmt``/``cargo
                   clippy --version`` in the project checkout (its pinned
                   toolchain), ``PLAYWRIGHT_BROWSERS_PATH`` + the MCP browsers
                   marker + a launch of the pinned headless shell;
  home-duplicates  no per-account toolchain copy is left in the home;
  git-identity     a PUBLIC repo's checkout commits under the noreply identity;
  webterm          every declared human has the tab (lane inventory + dashboard
                   list) and its forced-command line in authorized_keys;
  session          the Claude conversation was carried into the account (a
                   real transfer-session dry run REFUSES once the target holds
                   the sessions, and the account cannot read the old home, so
                   the check is the state a clean transfer leaves);
                   ``--no-transfer`` for a project born in its account;
  drop             (#1237) a declared drop lane, the box's go-live marker
                   equal to it, live in the controller's go-live cache, and an
                   active filedrop.service: secret request / upload / share;
  login            (#1267) the account holds a Claude login (credentials file +
                   ``oauthAccount`` email; never the token) and claudy hands it
                   one: ``<acct>@<host>`` in BOTH claudy files, read on the
                   controller as claudy (unreadable = FAIL);
  handover         (#1270) the declared handover file has every section;
  peer-issues / fleet-call
                   (#1501, cli_account_verify_reach) a ticket can be filed on
                   every linked repo; ``remoteos-call`` reaches the machines;
  privileged-keys  (#1241, same module) no undeclared key to a shared service;
  old-checkout     (#1270) no copy of the account's repos is left in the
                   host's ``newlevel`` ``~/devel``: its branches and stashes
                   are checked and saved, then it moves to an archive.

Stdlib only; every airuleset module is imported lazily. ``run`` (the ssh
call), ``gh_verify`` and ``claudy_read`` are injectable for the tests.
"""
import json
import os
import re
import shlex
import subprocess
import sys

CHECKS = ("tmux", "gh-token", "secret-sync", "ruff", "rust", "playwright",
          "home-duplicates", "git-identity", "webterm", "session", "drop",
          "login", "handover", "rtprio", "memory", "host-grants", "userns",
          "peer-issues", "fleet-call", "privileged-keys", "old-checkout")
CLAUDY_CONFIG_DIR = "/home/claudy/.config/claudy"
# claudy serves its OWN account as the LOCAL box `controller`
# (claudy.service: CLAUDY_LOCAL_BOX=controller; refresh.fetch_box reads it
# without ssh), so that box is in auto_switch.json only, never hosts.json.
CLAUDY_ACCOUNT = "claudy"
CLAUDY_LOCAL_BOX = "controller"
NOREPLY_SUFFIX = "@users.noreply.github.com"
PROBE_TIMEOUT_S = 180
# A per-account toolchain copy the shared one replaces (#1201 cleanup).
# `~/.cargo` itself stays: it is cargo's registry cache (`cargo update`).
# A browser BUILD, never Playwright's own registry marker (`b/browser@…`).
HOME_DUPLICATES = (".rustup", ".cargo/bin", ".cache/ms-playwright/chromium*",
                   ".cache/ms-playwright/firefox*", ".cache/ms-playwright/webkit*",
                   ".cache/ms-playwright/ffmpeg*",
                   ".local/pipx/venvs", ".local/share/pipx/venvs")
# #1270: what a new session needs in order to continue handed-over work without
# the owner. Each comes from a real gap on wall-bridge / songplayer (see the ticket).
HANDOVER_SECTIONS = ("Status", "Machines", "What else acts on the machines",
                     "How to run a test", "Site facts", "Runners", "Backlog",
                     "Knowledge left in other projects")
HANDOVER_MIN_CHARS = 20
_LOGIN_FLAG = re.compile(r"-[A-Za-z]*l[A-Za-z]*")
_SHELLS = ("bash", "sh", "zsh", "dash")

_PROBE = r"""cd "$HOME" || exit 3
echo @@env
echo "home=$HOME"
echo "realhome=$(readlink -f "$HOME" 2>/dev/null)"
echo "path=$PATH"
echo @@tmux
if [ -n __SESS__ ] && tmux has-session -t =__SESS__ 2>/dev/null; then
  echo session=yes
  echo "default_command=$(tmux show-options -gv default-command 2>/dev/null)"
  for p in $(tmux list-panes -s -t =__SESS__ -F '#{pane_pid}' 2>/dev/null); do
    echo "pane=$p $(ps -o etimes= -p "$p" | tr -d ' ') $(tr '\0\n' '  ' < /proc/$p/cmdline 2>/dev/null)"
    c=$(pgrep -n -P "$p" 2>/dev/null || true); q=${c:-$p}; src=pane; [ -z "$c" ] || src=child
    e=$(tr '\0' '\n' 2>/dev/null < /proc/$q/environ || true)
    lb=0; case ":$(sed -n 's/^PATH=//p' <<<"$e"):" in *":$HOME/.local/bin:"*) lb=1;; esac
    echo "paneenv=$p $src $(sed -n 's/^RUSTUP_HOME=//p' <<<"$e"):$lb"
    [ -z "$c" ] || echo "panechild=$p $(tr '\0\n' '  ' < /proc/$c/cmdline 2>/dev/null)"
    echo "panecwd=$p $(readlink /proc/$q/cwd 2>/dev/null)"
  done
  echo "profile_age=$(( $(date +%s) - $(stat -c %Y "$HOME/.profile" 2>/dev/null || date +%s) ))"
  la="$HOME/.claude/"__SINCE__; [ -e "$la" ] || la="$HOME/.bashrc"
  echo "launcher_age=$(( $(date +%s) - $(stat -L -c %Y "$la" 2>/dev/null || date +%s) ))"
  if grep -qxF __LAUNCHER__ "$HOME/.bashrc" 2>/dev/null; then echo launcher=yes; else echo launcher=no; fi
  for f in .bash_profile .bash_login; do
    [ -e "$HOME/$f" ] || continue
    if grep -v '^[[:space:]]*#' "$HOME/$f" | grep -q '\.bashrc'; then echo "loginrc=$f ok"; else echo "loginrc=$f skips"; fi
    break
  done
else
  echo session=no
fi
echo @@claude
echo "which=$(command -v claude)"
claude --version >/dev/null 2>&1; echo "rc=$?"
echo @@ruff
echo "which=$(command -v ruff)"
v=$(ruff --version 2>/dev/null); echo "rc=$?"; echo "version=$v"
echo @@rust
for t in cargo rustfmt cargo-clippy; do echo "which_$t=$(command -v $t)"; done
echo "rustup_home=$(rustup show home 2>/dev/null)"
if cd "$HOME"/__PROJECT__ 2>/dev/null; then
  cargo fmt --version >/dev/null 2>&1; echo "fmt_rc=$?"
  cargo clippy --version >/dev/null 2>&1; echo "clippy_rc=$?"
  echo "rustfmt_real=$(rustup which rustfmt 2>/dev/null)"
  cd "$HOME"
else
  echo project=missing
fi
echo @@playwright
echo "env=${PLAYWRIGHT_BROWSERS_PATH:-}"
echo "marker=$(cat "$HOME/.claude/airuleset-playwright-browsers-path" 2>/dev/null)"
b=$(ls -d "${PLAYWRIGHT_BROWSERS_PATH:-/nonexistent}"/chromium_headless_shell-__BUILD__/chrome-headless-shell-*/chrome-headless-shell 2>/dev/null | head -1)
echo "bin=$b"
if [ -n "$b" ]; then "$b" --version >/dev/null 2>&1; echo "rc=$?"; else echo rc=none; fi
echo @@pwpins
for pin in __PWPINS__; do
  ver=${pin%%/*}; names=$(printf '%s' "${pin#*/}" | tr ',' ' ')
  out=$(npx -y "playwright@$ver" install --dry-run $names 2>&1); echo "rc=$ver $?"
  printf '%s\n' "$out" | sed -n 's/^ *Install location: *//p' | while read -r d; do
    if [ -f "$d/INSTALLATION_COMPLETE" ]; then echo "ok=$ver $d"; else echo "missing=$ver $d"; fi
  done
done
echo @@dups
for d in __DUPS__; do if compgen -G "$HOME/$d" >/dev/null; then echo "dup=$d"; fi; done
echo @@git
G="$HOME"/__PROJECT__   # 1401: else its ONE child repo (the footer's #61 fallback)
if [ ! -d "$G/.git" ]; then set -- "$G"/*/.git; [ $# -eq 1 ] && [ -d "$1" ] && G=${1%/.git}; fi
if [ -d "$G/.git" ]; then
  echo "email=$(git -C "$G" config --local user.email)"
  echo "visibility=$(cd "$G" && gh repo view __REPO__ --json visibility -q .visibility 2>/dev/null)"
fi
echo @@session
echo "count=$(ls "$HOME/.claude/projects/"__KEY__/*.jsonl 2>/dev/null | wc -l)"
echo @@keys
if [ -r "$HOME/.ssh/authorized_keys" ]; then sed 's/^/key=/' "$HOME/.ssh/authorized_keys"; echo; fi
echo @@drop
if [ -r "$HOME/.cloudflared/airuleset-drop.conf" ]; then
  sed -n 's/^\(host\|port\)=/marker_\1=/p' "$HOME/.cloudflared/airuleset-drop.conf"
fi
echo "filedrop=$(XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}" systemctl --user is-active filedrop.service 2>&1 | head -1)"
echo @@login
if [ -s "$HOME/.claude/.credentials.json" ]; then echo creds=yes; else echo creds=no; fi
echo "email=$(python3 -I -c 'import json, os
try:
    a = json.load(open(os.path.expanduser("~/.claude.json"))).get("oauthAccount") or {}
    print(str(a.get("emailAddress") or "").splitlines()[0])
except Exception:
    pass' 2>/dev/null)"
echo @@rtprio
echo "hard=$(ulimit -Hr)"
echo @@memory
echo "max=$(cat "${AIRULESET_CGROUP_ROOT:-/sys/fs/cgroup}/user.slice/user-$(id -u).slice/memory.max" 2>/dev/null)"
echo "high=$(cat "${AIRULESET_CGROUP_ROOT:-/sys/fs/cgroup}/user.slice/user-$(id -u).slice/memory.high" 2>/dev/null)"
echo "total=$(awk '/^MemTotal:/{print $2}' "${AIRULESET_MEMINFO:-/proc/meminfo}")"
echo @@userns
if [ -e __USERNS__ ]; then echo present=yes; else echo present=no; fi
if cmp -s /usr/bin/unshare __USERNS__/unshare; then echo same=yes; else echo same=no; fi
if [ -x __USERNS__/unshare ]; then __USERNS__/unshare --user --map-root-user --net true >/dev/null 2>&1; echo "rc=$?"; else echo rc=none; fi
echo @@grants
for d in __DEVICES__; do if [ -w "/dev/$d" ]; then echo "writable=${d##*/}"; fi; done
nq=$(nmcli -g GENERAL.DEVICES connection show __NOQUEUE__ 2>/dev/null)
if [ -n "$nq" ]; then echo "dev=$nq"; echo "qdisc=$(tc qdisc show dev "$nq" | awk 'NR==1{print $2}')"; fi
echo @@handover
if [ -r "$HOME"/__PROJECT__/__HANDOVER__ ]; then
  python3 -I -c 'import re, sys
text = open(sys.argv[1], encoding="utf-8", errors="replace").read()
parts = re.split(r"(?m)^## +(.+?)[ \t]*$", text)
for title, body in zip(parts[1::2], parts[2::2]):
    print("section=%s|%d" % (title, len(body.strip())))' "$HOME"/__PROJECT__/__HANDOVER__
else
  echo missing=yes
fi
__REACH__
echo @@end
"""


def declared_pins(spec):
    """``(ruff pin or None, {playwright version: [browsers]})`` the account
    declares on top of the baseline (the MCP-pinned chromium is checked by
    the headless-shell launch instead)."""
    import cli_project_toolchain as toolchain
    from cli_playwright_mcp import PLAYWRIGHT_PW_VERSION
    plan = toolchain.plan(spec)
    return (dict(plan["pipx"]).get("ruff"),
            {v: b for v, b in plan["playwright"] if v != PLAYWRIGHT_PW_VERSION})


def render_probe(account, spec):
    """The bash probe run AS the account (in a login shell)."""
    from cli_account_session import project_key
    from cli_bashrc_appliers import LAUNCHER_SINCE_NAME, ULTRACODE_BASHRC_BLOCK
    from cli_account_policy import GRANTABLE_DEVICES, device_node
    from cli_playwright_mcp import PLAYWRIGHT_CHROMIUM_BUILD
    from cli_account_hardening import USERNS_DIR
    project = spec.get("project_dir") or "."
    pins = declared_pins(spec)[1]
    subs = {
        "__PWPINS__": " ".join(shlex.quote("%s/%s" % (v, ",".join(b)))
                               for v, b in sorted(pins.items())),
        "__SESS__": shlex.quote(spec.get("tmux_session") or ""),
        "__PROJECT__": shlex.quote(project),
        "__HANDOVER__": shlex.quote(spec.get("handover") or "-"),
        "__DEVICES__": " ".join(map(device_node, GRANTABLE_DEVICES)),
        "__NOQUEUE__": shlex.quote(spec.get("nic_noqueue") or "-"),
        "__BUILD__": shlex.quote(PLAYWRIGHT_CHROMIUM_BUILD),
        "__DUPS__": " ".join(shlex.quote(d) for d in HOME_DUPLICATES),
        "__REPO__": shlex.quote(spec.get("repo") or "-"),
        "__KEY__": shlex.quote(project_key("/home/%s/%s" % (account, project))),
        "__LAUNCHER__": shlex.quote(next(
            ln for ln in ULTRACODE_BASHRC_BLOCK.splitlines()
            if ln.startswith("claude() "))),     # tests pin it to the block
        "__SINCE__": shlex.quote(LAUNCHER_SINCE_NAME),
        "__USERNS__": shlex.quote("%s/%s" % (USERNS_DIR, account)),
    }
    import cli_account_verify_reach as reach
    out = _PROBE.replace("__REACH__\n", reach.render_probe(
        reach.linked_repos(account), project, spec.get("release_reads") or ()))
    for k, v in subs.items():
        out = out.replace(k, v)
    return out


def parse_probe(stdout):
    """``{section: {key: [values]}}`` of the probe's ``@@``/``key=value`` lines."""
    sections, cur = {}, None
    for line in (stdout or "").splitlines():
        if line.startswith("@@"):
            cur = sections.setdefault(line[2:].strip(), {})
        elif cur is not None and "=" in line:
            k, _, v = line.partition("=")
            cur.setdefault(k, []).append(v)
    return sections


def _one(sections, section, key):
    return (sections.get(section, {}).get(key) or [""])[0].strip()


def _is_login(cmdline):
    """A login SHELL: argv[0] ``-bash`` (how tmux starts one), or a shell with
    ``-l``/``--login`` among its OPTIONS (before the first operand)."""
    tokens = cmdline.split()
    if not tokens:
        return False
    if tokens[0].startswith("-"):
        return tokens[0].lstrip("-").rsplit("/", 1)[-1] in _SHELLS
    if tokens[0].rsplit("/", 1)[-1] not in _SHELLS:
        return False
    for t in tokens[1:]:
        if not t.startswith("-"):
            return False            # an operand: the options are over
        if t == "--login" or _LOGIN_FLAG.fullmatch(t):
            return True
    return False


def _pane_fresh(evidence, age, profile_age):
    """``evidence`` = ``"<child|pane> <RUSTUP_HOME>:<~/.local/bin on PATH>"``
    from the pane's newest child, else the pane itself. ``/proc/<pid>/environ``
    is the env at exec, so a ``bash -l`` never shows the #1201 block it sourced;
    its child does (#1220, live on fohmixer). A child without the env is stale
    evidence however young the pane; with no child, the pane's age against
    ``~/.profile`` decides."""
    import cli_project_toolchain as toolchain
    src, _, env = evidence.partition(" ")
    rustup, _, local_bin = env.strip().rpartition(":")
    if rustup == toolchain.RUSTUP_HOME and local_bin == "1":
        return True
    if src == "child":
        return False
    return profile_age is not None and age.isdigit() and int(age) <= profile_age


def _age(s, key):
    try:
        return int(_one(s, "tmux", key))
    except ValueError:
        return None


def _is_claude(argv):
    """argv of a Claude Code process: the native ``claude`` binary, or an npm
    install's ``node …/claude`` / ``node …/cli.js``."""
    base = [a.rsplit("/", 1)[-1] for a in argv[:2]]
    return bool(base) and (base[0] == "claude" or (
        base[0] in ("node", "nodejs") and base[1:] in (["claude"], ["cli.js"])))


def _launcher_problem(pid, age, child, launcher_age, respawn):
    """#1267: a pane's ``claude`` must reach the launcher. A running claude
    child came through it iff its argv carries the launcher-only
    ``--dangerously-skip-permissions``; any other pane shell has the
    ``claude()`` function iff it started after the launcher landed in
    ``~/.bashrc`` (install's ``airuleset-launcher-since`` stamp, else the
    ``~/.bashrc`` mtime) — a busy pane (vim, a dev server) is no exception."""
    argv = child.split()
    if _is_claude(argv):
        if "--dangerously-skip-permissions" in argv:
            return None
        return ("pane %s runs claude not via the launcher (a bare binary or "
                "claude-plain: no -c, no peer channel) — end it, then %s"
                % (pid, respawn))
    if launcher_age is not None and age.isdigit() and int(age) > launcher_age:
        return ("pane %s started before ~/.bashrc got the claude() launcher "
                "(a typed claude runs the bare binary) — %s" % (pid, respawn))
    return None


def _pane_problems(s, respawn):
    """Every pane that is not a login shell, that runs without the #1201
    toolchain env (``_pane_fresh``: such a pane still runs its old PATH), or
    whose ``claude`` skips the launcher (``_launcher_problem``)."""
    out = []
    profile_age, launcher_age = _age(s, "profile_age"), _age(s, "launcher_age")
    tmux = s.get("tmux", {})
    env = dict((ln.split(" ", 1) + [""])[:2] for ln in tmux.get("paneenv") or [])
    child = dict((ln.split(" ", 1) + [""])[:2] for ln in tmux.get("panechild") or [])
    for line in tmux.get("pane") or []:
        pid, age, cmd = (line.split(" ", 2) + ["", ""])[:3]
        if not _is_login(cmd):
            out.append("pane %s is not a login shell (%s)" % (pid, cmd.strip()))
            continue
        if not _pane_fresh(env.get(pid, ""), age, profile_age):
            out.append("pane %s runs without the toolchain env (#1201 block) "
                       "— respawn it (`tmux respawn-pane -k -t <pane>` or "
                       "`exec bash -l` inside)" % pid)
        why = _launcher_problem(pid, age, child.get(pid, ""), launcher_age, respawn)
        if why:
            out.append(why)
    return out


def _cwd_problems(s, home, project_dir, respawn):
    """#1348: the launcher's ``claude -c`` continues the conversation of its
    cwd, so a pane (or its running child) outside the project dir starts a
    fresh one (pz-server's pre-declaration session sat in ``~``). ``/proc``
    gives the RESOLVED cwd, so the home is matched both as given and resolved;
    an unreadable cwd (a root child, a child that just exited) is no verdict."""
    if not project_dir or not home:
        return []
    wants = {os.path.normpath(os.path.join(h, project_dir))
             for h in (home, _one(s, "env", "realhome")) if h}
    out = []
    for line in s.get("tmux", {}).get("panecwd") or []:
        pid, cwd = (line.split(" ", 1) + [""])[:2]
        cwd = cwd.strip()
        if not cwd:
            continue
        gone = cwd.endswith(" (deleted)")
        if gone or not any(cwd == w or cwd.startswith(w + "/") for w in wants):
            out.append("pane %s runs in %s, outside the project dir %s, so "
                       "`claude -c` finds no conversation — %s"
                       % (pid, cwd, sorted(wants)[0], respawn))
    return out


class _Home:
    def __init__(self, home):
        self.home = home.rstrip("/")

    def outside(self, path):
        """True for a non-empty absolute path that is NOT in the home."""
        return (path.startswith("/") and bool(self.home)
                and path != self.home and not path.startswith(self.home + "/"))


def _check_tmux(account, spec, s, home):
    if not spec.get("tmux_session"):
        return False, "no tmux_session declared"
    if _one(s, "tmux", "session") != "yes":
        return False, "session %r is not running" % spec["tmux_session"]
    bad = []
    dc = _one(s, "tmux", "default_command")
    if dc and not _is_login(dc.replace("exec ", "")):
        bad.append("default-command %r is not a login shell" % dc)
    panes = s.get("tmux", {}).get("pane") or []
    if _one(s, "tmux", "launcher") != "yes":
        bad.append("~/.bashrc lacks the claude() launcher function — run "
                   "`airuleset.py install` as the account, then respawn the panes")
    login_rc = _one(s, "tmux", "loginrc").split()
    if login_rc[1:] == ["skips"]:
        bad.append("~/%s never sources ~/.bashrc, so a login pane has no claude() "
                   "launcher — source it there or remove the file" % login_rc[0])
    cwd = "/home/%s/%s" % (account, spec.get("project_dir") or "")
    respawn = "respawn: `tmux respawn-pane -k -t %s -c %s \"exec bash -l\"`" % (
        spec["tmux_session"], cwd.rstrip("/"))
    bad += _pane_problems(s, respawn)
    bad += _cwd_problems(s, home.home, spec.get("project_dir"), respawn)
    if not panes:
        bad.append("no pane")
    local_bin = home.home + "/.local/bin"
    if local_bin not in _one(s, "env", "path").split(":"):
        bad.append("the login PATH has no %s" % local_bin)
    if not _one(s, "claude", "which") or _one(s, "claude", "rc") != "0":
        bad.append("`claude --version` fails (which=%r)" % _one(s, "claude", "which"))
    if bad:
        return False, "; ".join(bad)
    return True, "%d login pane(s), ~/.local/bin on the login PATH, claude runs" % len(panes)


def _check_secret_sync(spec):
    """The request path needs the App token AND a DECLARED allow-list — an
    explicit empty ``repo_secrets: []`` is a declared "no CI secrets"."""
    if spec.get("repo_less") is True:
        return True, "n/a (repo_less: no repo to set CI secrets on, #1394)"
    if spec.get("github_app") is not True or "repo_secrets" not in spec:
        return False, ("no CI secret allow-list — declare github_app: True and "
                       "repo_secrets (the names, or [] for none) in "
                       "SERVICE_ACCOUNTS (#1199)")
    names = ", ".join(spec["repo_secrets"]) or "none (declared empty)"
    return True, "request path open on %s, allow-list: %s" % (spec["repo"], names)


def _outside_all(home, pairs):
    """The list of '<what> <path>' that are missing or inside the home."""
    return ["%s=%r" % (what, path) for what, path in pairs if not home.outside(path)]


def _check_ruff(s, home, pin=None):
    bad = _outside_all(home, [("ruff", _one(s, "ruff", "which"))])
    version = _one(s, "ruff", "version")
    if _one(s, "ruff", "rc") != "0":
        bad.append("`ruff --version` fails")
    elif pin and version.split()[-1:] != [pin]:
        bad.append("ruff is %r, the declared pin is %s (re-run the root "
                   "bootstrap)" % (version, pin))
    return (not bad), "; ".join(bad) or "%s = %s" % (version, _one(s, "ruff", "which"))


def _check_rust(s, home):
    if _one(s, "rust", "project") == "missing":
        return False, "the project checkout is missing"
    bad = _outside_all(home, [
        ("cargo", _one(s, "rust", "which_cargo")),
        ("rustfmt", _one(s, "rust", "which_rustfmt")),
        ("cargo-clippy", _one(s, "rust", "which_cargo-clippy")),
        ("RUSTUP_HOME", _one(s, "rust", "rustup_home")),
        ("rustup which rustfmt", _one(s, "rust", "rustfmt_real"))])
    for what in ("fmt", "clippy"):
        if _one(s, "rust", what + "_rc") != "0":
            bad.append("`cargo %s --version` fails in the checkout (its "
                       "toolchain is not in the shared rustup)" % what)
    return (not bad), "; ".join(bad) or "rustup home %s, cargo fmt + clippy run" % (
        _one(s, "rust", "rustup_home"))


def _check_playwright(s, home, pins=()):
    bad = _outside_all(home, [
        ("PLAYWRIGHT_BROWSERS_PATH", _one(s, "playwright", "env")),
        ("the MCP browsers marker (airuleset.py install as the account)",
         _one(s, "playwright", "marker"))])
    if _one(s, "playwright", "rc") != "0":
        bad.append("the pinned headless shell does not launch (bin=%r rc=%s)"
                   % (_one(s, "playwright", "bin"), _one(s, "playwright", "rc")))
    bad += _pin_problems(s, home, pins)
    return (not bad), "; ".join(bad) or "launched %s%s" % (
        _one(s, "playwright", "bin"),
        "; declared %s installed" % ", ".join(pins) if pins else "")


def _pin_problems(s, home, pins):
    """Each declared Playwright version: its dry run answered, named at least
    one browser dir, and every dir is complete and outside the home."""
    sec = s.get("pwpins", {})
    out = []
    for ver in pins:
        rcs = [v.split(" ", 1)[1] for v in sec.get("rc", []) if v.split(" ", 1)[0] == ver]
        dirs = {k: [v.split(" ", 1)[1] for v in sec.get(k, []) if v.split(" ", 1)[0] == ver]
                for k in ("ok", "missing")}
        if rcs != ["0"] or not (dirs["ok"] or dirs["missing"]):
            out.append("playwright %s: its install dry run failed (rc=%s)"
                       % (ver, ",".join(rcs) or "none"))
        out += ["playwright %s: %s is incomplete" % (ver, d) for d in dirs["missing"]]
        out += ["playwright %s: %s is in the home" % (ver, d)
                for d in dirs["ok"] if not home.outside(d)]
    return out


def _check_dups(s):
    dups = s.get("dups", {}).get("dup") or []
    if dups:
        return False, ("per-account toolchain copies left in the home: %s — "
                       "remove them once the shared tools resolve (#1201)"
                       % ", ".join("~/" + d for d in dups))
    return True, "no per-account toolchain copy"


def _check_git(spec, s):
    if not spec.get("repo"):
        return True, "n/a (no repo declared)"
    vis = _one(s, "git", "visibility").upper()
    email = _one(s, "git", "email")
    if vis in ("PRIVATE", "INTERNAL"):
        return True, "n/a (%s repo)" % vis.lower()
    if vis != "PUBLIC":
        return False, "cannot read the visibility of %s as the account" % spec["repo"]
    if not email.endswith(NOREPLY_SUFFIX):
        return False, ("public repo commits as %r, not the noreply identity "
                       "(#1196: airuleset.py install as the account)" % email)
    return True, "public repo commits as %s" % email


def _check_webterm(account, spec, s):
    import cli_account_bootstrap as bootstrap
    import cli_webterm
    import cli_webterm_profiles as profiles
    humans = sorted(spec.get("webterm_sessions") or {})
    if not humans:
        return True, "no webterm human declared"
    address = bootstrap.fleet_boxes().get(spec["host"])
    if address is None:
        return False, "host %r is not a fleet box" % spec["host"]
    bad = []
    for human in humans:
        want = spec["webterm_sessions"][human]["preferred"]
        inv = getattr(profiles, human + "_inventory", None)
        entries = [e for e in (inv() if inv else [])
                   if e.get("user") == account and e.get("host") == address
                   and e.get("preferred") == want]
        tabs = cli_webterm.WEBTERM_DASHBOARD_TABS.get(human)
        if not entries:
            bad.append("%s has no tab to %s@%s" % (human, account, spec["host"]))
        elif tabs is not None and entries[0]["id"] not in tabs:
            bad.append("%s's dashboard list lacks %r" % (human, entries[0]["id"]))
    try:
        forced = [k for k in bootstrap.desired_keys_for_service_account(account)
                  if k.startswith("restrict,")]
    except ValueError as e:
        forced, bad = [], bad + [str(e)]
    have = set(s.get("keys", {}).get("key") or [])
    missing = [k.split()[-1] for k in forced if k not in have]
    if missing:
        bad.append("authorized_keys lacks the forced-command line of %s "
                   "(re-run the root bootstrap)" % ", ".join(missing))
    return (not bad), "; ".join(bad) or "tabs for %s" % ", ".join(humans)


def _check_session(account, spec, s, no_transfer, old_sessions=({}, None)):
    n = _one(s, "session", "count")
    if n.isdigit() and int(n) > 0:
        return True, "%s conversation(s) in the account" % n
    if no_transfer:
        # #1462: the flag is a claim; an empty old checkout still has its conversation
        found, err = old_sessions
        if err:
            return False, ("--no-transfer: cannot prove newlevel holds no conversation "
                           "for this project (%s)" % err)
        if found:
            path = sorted(found)[0]
            return False, ("--no-transfer, but newlevel still holds %s: run `accounts "
                           "transfer-session %s --from-dir %s` on %s"
                           % (", ".join("%d conversation(s) for %s" % (c, p)
                                        for p, c in sorted(found.items())),
                              account, path, spec["host"]))
        return True, "n/a (--no-transfer: no conversation in newlevel either)"
    return False, ("no Claude conversation in the account — run `accounts "
                   "transfer-session %s --from-dir <old checkout>` on %s, or "
                   "pass --no-transfer for a project born here"
                   % (account, spec["host"]))


def _check_drop(account, s):
    """#1237: the base channels. A declared lane, the box's go-live marker
    equal to it, the lane live in the controller's go-live cache, and the
    account's filedrop server (`share`) active."""
    import cli_drop_gateway as gateway
    import cli_drop_golive as golive
    import cli_drop_lanes as lanes
    import cli_project_gh_token as gh_token
    try:
        remote = gh_token.account_target(account)
    except gh_token.MintError as e:
        return False, str(e)
    lane = gateway.DROP_LANES.get((lanes._nodename_for_entry(remote), account))
    if lane is None:
        return False, ("no drop lane declared — secret request / upload / share "
                       "refuse on the box (#1237)")
    bad = []
    marker = (_one(s, "drop", "marker_host"), _one(s, "drop", "marker_port"))
    if marker != (lane.host, str(lane.port)):
        bad.append("go-live marker missing or stale (%s:%s) — run push" % marker)
    if lane.host not in golive.read_golive_live_hosts():
        bad.append("%s not live in the controller's go-live cache (DNS/Access; "
                   "read on the controller) — run push there" % lane.host)
    node = lanes._nodename_for_entry(remote)
    key, ports = "%s/%s" % (node, account), lanes.read_drop_lanes_cache()
    same = sorted(k.partition("/")[2] for k, p in ports.items()
                  if key in ports and p == ports[key] and k != key and k.startswith(node + "/"))
    if same:   # #1573: the links of one lead into the other
        bad.append("file-drop port %s is also that of %s — run install there again" % (ports[key], ", ".join(same)))
    if lane.topology == "controller" and key not in ports:
        bad.append("no share route yet (filedrop port not harvested) — run push "
                   "again (#1238)")
    state = _one(s, "drop", "filedrop")
    if state != "active":
        bad.append("filedrop.service %r, not active — share has no server" % state)
    return (not bad), "; ".join(bad) or "%s live (secret / upload / share)" % lane.host


def read_claudy_file(name, *, run=None):
    """One claudy config file's text, read on the controller AS claudy
    (``sudo -n``: never a password prompt). Raises ``OSError`` on a refusal."""
    path = "%s/%s" % (CLAUDY_CONFIG_DIR, name)
    try:
        r = (run or subprocess.run)(["sudo", "-n", "-u", "claudy", "cat", path],
                                    capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        raise OSError("sudo -n -u claudy cat %s: %s" % (path, type(e).__name__))
    if r.returncode != 0:
        raise OSError("sudo -n -u claudy cat %s: rc=%d %s" % (
            path, r.returncode, (r.stderr or "").strip()[:200]))
    return r.stdout


def _claudy_registration(box, user, address, claudy_read, local=False):
    """Why claudy would NOT hand ``box`` a login, or ``[]``. claudy pushes
    credentials only to a box in BOTH ``hosts.json`` (where to ssh) and
    ``auto_switch.json`` (which boxes get a lease). Its ``local`` box needs
    no ssh, so only ``auto_switch.json`` counts for it (#1316)."""
    try:
        hosts = json.loads(claudy_read("hosts.json"))
        auto = json.loads(claudy_read("auto_switch.json"))
    except (OSError, ValueError) as e:
        return ["cannot read claudy's registration on this host (%s) — run "
                "verify on the controller" % e]
    bad = []
    entries = [e for e in (hosts if isinstance(hosts, list) else [])
               if isinstance(e, dict) and e.get("name") == box]
    if not local and not entries:
        bad.append("%s is not in claudy's hosts.json" % box)
    elif not local and len(entries) > 1:
        bad.append("%s has %d duplicate entries in claudy's hosts.json" % (
            box, len(entries)))
    elif not local and (entries[0].get("user"), entries[0].get("host")) != (user, address):
        bad.append("claudy's hosts.json entry %s points at %s@%s, not %s@%s" % (
            box, entries[0].get("user"), entries[0].get("host"), user, address))
    boxes = auto.get("boxes") if isinstance(auto, dict) else None
    if not any(isinstance(b, dict) and b.get("box") == box
               for b in (boxes if isinstance(boxes, list) else [])):
        bad.append("%s is not in claudy's auto_switch.json boxes" % box)
    if bad and local:
        bad.append("fix: add {box: %s, priority: 50} to %s/auto_switch.json "
                   "(claudy's local box, never a hosts.json row)" % (box, CLAUDY_CONFIG_DIR))
    elif bad:
        bad.append("fix: add it to both %s/hosts.json + auto_switch.json, same "
                   "shape as fohmixer@dev1 ({name, host, user, identity} + "
                   "{box, priority: 10})" % CLAUDY_CONFIG_DIR)
    return bad


def _check_login(account, spec, s, claudy_read):
    """#1267: songplayer/wall-bridge passed verify with no Claude login."""
    import cli_account_bootstrap as bootstrap
    bad = []
    if _one(s, "login", "creds") != "yes":
        bad.append("~/.claude/.credentials.json is missing or empty")
    email = _one(s, "login", "email")
    if not email:
        bad.append("~/.claude.json has no oauthAccount.emailAddress")
    local = account == CLAUDY_ACCOUNT
    box = CLAUDY_LOCAL_BOX if local else "%s@%s" % (account, spec["host"])
    address = bootstrap.fleet_boxes().get(spec["host"])
    if address is None:
        bad.append("host %r is not a fleet box (cli_account_bootstrap.fleet_boxes)"
                   % spec["host"])
    else:
        bad += _claudy_registration(box, account, address, claudy_read, local=local)
    return (not bad), "; ".join(bad) or "logged in as %s, %s leased by claudy%s" % (
        email, box, " (its local box)" if local else "")


def _check_rtprio(spec, s):
    """#1281: a new login carries the declared real-time limit."""
    want = spec.get("rtprio")
    got = _one(s, "rtprio", "hard")
    if want is None:
        return got == "0", "none declared, login has %s" % (got or "?")
    return got == str(want), "declared %s, login has %s" % (want, got or "?")


def _check_memory(spec, s):
    """#1416: the login's own user slice carries the declared share of RAM."""
    from cli_account_policy import MEMORY_MAX_PCT_DEFAULT
    pct = spec.get("memory_max_pct", MEMORY_MAX_PCT_DEFAULT)
    got, total = _one(s, "memory", "max"), _one(s, "memory", "total")
    if not got.isdigit() or not total.isdigit():
        return False, "slice memory.max is %r, want %d%% of RAM (re-run the bootstrap)" % (got or "?", pct)
    # systemd's base is physical pages, a hair above MemTotal (0.003 % on dev1)
    share = 100.0 * int(got) / (int(total) * 1024)
    high = _one(s, "memory", "high")
    if high != "max":   # #1447: a finite High throttles the slice into a livelock instead of an OOM kill
        return False, ("slice memory.high is %r, want max (no throttle band, #1447; re-run the bootstrap)"
                       % (high or "?"))
    return abs(share - pct) <= 0.2, "slice memory.max %.2f%% of RAM, declared %d%%" % (share, pct)


def _check_userns(spec, s):
    """#1337: a declared account can enter a user+net namespace through its
    copy; an undeclared one has no copy dir left behind."""
    present, rc = _one(s, "userns", "present"), _one(s, "userns", "rc")
    if spec.get("userns") is True:
        same = _one(s, "userns", "same")
        stale = "" if same == "yes" else "; the copy differs from /usr/bin/unshare (re-run the bootstrap)"
        return (rc == "0" and same == "yes"), (
            "declared, unshare --user --map-root-user --net rc=%s%s" % (rc or "?", stale))
    return present == "no", "none declared, copy dir %s" % (
        "absent" if present == "no" else "present" if present == "yes" else "?")


def _check_host_grants(spec, s):
    """#1282: the running account can use exactly what it declares."""
    want = spec.get("devices", [])
    got = sorted(x.strip() for x in (s.get("grants") or {}).get("writable", []))
    bad = [] if got == sorted(want) else [
        "declared %s, writable %s" % (want or "none", got or "none")]
    conn = spec.get("nic_noqueue")
    if conn and _one(s, "grants", "qdisc") != "noqueue":
        bad.append("%s on %s has qdisc %s" % (conn, _one(s, "grants", "dev") or "?",
                                              _one(s, "grants", "qdisc") or "?"))
    return (not bad), "; ".join(bad) or "devices %s, noqueue %s" % (
        ",".join(want) or "none", conn or "none")


def _check_handover(spec, s):
    """#1270: the file a new session starts from. Shape only: the supervisor
    reads the text before go-live."""
    doc = spec.get("handover")
    if not doc:
        return True, "not declared"
    if (s.get("handover") or {}).get("missing"):
        return False, "%s is missing in the checkout" % doc
    sizes = {}
    for row in (s.get("handover") or {}).get("section") or []:
        title, _, size = row.rpartition("|")
        sizes[title] = int(size) if size.isdigit() else 0
    bad = ["%s (%s)" % (t, "missing" if t not in sizes else "empty")
           for t in HANDOVER_SECTIONS if sizes.get(t, 0) < HANDOVER_MIN_CHARS]
    if bad:
        return False, "%s lacks: %s" % (doc, ", ".join(bad))
    return True, "%s has all %d sections" % (doc, len(HANDOVER_SECTIONS))


def evaluate(account, spec, sections, *, gh_rc, no_transfer=False,
             claudy_read=None, old_checkout=(True, "not checked"),
             old_session_counts=({}, None)):
    """``[(check, ok, detail)]`` in ``CHECKS`` order."""
    import cli_account_verify_reach as reach
    home = _Home(_one(sections, "env", "home") or "/home/" + account)
    s = sections
    ruff_pin, pw_pins = declared_pins(spec)
    if spec.get("github_app") is not True:
        gh = (False, "no github_app declared — the account has no repo token "
                     "and cannot file airuleset tickets (#1190/#1199)")
    else:
        gh = ((gh_rc == 0), "project-gh-token verify %s" % (
            "OK" if gh_rc == 0 else "FAILED (rc=%s, its own lines above)" % gh_rc))
    skip = (True, "skipped — toolchain: False declared (#1432)")
    no_tc = spec.get("toolchain") is False
    results = {
        "tmux": _check_tmux(account, spec, s, home),
        "gh-token": gh,
        "secret-sync": _check_secret_sync(spec),
        "ruff": skip if no_tc else _check_ruff(s, home, ruff_pin),
        "rust": skip if no_tc else _check_rust(s, home),
        "playwright": skip if no_tc else _check_playwright(s, home, sorted(pw_pins)),
        "home-duplicates": _check_dups(s),
        "git-identity": _check_git(spec, s),
        "webterm": _check_webterm(account, spec, s),
        "session": _check_session(account, spec, s, no_transfer, old_session_counts),
        "drop": _check_drop(account, s),
        "login": _check_login(account, spec, s, claudy_read or read_claudy_file),
        "handover": _check_handover(spec, s),
        "rtprio": _check_rtprio(spec, s),
        "memory": _check_memory(spec, s),
        "host-grants": _check_host_grants(spec, s),
        "userns": _check_userns(spec, s),
        "peer-issues": reach.check_peer_issues(account, s, spec.get("release_reads") or ()),
        "fleet-call": reach.check_fleet_call(spec, s, home.home),
        "privileged-keys": reach.check_privileged_keys(spec, s),
        "old-checkout": old_checkout,
    }
    return [(name,) + tuple(results[name]) for name in CHECKS]


def _ssh_probe(account, spec, run):
    """``(sections, error)`` — the probe's parsed output, or why it failed."""
    import cli_project_gh_token as gh_token
    import cli_remote
    try:
        remote = gh_token.account_target(account)
    except gh_token.MintError as e:
        return {}, str(e)
    prefix, _why = cli_remote._ssh_prefix(remote, True)
    if prefix is None:
        return {}, "%s has no pinned ssh identity" % remote["name"]
    try:
        r = run(prefix + ["%s@%s" % (remote["user"], remote["host"]),
                          "bash -lc %s" % shlex.quote(render_probe(account, spec))],
                input="", capture_output=True, text=True, timeout=PROBE_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as e:
        return {}, "ssh failed (%s)" % type(e).__name__
    sections = parse_probe(r.stdout)
    if r.returncode != 0 or "end" not in sections:
        return {}, "the probe did not complete (rc=%d): %s" % (
            r.returncode, (r.stderr or "").strip()[:200])
    return sections, None


def claude_project_key(path):
    """Claude Code's conversation dir name for a cwd: every non-alnum char -> `-`."""
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def _old_names(spec):
    """Where newlevel's checkouts of the project may have lain below ``~/devel``: by the names of its
    repositories, and in the folder it has today (resolume: ``newlevelmedia/resolume``)."""
    names = [r.split("/", 1)[1] for r in [spec.get("repo")] + list(spec.get("extra_repos") or []) if r]
    folder = (spec.get("project_dir") or "").strip("/")
    return list(dict.fromkeys(names + ([folder.split("/", 1)[1]] if folder.startswith("devel/") else [])))


def old_sessions(account, spec, run):
    """#1462: ``({old_path: n_conversations}, error)`` in the host's newlevel
    account for every path the project may have lived at (repo names and the
    project_dir leaf under ``~/devel``)."""
    import cli_fleet
    import cli_remote
    entry = next((h for h in cli_fleet.REMOTE_HOSTS
                  if h["name"] == spec["host"] and h.get("user") == "newlevel"), None)
    if entry is None:
        return {}, None
    names = _old_names(spec) + [(spec.get("project_dir") or account).rstrip("/").rsplit("/", 1)[-1]]
    paths = sorted({"/home/newlevel/devel/%s" % n for n in names})
    cmd = "; ".join('printf "%%s %%s\\n" %s "$(ls %s/*.jsonl 2>/dev/null | wc -l)"'
                    % (shlex.quote(p), shlex.quote("/home/newlevel/.claude/projects/"
                                                   + claude_project_key(p)))
                    for p in paths)
    prefix, _why = cli_remote._ssh_prefix(entry, False)
    try:
        r = run(prefix + ["newlevel@%s" % entry["host"], cmd], input="",
                capture_output=True, text=True, timeout=PROBE_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as e:
        return {}, "ssh failed (%s)" % type(e).__name__
    if r.returncode != 0:
        return {}, "ssh rc=%d" % r.returncode
    found = {}
    for line in r.stdout.splitlines():
        p, _, c = line.strip().rpartition(" ")
        if p in paths and c.isdigit() and int(c) > 0:
            found[p] = int(c)
    return found, None


def check_old_checkout(account, spec, run):
    """#1270: ``(ok, detail)`` for the checkouts a migration left in newlevel. A
    clone from GitHub carries no local branch, stash or ignored file."""
    import cli_fleet
    import cli_remote
    box = spec["host"]
    entry = next((h for h in cli_fleet.REMOTE_HOSTS
                  if h["name"] == box and h.get("user") == "newlevel"), None)
    if entry is None:
        return True, "no newlevel account on %s" % box
    prefix, _why = cli_remote._ssh_prefix(entry, False)     # dev2 logs in by password
    names = " ".join(shlex.quote(n) for n in _old_names(spec))
    cmd = 'for d in %s; do [ ! -e "$HOME/devel/$d" ] || echo "$d"; done' % names
    try:
        r = run(prefix + ["newlevel@%s" % entry["host"], cmd], input="",
                capture_output=True, text=True, timeout=PROBE_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as e:
        return False, "ssh failed (%s)" % type(e).__name__
    if r.returncode != 0:
        return False, "ssh rc=%d" % r.returncode
    left = r.stdout.split()
    if left:
        return False, ("still in newlevel ~/devel: %s. Save its branches and stashes "
                       "(git log --branches --not --remotes), then move it to an "
                       "archive" % ", ".join(left))
    return True, "none of %s in newlevel ~/devel" % names


def verify_account(account, *, run=None, gh_verify=None, no_transfer=False,
                   claudy_read=None):
    """Run every check AS ``account``; print one line each; 0 = all OK."""
    import cli_account_bootstrap as bootstrap
    if account not in bootstrap.SERVICE_ACCOUNTS:
        print("accounts verify: %r is not a declared project account (#1184 "
              "SERVICE_ACCOUNTS)" % (account,), file=sys.stderr)
        return 2
    spec = bootstrap.account_spec(account)
    run = run or subprocess.run
    if gh_verify is None:
        import cli_project_gh_token as gh_token

        def gh_verify(acct):
            return gh_token.verify_account(acct, run=run)
    gh_rc = gh_verify(account) if spec.get("github_app") is True else None
    sections, err = _ssh_probe(account, spec, run)
    old = check_old_checkout(account, spec, run) if spec.get("repo") else (True, "no repo")
    olds = old_sessions(account, spec, run) if no_transfer else ({}, None)
    results = evaluate(account, spec, sections, gh_rc=gh_rc, no_transfer=no_transfer,
                       claudy_read=claudy_read, old_checkout=old, old_session_counts=olds)
    remote = {"tmux", "ruff", "rust", "playwright", "home-duplicates",
              "git-identity", "webterm", "session", "drop", "login", "handover", "rtprio", "memory", "host-grants", "userns",
              "peer-issues", "fleet-call"}
    failed = 0
    for name, ok, detail in results:
        if err and name in remote:
            ok, detail = False, "ssh probe as %s failed: %s" % (account, err)
        failed += not ok
        print("accounts verify %s: %-15s %s — %s"
              % (account, name, "OK" if ok else "FAIL", detail))
    if failed:
        print("accounts verify %s: FAILED — %d of %d checks (#1201: the account "
              "is NOT live)" % (account, failed, len(results)), file=sys.stderr)
        return 1
    print("accounts verify %s: ALL %d CHECKS OK" % (account, len(results)))
    return 0
