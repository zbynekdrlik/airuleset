"""#1585: what airuleset ships is used, or it goes. The scan of one account, the verdict, the ticket, the monthly job."""
import datetime as dt
import gzip
import inspect
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import cli_usage as u  # noqa: E402
import cli_usage_scan as scan  # noqa: E402
import watchdog  # noqa: E402
from watchdog import disk_guard_exhausted, user_unit  # noqa: E402
from watchdog import usage_review as job  # noqa: E402

NOW = dt.datetime(2026, 12, 26, 12, tzinfo=dt.timezone.utc).timestamp()
TODAY = dt.date(2026, 12, 26)
DAY = 86400


def said(name, **given):
    return {"type": "assistant", "timestamp": "2026-12-20T10:00:00Z", "message": {"content": [{"type": "tool_use", "name": name, "input": given}]}}


def seen(**attachment):
    return {"type": "attachment", "timestamp": "2026-12-20T10:00:00Z", "attachment": attachment}


# One record for every way a part leaves a trace, in the shapes of real sessions (Claude Code 2.1.355), and what it proves.
TRACES = [
    (said("Skill", skill="plan-check"), {"skill:plan-check"}),
    (said("Agent", subagent_type="autopilot-worker", prompt="x"), {"agent:autopilot-worker"}),
    (said("Bash", command="python3 ~/devel/airuleset/airuleset.py share /tmp/a.html"), {"command:share"}),
    (said("Read", file_path="/home/x/.claude/skills/autopilot/references/lane-recovery.md"), {"skill:autopilot"}),
    ({"type": "user", "timestamp": "2026-12-20T10:00:00Z", "message": {"content": "<command-message>autopilot</command-message>\n<command-name>/autopilot</command-name>"}},
     {"skill:autopilot"}),
    (seen(type="nested_memory", path="/home/x/devel/airuleset/rules/database-migrations.md", content={"type": "User"}), {"rule:database-migrations"}),
    (seen(type="nested_memory", path="/home/x/devel/app/.claude/rules/database-migrations.md", content={"type": "Project"}), set()),
    (seen(type="hook_additional_context", content=['<project-rule source="airuleset:mutation-testing" file="skills/mutation-testing/SKILL.md">\ntext']), {"skill:mutation-testing"}),
    (seen(type="hook_additional_context", content=['<project-rule source="airuleset:dante" file="rules/dante-naming.md">\ntext']), {"rule:dante-naming"}),
    (seen(type="hook_success", command="bash ~/devel/airuleset/hooks/pre-push-lint.sh", stdout="ruff: fine", stderr=""), {"hook:pre-push-lint"}),
    (seen(type="hook_success", command="bash ~/devel/airuleset/hooks/stop-check-ci.sh", stdout="", stderr=""), set()),
    (seen(type="hook_blocking_error", blockingError={"blockingError": "no", "command": "bash ~/devel/airuleset/hooks/stop-check-status-marker.sh"}), {"hook:stop-check-status-marker"}),
    ({"type": "system", "subtype": "stop_hook_summary", "timestamp": "2026-12-20T10:00:00Z", "hookInfos": [{"command": "bash ~/devel/airuleset/hooks/stop-check-ci.sh"}],
      "hookErrors": ["[bash ~/devel/airuleset/hooks/stop-check-question-quality.sh]: no"]}, {"hook:stop-check-question-quality"}),
    ({"type": "user", "timestamp": "2026-12-20T10:00:00Z", "message": {"content": [{"type": "tool_result", "is_error": True, "content":
      "PreToolUse:Bash hook error: [bash ~/devel/airuleset/hooks/block-test-skips.sh]: refused"}]}}, {"hook:block-test-skips"}),
    ({"type": "api-request-blob", "timestamp": "2026-12-20T10:00:00Z", "blob": '<project-rule source="airuleset:x" file="skills/odd/SKILL.md">'}, set()),
    ({"type": "user", "isCompactSummary": True, "timestamp": "2026-12-20T10:00:00Z", "message": {"content": "<command-name>/mdreview</command-name>"}}, set()),
]


