"""#1522: a `/goal` line of ours in the wording that ended with an open question, sent again out of the
prompt history, sets the line of today. The mod `mods/goal-line` does it as the command runs."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import airuleset
import cli_mods
import goal_registry as registry

ROOT = Path(__file__).resolve().parent.parent
MOD = ROOT / "mods" / "goal-line"
# a copy: goal_lines_previous.json moves on with every change of a clause
OLD = (ROOT / "tests" / "fixtures" / "goal-line-retired-1522.txt").read_text(encoding="utf-8").strip().removeprefix("/goal ")
BEGINNING = "STOP CONDITIONS — the loop is DONE the moment EITHER holds"
NOW = registry.render_goal_line("full", None)

HARNESS = """
const { register } = await import(process.argv[1])
const [args, run] = JSON.parse(process.argv[2])
const hooks = [], calls = [], toasts = []
register((event, matcher, hook) => hooks.push({ event, matcher, hook }))
const $ = {
  process: { run: async (argv, init) => { calls.push(argv); if (run === null) throw new Error('timeout'); return run } },
  ui: { toast: text => toasts.push(text) },
}
const e = { command: 'goal', args, origin: { kind: 'composer' } }
const got = await hooks[0].hook($, e, async x => x)
console.log(JSON.stringify({ hooks: hooks.map(h => [h.event, h.matcher]), args: got.args, calls, toasts }))
"""


def goal(args, run=None):
    r = subprocess.run(["node", "--input-type=module", "-e", HARNESS, (MOD / "hooks" / "register.js").as_uri(),
                        json.dumps([args, run])], capture_output=True, text=True, timeout=30, check=True,
                       env={"PATH": os.environ["PATH"], "HOME": "/nonexistent"})
    return json.loads(r.stdout)


def said(line, code=0):
    return {"exitCode": code, "stdout": line + "\n", "stderr": ""}


@pytest.mark.parametrize("old", [OLD, BEGINNING + ", both checkable: (A) … Or stop after 200 turns.", " " + OLD.replace(" ", "\n", 5)])
def test_a_line_of_the_retired_wording_becomes_the_line_of_today(old):
    got = goal(old, said(NOW))
    assert got["hooks"] == [["command.run", {"command": "goal"}]]
    assert "/goal " + got["args"] == NOW
    assert len(got["calls"]) == 1
    (toast,) = got["toasts"]
    assert "dopíš" in toast                 # what the owner added to the old line is not in the new one


@pytest.mark.parametrize("args", ["", "clear", "all tests pass", "make EITHER of the two work",
                                  *(registry.render_goal_line(*v).removeprefix("/goal ") for v in registry.variant_specs())])
def test_any_other_goal_is_set_as_typed_and_costs_nothing(args):
    got = goal(args, said(NOW))
    assert (got["args"], got["calls"], got["toasts"]) == (args, [], [])


@pytest.mark.parametrize("run", [None, said("", 0), said(NOW, 1), said("None"), said("Traceback (most recent call last):")])
def test_without_the_line_of_today_the_typed_one_stays(run):
    got = goal(OLD, run)
    assert got["args"] == OLD
    (toast,) = got["toasts"]
    assert "/autopilot" in toast            # never silent: this goal ends with the first open question


@pytest.mark.parametrize("marker, folder", [("full", ""), ("fork-no-merge", ""), ("fork-no-merge", "src/deep")])
def test_the_command_of_the_mod_prints_the_line_of_the_project_it_runs_in(tmp_path, marker, folder):
    project = tmp_path / "project"
    (project / folder).mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    (project / "CLAUDE.md").write_text("<!-- airuleset:authority=%s -->\n" % marker)
    for link, target in (("devel/airuleset", ROOT), (".claude/skills/autopilot", ROOT / "skills" / "autopilot")):
        (tmp_path / link).parent.mkdir(parents=True)
        (tmp_path / link).symlink_to(target)
    argv = goal(OLD, said(NOW))["calls"][0]
    r = subprocess.run(argv, cwd=project / folder, capture_output=True, text=True, timeout=60, env={**os.environ, "HOME": str(tmp_path)})
    want = registry.render_goal_line(airuleset.resolve_authority(str(project)), None)
    assert (r.returncode, r.stdout.strip()) == (0, want), r.stderr


def test_the_mod_is_installed_beside_the_first_one(tmp_path):
    claude = tmp_path / ".claude"
    claude.mkdir()
    assert cli_mods.install_step(ROOT, claude, claude / "settings.json")
    for name in ("agent-model", "goal-line"):
        assert (claude / "skills" / name).resolve() == ROOT / "mods" / name
        manifest = json.loads((ROOT / "mods" / name / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        assert manifest["name"] == name
        (module,) = json.loads((ROOT / "mods" / name / "hooks" / "hooks.json").read_text(encoding="utf-8"))["modules"]
        assert (ROOT / "mods" / name / "hooks" / module).is_file()
    assert not {"agent-model", "goal-line"} & set(airuleset.check_skill_parity(claude / "skills")["extra"])


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
