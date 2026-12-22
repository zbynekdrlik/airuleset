"""The model of each subagent on its row in the agent panel (#538, #1509).

The badge is a Claude Code mod, `mods/agent-model`. Claude Code loads a plugin
folder it finds in `~/.claude/skills/` by itself, so install only links it there.
It replaces the `subagentStatusLine` setting, which Claude Code 2.1.355 calls
deprecated at every start: the step takes our setting and its script away. A
setting that does not name our script is the user's own and stays (#1492).
"""
import json
import os
import sys
from pathlib import Path

NAME = "agent-model"
KEY = "subagentStatusLine"
OLD_SHIM = "airuleset-subagent-statusline.sh"


def _link(repo_dir, claude_dir):
    source, link = Path(repo_dir) / "mods" / NAME, Path(claude_dir) / "skills" / NAME
    if link.is_symlink() and Path(os.readlink(link)) == source:
        return
    ours = link.is_symlink() and os.readlink(link).endswith("/mods/" + NAME)
    if os.path.lexists(link) and not ours:
        print("  Kept:      %s is not ours; no model badge on subagents" % link)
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
    for step, args in ((_link, (repo_dir, claude_dir)), (_drop_setting, (claude_dir, settings_path))):
        try:
            step(*args)
        except (OSError, ValueError) as e:
            print("  ⚠ agent model badge: %s" % e, file=sys.stderr)
            ok = False
    return ok