class Scan(unittest.TestCase):

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.home)

    def session(self, records, project="-home-x-devel-app", name="a.jsonl", age_days=1):
        path = Path(self.home, ".claude/projects", project, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        text = "".join(json.dumps(r) + "\n" for r in records)
        path.write_bytes(gzip.compress(text.encode()) if name.endswith(".gz") else text.encode())
        os.utime(path, (NOW - age_days * DAY,) * 2)

    def used(self):
        return scan.scan(self.home, 90, NOW)[0]

    def test_every_kind_of_trace(self):
        for record, proves in TRACES:
            with self.subTest(record=json.dumps(record)[:120]):
                self.assertEqual({"%s:%s" % t for t in scan.traces(record, json.dumps(record))}, proves)

    def test_a_packed_session_counts(self):
        self.session([TRACES[0][0]], name="old.jsonl.gz")
        self.assertEqual(self.used(), {"skill:plan-check": [1, "2026-12-20"]})

    def test_what_is_older_than_the_window_does_not_count(self):
        early = dict(TRACES[0][0], timestamp="2026-09-01T10:00:00Z")
        self.session([early])                                       # an old record in a session that goes on
        self.session([TRACES[0][0]], name="b.jsonl", age_days=91)      # a session nobody touched since
        self.assertEqual(self.used(), {})

    def test_the_typed_history_knows_the_last_day_ever(self):
        Path(self.home, ".claude").mkdir()
        rows = [{"display": "/mdreview now", "timestamp": 1752000000000}, {"display": "/autopilot", "timestamp": int(NOW * 1000)}, {"display": "a /word inside", "timestamp": int(NOW * 1000)}]
        Path(self.home, ".claude/history.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        self.assertEqual(self.used(), {"skill:mdreview": [0, "2025-07-08"], "skill:autopilot": [1, "2026-12-26"]})

    def test_airulesets_own_work_on_a_skill_is_no_use_of_it(self):
        read, run = said("Read", file_path="/x/skills/architecture-check/SKILL.md"), said("Bash", command="airuleset.py push")
        self.session([read, run], project="-home-airuleset-devel-airuleset--claude-worktrees-a")
        self.assertEqual(self.used(), {"command:push": [1, "2026-12-20"]})

    def test_a_broken_line_and_a_broken_file_do_not_stop_it(self):
        self.session([TRACES[0][0]])
        with open(self.home + "/.claude/projects/-home-x-devel-app/a.jsonl", "a") as fh:
            fh.write('{"type":"user","x":"<command-name>\n[1, "<command-name>"]\n')
        Path(self.home, ".claude/projects/-home-x-devel-app/b.jsonl.gz").write_bytes(gzip.compress(b"x" * 9000)[:30])
        self.assertEqual(self.used(), {"skill:plan-check": [1, "2026-12-20"]})

    def test_it_runs_on_stdin_as_on_an_account(self):
        self.session([dict(TRACES[0][0], timestamp=time.strftime("%Y-%m-%dT10:00:00Z"))], age_days=0)
        os.utime(self.home + "/.claude/projects/-home-x-devel-app/a.jsonl")
        r = subprocess.run([sys.executable, "-", "90"], input=Path(scan.__file__).read_text(), capture_output=True, text=True, env={**os.environ, "HOME": self.home})
        self.assertEqual(r.returncode, 0, r.stderr)
        answer = json.loads(r.stdout)
        self.assertEqual((list(answer["used"]), answer["files"], answer["projects"]), (["skill:plan-check"], 1, []))


class Projects(unittest.TestCase):

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.home)

    def repo(self, name, owner="zbynekdrlik"):
        folder = Path(self.home, "devel", name)
        folder.mkdir(parents=True)
        for args in (["init", "-q"], ["remote", "add", "origin", "https://github.com/%s/%s.git" % (owner, name)]):
            subprocess.run(["git", "-C", str(folder), *args], check=True)
        return folder

    def commit(self, folder, files, age_days=0):
        for name, text in files.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(text)
        when = "%d +0000" % (time.time() - age_days * DAY)
        env = {**os.environ, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
        subprocess.run(["git", "-C", str(folder), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(folder), "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-qm", "x"], check=True, env=env)

    def test_what_a_project_added_to_its_own_claude_folder(self):
        app = self.repo("app")
        self.commit(app, {".claude/commands/old.md": "x", "CLAUDE.md": "# app\n"}, age_days=200)
        self.commit(app, {".claude/commands/resume.md": "x", ".claude/skills/rig/SKILL.md": "x", ".claude/skills/rig/more.md": "x", ".claude/rules/area.md": "x",
                          ".claude/settings.json": '{"hooks": {"Stop": [{"hooks": [{"command": "bash x.sh"}]}]}}', "src.py": "x"})
        self.repo("foreign", owner="someone")
        self.repo("airuleset")
        found = scan.projects(self.home, 90)
        self.assertEqual([p["project"] for p in found], ["app"])
        self.assertEqual([f for f, _day in found[0]["own"]], [".claude/commands/resume.md", ".claude/settings.json", ".claude/skills/rig/SKILL.md"])
        self.assertEqual(found[0]["last"], time.strftime("%Y-%m-%d", time.gmtime()))


class Verdict(unittest.TestCase):

    def test_the_parts_come_from_the_files(self):
        found = u.parts(["skills/a/SKILL.md", "skills/a/references/x.md", "skills/b-deep/DEEP.md", "rules/r.md", "agents/w.md", "hooks/stop.sh", "hooks/lib-x.sh", "hooks/guard.py", "hooks/t.conf"],
                        'SUBCOMMANDS = {\n    "push": cmd_push,\n    "gk-watch": cmd_gk_watch,\n}\n')
        self.assertEqual(found, {"skill:a", "skill:b-deep", "rule:r", "agent:w", "hook:stop", "command:push", "command:gk-watch"})

    def test_the_real_repository_has_all_kinds(self):
        found = u.parts([str(p.relative_to(REPO)) for f in u.FOLDERS for p in (REPO / f).rglob("*") if p.is_file()], (REPO / "airuleset.py").read_text())
        for part in ("skill:autopilot", "skill:gh-cli-recipes-deep", "rule:house-stack", "agent:autopilot-worker", "hook:stop-check-ci", "command:push"):
            self.assertIn(part, found)

    def test_unused_is_old_enough_not_used_and_not_kept(self):
        now, then = {"skill:a", "skill:b", "skill:new", "hook:guard", "hook:stale"}, {"skill:a", "skill:b", "skill:gone", "hook:guard", "hook:stale"}
        kept = {"hook:guard": ("2026-12-01", "deletes cannot be undone"), "hook:stale": ("2026-06-01", "a reason nobody read for half a year")}
        self.assertEqual(u.unused(now, then, {"skill:a": [3, "2026-12-20"], "skill:b": [0, "2026-07-09"]}, TODAY, kept), [("hook:stale", ""), ("skill:b", "2026-07-09")])

    def test_what_is_kept_exists_and_has_a_day_and_a_reason(self):
        there = u.parts([str(p.relative_to(REPO)) for f in u.FOLDERS for p in (REPO / f).rglob("*") if p.is_file()], (REPO / "airuleset.py").read_text())
        for part, (day, why) in u.KEPT.items():
            self.assertIn(part, there)
            self.assertLessEqual(dt.date.fromisoformat(day), dt.date.today())
            self.assertGreater(len(why.split()), 4, part)


def account(host, name, **more):
    return {"host": host, "user": name.split("@")[0], "name": name, "identity": "/k", **more}


class Collect(unittest.TestCase):

    def collect(self, answers, hosts):
        self.argvs = []

        def run(argv, **kw):
            self.argvs.append(argv)
            self.assertIn("def scan(", kw["input"])
            who = next((a for a in argv if "@" in a and "=" not in a), "controller")
            if isinstance(answers.get(who), Exception):
                raise answers[who]
            return subprocess.CompletedProcess(argv, 0 if who in answers else 255, json.dumps(answers.get(who, "")), "")
        return u.collect(hosts, run)

    def test_accounts_are_added_up_and_a_silent_one_is_named(self):
        hosts = [account("10.0.0.1", "a@dev1"), account("10.0.0.1", "b@dev1"), account("10.0.0.2", "c@box"), account("10.0.0.2", "d@box")]
        answers = {"controller": {"used": {"skill:x": [1, "2026-12-01"]}, "files": 1, "projects": []},
                   "a@10.0.0.1": {"used": {"skill:x": [2, "2026-12-05"]}, "files": 1, "projects": [{"project": "erp", "last": "2026-12-01", "own": [["f", "2026-11-01"]]}]},
                   "b@10.0.0.1": {"used": {"skill:x": [0, "2026-07-05"]}, "files": 1, "projects": [{"project": "erp", "last": "2026-12-09", "own": [["g", "2026-11-02"]]}]},
                   "c@10.0.0.2": {"used": {}, "files": 0, "projects": []}, "d@10.0.0.2": subprocess.TimeoutExpired("ssh", 1)}
        used, projects, read, silent = self.collect(answers, hosts)
        self.assertEqual(used, {"skill:x": (3, "2026-12-05")})
        self.assertEqual(projects, {"erp": {"last": "2026-12-09", "own": {"f": "2026-11-01", "g": "2026-11-02"}}})
        self.assertEqual((read, silent), (4, ["d@box"]))
        self.assertTrue(all("BatchMode=yes" in a for a in self.argvs if "ssh" in a))

    def test_too_many_silent_accounts_are_no_verdict(self):
        with self.assertRaisesRegex(RuntimeError, "2 of 3 accounts"):
            self.collect({"controller": {"used": {}, "projects": []}}, [account("10.0.0.1", "a@dev1"), account("10.0.0.2", "c@box")])


class FakeGh:
    """The answers of ``gh`` for one title: an open ticket or none."""

    def __init__(self, open_number=None, title=None, upgraded=()):
        self.calls, self.open, self.title, self.upgraded = [], open_number, title, upgraded

    def __call__(self, argv, *a, **kw):
        self.calls.append(list(argv))
        if argv[1] != "list":
            return 0, "https://github.com/zbynekdrlik/airuleset/issues/9\n"
        if any("sota-upgrade" in str(x) for x in argv):
            return 0, json.dumps([{"title": t} for t in self.upgraded])
        return 0, json.dumps([{"number": self.open, "title": self.title}] if self.open else [])

    def did(self):
        return [c[1] for c in self.calls if c[1] != "list"]


class Ticket(unittest.TestCase):

    def test_what_projects_added_is_counted_and_a_hidden_command_is_named(self):
        projects = {"erp": {"last": "", "own": {".claude/commands/resume.md": "", ".claude/commands/client-name.md": "", ".claude/skills/plan-check/SKILL.md": "", ".claude/settings.json": ""}},
                    "quiet": {"last": "", "own": {}}}
        lines = u.additions(projects, {"skill:plan-check", "rule:resume"})
        self.assertEqual(lines, ["- [ ] erp: 2 command, 1 setting or import, 1 skill; hides `/plan-check`, `/resume`"])

    def test_nothing_to_do_is_no_ticket(self):
        self.assertIsNone(u.body([], [], [], "", 60, ["x@y"], TODAY))

    def test_the_text(self):
        text = u.body([("skill:mdreview", "2026-07-09"), ("hook:x", "")], ["- [ ] erp: 1 command"], ["app", "erp"], "claude-opus-5-6", 60, ["d@box"], TODAY)
        for line in ("- [ ] skill `mdreview`, last used 2026-07-09", "- [ ] hook `x`", "- [ ] erp: 1 command", "## The managed model is now claude-opus-5-6"):
            self.assertIn(line, text.splitlines())
        self.assertIn("Not read, so a part used only there looks unused: d@box.", text)
        self.assertIn("not yet through it: app, erp", text)

    def review(self, last, gh, **used):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(u, "RESULT", d + "/usage.json"):
            if last:
                Path(d, "usage.json").write_text(json.dumps(last))
            recent = {"app": {"last": "2026-12-20", "own": {}}, "done": {"last": "2026-12-20", "own": {}}, "asleep": {"last": "2026-09-01", "own": {}}}
            with mock.patch.object(u, "shipped", return_value=({"skill:a"}, {"skill:a"})), mock.patch.object(u, "collect", return_value=(used, recent, 3, [])), \
                    mock.patch.object(u, "managed_model", return_value="claude-opus-5-6"):
                said = u.review(gh, [], NOW, True)
            return said, json.loads(Path(d, "usage.json").read_text())

    def test_a_new_model_asks_for_the_projects_that_have_not_been_through_it(self):
        gh = FakeGh(upgraded=["sota-upgrade: done, claude-opus-5-6, 2026-12-25", "sota-upgrade: app, claude-opus-5-5, 2026-10-01"])
        said, kept = self.review({"model": "claude-opus-5-5", "when": 1}, gh, **{"skill:a": (1, "2026-12-20")})
        text = gh.calls[-1][gh.calls[-1].index("--body") + 1]
        self.assertTrue(text.rstrip().endswith("not yet through it: app"), text)
        self.assertEqual((said.split()[1], kept["model"], kept["when"]), ("create", "claude-opus-5-6", NOW))

    def test_the_same_model_and_everything_used_closes_the_ticket(self):
        gh = FakeGh(open_number=7, title=u.TITLE)
        said, _kept = self.review({"model": "claude-opus-5-6", "when": 1}, gh, **{"skill:a": (1, "2026-12-20")})
        self.assertEqual((said, gh.did()), ("ticket: close 7", ["close"]))

    def test_a_ticket_that_cannot_be_written_leaves_no_result(self):
        def gh(argv, *a, **kw):
            return 1, "boom"
        with tempfile.TemporaryDirectory() as d, mock.patch.object(u, "RESULT", d + "/usage.json"), mock.patch.object(u, "shipped", return_value=(set(), set())), \
                mock.patch.object(u, "collect", return_value=({}, {}, 3, [])):
            with self.assertRaises(RuntimeError):
                u.review(gh, [], NOW, True)
            self.assertFalse(os.path.exists(d + "/usage.json"))


class Job(unittest.TestCase):

    def run_job(self, now, state, last, gh=None, here=True, **kw):
        self.started, self.gh, self.saved = [], gh or FakeGh(), []

        def launch(*argv):
            self.started.append(argv)
            return True, "started"
        with mock.patch.object(u, "managed_model", return_value="m1"):
            return job.run_job(now, state, lambda: self.saved.append(json.dumps(state)), here=here, last=last, gh=self.gh, launch=launch, **kw)

    def test_once_a_month_and_on_a_new_model(self):
        for last, starts in (({}, 1), ({"model": "m1", "when": NOW - 29 * DAY}, 0), ({"model": "m1", "when": NOW - 31 * DAY}, 1), ({"model": "m0", "when": NOW}, 1)):
            with self.subTest(last=last):
                self.run_job(NOW, {}, last)
                self.assertEqual(len(self.started), starts)
                if starts:
                    self.assertEqual(self.started[0][1:], ("--ticket",))
                    self.assertTrue(os.path.exists(self.started[0][0]))

    def test_only_on_the_controller(self):
        self.assertEqual((self.run_job(NOW, {}, {}, here=False), self.started), ([], []))

    def test_one_try_a_day_and_the_state_is_saved_first(self):
        state = {}
        self.run_job(NOW, state, {})
        self.assertEqual(json.loads(self.saved[0])[job.STATE_KEY], {"since": NOW, "next": NOW + DAY})
        self.run_job(NOW + 60, state, {})
        self.assertEqual(self.started, [])
        self.run_job(NOW + DAY, state, {})
        self.assertEqual((len(self.started), self.gh.did()), (1, []))

    def test_three_days_of_silence_are_a_ticket_and_the_next_result_closes_it(self):
        state = {job.STATE_KEY: {"since": NOW, "next": NOW}}
        said = self.run_job(NOW + 3 * DAY, state, {"model": "m1", "when": NOW - 40 * DAY})
        self.assertEqual(self.gh.did(), ["create"])
        self.assertIn(job.FAILED, self.gh.calls[-1])
        self.assertEqual(len(self.started), 1, said)
        self.run_job(NOW + 4 * DAY, state, {"model": "m1", "when": NOW + 3 * DAY + 600}, gh=FakeGh(open_number=8, title=job.FAILED))
        self.assertEqual((self.gh.did(), state, self.started), (["close"], {}, []))

    def test_a_ticket_that_did_not_close_is_closed_the_next_day(self):
        state = {job.STATE_KEY: {"since": NOW, "next": NOW}}
        with self.assertRaises(RuntimeError):
            self.run_job(NOW + DAY, state, {"model": "m1", "when": NOW + 60}, gh=lambda *a, **k: (1, "boom"))
        self.assertIn(job.STATE_KEY, state)
        self.assertEqual(self.run_job(NOW + DAY + 60, state, {"model": "m1", "when": NOW + 60}), [])
        self.run_job(NOW + 2 * DAY, state, {"model": "m1", "when": NOW + 60}, gh=FakeGh(open_number=8, title=job.FAILED))
        self.assertEqual((self.gh.did(), state), (["close"], {}))

    def test_a_dry_run_changes_nothing(self):
        state = {}
        self.assertEqual(len(self.run_job(NOW, state, {}, dry_run=True)), 1)
        self.assertEqual((state, self.started, self.saved), ({}, [], []))

    def test_run_once_reaches_it_and_the_watchdog_switches_it_on(self):
        import airuleset
        self.assertIn("usage_review_enabled=True", inspect.getsource(airuleset.cmd_watchdog))
        for enabled, wanted in ((True, 1), (False, 0)):
            units = []
            with tempfile.TemporaryDirectory() as d, mock.patch.object(u, "RESULT", d + "/usage.json"), mock.patch.object(disk_guard_exhausted, "default_gh", FakeGh()), \
                    mock.patch("cli_controller_tunnel.is_controller_account", return_value=True), \
                    mock.patch("watchdog.disk_guard_escalation.running_under_pytest", return_value=False), \
                    mock.patch.object(user_unit, "launch", lambda *a, **k: units.append(a) or (True, "started")):
                for at in (NOW, NOW + 600):
                    watchdog.run_once(now=at, run=lambda *_a, **_k: "", send_fn=lambda *_a, **_k: None, projects_dir=Path(d) / "p", state_path=Path(d) / "s.json",
                                      pending_prefix=d + "/pending-", burn_snapshot_path=Path(d) / "snap.jsonl", usage_review_enabled=enabled)
            self.assertEqual([(x[0], x[2][-1]) for x in units], [("airuleset-usage-review", "--ticket")] * wanted)


class TheOldAuditIsGone(unittest.TestCase):

    def test_no_file_and_no_mention(self):
        for name in ("skills/mdreview", "skills/architecture-check", "cli_mdreview_audit.py", "cli_target_governance.py", "cli_skill_usage.py", "watchdog/mdreview_cadence.py"):
            self.assertFalse((REPO / name).exists(), name)
        words = ("mdreview", "architecture-check", "cli_skill_usage", "skill-usage", "cli_target_governance")
        listed = subprocess.run(["git", "-C", str(REPO), "grep", "-lE", "|".join(words), "--", ":!docs", ":!audits", ":!.claude/rules-reference", ":!tests/test_usage_1585.py", ":!tests/test_unused_parts_gone_1585.py"],
                                capture_output=True, text=True).stdout.split()
        self.assertEqual(listed, [])


if __name__ == "__main__":
    unittest.main()
