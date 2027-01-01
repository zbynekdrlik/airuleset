"""The Claude Code mods airuleset ships, in `mods/`.

Claude Code loads a plugin folder it finds in `~/.claude/skills/` by itself, so
install only links them there.

- `agent-model` (#1509): the model of each subagent on its row in the agent
  panel. It replaces the deprecated `subagentStatusLine` setting: the step takes
  our setting and its script away. A setting that does not name our script is
  the user's own and stays (#1492).
- `goal-line` (#1522): a `/goal` line of ours in the wording that ended with an
  open question, sent again out of the prompt history, sets the line of today.
  It asks `cli_mods.py goal-line` for it, which answers for the project the session is in.
- `mask-failed` (#1665): the output of a FAILED call and the lines of a Monitor go
  through the hook `redact-vault-output.sh`; no settings hook may change those.
"""
import json
import os
import sys
from pathlib import Path

MODS = ("agent-model", "goal-line", "mask-failed")
KEY = "subagentStatusLine"
OLD_SHIM = "airuleset-subagent-statusline.sh"


def _link(name, repo_dir, claude_dir):
    source, link = Path(repo_dir) / "mods" / name, Path(claude_dir) / "skills" / name
    if link.is_symlink() and Path(os.readlink(link)) == source:
        return
    ours = link.is_symlink() and os.readlink(link).endswith("/mods/" + name)
    if os.path.lexists(link) and not ours:
        print("  Kept:      %s is not ours; the mod is not installed" % link)
        return
    link.unlink(missing_ok=True)
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(source)
    print("  Linked:    %s -> %s" % (link, source))


def _drop_setting(claude_dir, settings_path):
    path = Path(settings_path).resolve()
    if path.exists():
        settings = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(settings, dict) and OLD_SHIM in json.dumps(settings.get(KEY)):
            del settings[KEY]
            tmp = path.with_name(path.name + ".airuleset-tmp")
            tmp.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
            os.chmod(tmp, path.stat().st_mode & 0o777)
            os.replace(tmp, path)
            print("  settings.json: removed the deprecated %s" % KEY)
    (Path(claude_dir) / OLD_SHIM).unlink(missing_ok=True)


def install_step(repo_dir, claude_dir, settings_path):
    """False when a part failed; the caller then fails the install loudly."""
    ok = True
    for step, args in (*((_link, (name, repo_dir, claude_dir)) for name in MODS), (_drop_setting, (claude_dir, settings_path))):
        try:
            step(*args)
        except (OSError, ValueError) as e:
            print("  ⚠ mods: %s" % e, file=sys.stderr)
            ok = False
    return ok


if __name__ == "__main__" and sys.argv[1:] == ["goal-line"]:
    from cli_quals import _repo_root
    from watchdog.goal import _default_rearm_fn
    print(_default_rearm_fn(_repo_root() or os.getcwd())[0] or "")
