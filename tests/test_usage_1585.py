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
    (said("Bash", command="grep -n share airuleset.py; cat > note.md <<'EOF'\nrun python3 airuleset.py share\nEOF\npython3 airuleset.py notify x"), {"command:notify"}),
    (said("Read", file_path="/home/x/.claude/skills/autopilot/references/lane-recovery.md"), {"skill:autopilot"}),
    (said("Read", file_path="/home/x/.claude/rules/house-stack.md"), {"rule:house-stack"}),
    ({"type": "user", "timestamp": "2026-12-20T10:00:00Z", "message": {"content": "<command-message>autopilot</command-message>\n<command-name>/autopilot</command-name>"}},
     {"skill:autopilot"}),
    (seen(type="nested_memory", path="/home/x/devel/airuleset/rules/database-migrations.md", content={"type": "User"}), {"rule:database-migrations"}),
    (seen(type="nested_memory", path="/home/x/devel/app/.claude/rules/database-migrations.md", content={"type": "Project"}), set()),
    (seen(type="hook_additional_context", content=['<project-rule source="airuleset:mutation-testing" file="skills/mutation-testing/SKILL.md">\ntext']), {"skill:mutation-testing"}),
    (seen(type="hook_additional_context", content=['<project-rule source="airuleset:dante" file="rules/dante-naming.md">\ntext']), {"rule:dante-naming"}),
    (seen(type="hook_success", command="bash ~/devel/airuleset/hooks/pre-push-lint.sh", stdout="ruff: fine", stderr=""), {"hook:pre-push-lint"}),
    (seen(type="hook_success", command="bash ~/devel/airuleset/hooks/stop-check-ci.sh", stdout="", stderr=""), set()),
    (seen(type="hook_cancelled", command="bash ~/devel/airuleset/hooks/block-broad-pkill.sh"), {"late:block-broad-pkill"}),
    (seen(type="hook_non_blocking_error", command="bash ~/devel/airuleset/hooks/block-broad-pkill.sh", stderr="python3: not found"), set()),
    (seen(type="file", filename="tests/x.py", content='<project-rule source="airuleset:x" file="skills/odd/SKILL.md">'), set()),
    (seen(type="hook_blocking_error", blockingError={"blockingError": "no", "command": "bash ~/devel/airuleset/hooks/stop-check-status-marker.sh"}), {"hook:stop-check-status-marker"}),
    ({"type": "system", "subtype": "stop_hook_summary", "timestamp": "2026-12-20T10:00:00Z", "hookInfos": [{"command": "bash ~/devel/airuleset/hooks/stop-check-ci.sh"}],
      "hookErrors": ["[bash ~/devel/airuleset/hooks/stop-check-question-quality.sh]: no"]}, {"hook:stop-check-question-quality"}),
    ({"type": "user", "timestamp": "2026-12-20T10:00:00Z", "message": {"content": [{"type": "tool_result", "is_error": True, "content":
      "PreToolUse:Bash hook error: [bash ~/devel/airuleset/hooks/block-test-skips.sh]: refused"}]}}, {"hook:block-test-skips"}),
    ({"type": "user", "timestamp": "2026-12-20T10:00:00Z", "message": {"content": [{"type": "tool_result", "content":
      "a file that quotes PreToolUse:Bash hook error: [bash ~/devel/airuleset/hooks/block-test-skips.sh]: refused"}]}}, set()),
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
        for n, (record, proves) in enumerate(TRACES):
            with self.subTest(record=json.dumps(record)[:120]):
                self.session([record], project="-home-x-devel-app", name="one.jsonl")
                self.assertEqual(set(self.used()), proves)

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
        read, run = said("Read", file_path="/x/skills/plan-check/SKILL.md"), said("Bash", command="python3 airuleset.py push")
        self.session([read, run], project="-home-airuleset-devel-airuleset--claude-worktrees-a")
        self.assertEqual(self.used(), {"command:push": [1, "2026-12-20"]})

    def test_a_broken_line_and_a_broken_file_do_not_stop_it(self):
        self.session([TRACES[0][0]])
        with open(self.home + "/.claude/projects/-home-x-devel-app/a.jsonl", "a") as fh:
            fh.write('{"type":"user","x":"<command-name>\n[1, "<command-name>"]\n')
        whole = gzip.compress(os.urandom(9000))
        for name, data in (("cut", whole[:4000]), ("damaged", whole[:4000] + b"\0" * 40 + whole[4040:])):
            path = Path(self.home, ".claude/projects/-home-x-devel-app/%s.jsonl.gz" % name)
            path.write_bytes(data)
            os.utime(path, (NOW - DAY,) * 2)
        self.assertEqual(scan.scan(self.home, 90, NOW), ({"skill:plan-check": [1, "2026-12-20"]}, 1, 2))

    def test_the_full_copy_of_a_shortened_session_counts(self):
        self.session([TRACES[0][0]], name="a.jsonl.shrink-1766700000.gz")
        self.assertEqual(self.used(), {"skill:plan-check": [1, "2026-12-20"]})

    def test_a_memory_file_with_a_credential_is_named_without_it(self):
        memory = Path(self.home, ".claude/projects/-home-x-devel-app/memory")
        memory.mkdir(parents=True)
        value = "gho_" + "a1" * 18
        (memory / "deploy.md").write_text("the token is %s\n" % value)
        (memory / "plain.md").write_text("nothing here\n")
        Path(self.home, "devel").mkdir()
        Path(self.home, "devel/airuleset").symlink_to(REPO)
        found = scan.credentials(self.home)
        self.assertEqual(found, ["~/.claude/projects/-home-x-devel-app/memory/deploy.md (github-oauth)"])

    def test_it_runs_on_stdin_as_on_an_account(self):
        Path(self.home, "devel").mkdir()
        Path(self.home, "devel/airuleset").symlink_to(REPO)
        self.session([dict(TRACES[0][0], timestamp=time.strftime("%Y-%m-%dT10:00:00Z"))], age_days=0)
        os.utime(self.home + "/.claude/projects/-home-x-devel-app/a.jsonl")
        r = subprocess.run([sys.executable, "-", "90"], input=Path(scan.__file__).read_text(), capture_output=True, text=True, env={**os.environ, "HOME": self.home})
        self.assertEqual(r.returncode, 0, r.stderr)
        answer = json.loads(r.stdout)
        self.assertEqual((list(answer["used"]), answer["files"], answer["projects"], answer["credentials"]), (["skill:plan-check"], 1, [], []))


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
        self.assertEqual([f for f, _day in found[0]["own"]], [".claude/commands/resume.md", ".claude/rules/area.md", ".claude/settings.json", ".claude/skills/rig/SKILL.md"])
        self.assertEqual(found[0]["last"], time.strftime("%Y-%m-%d", time.gmtime()))

    def test_what_was_never_committed_counts_and_our_own_links_do_not(self):
        app = self.repo("app")
        self.commit(app, {"CLAUDE.md": "# app\n", ".gitignore": ".claude/\n"})
        (app / ".claude/rules").mkdir(parents=True)
        (app / ".claude/commands").mkdir()
        (app / ".claude/commands/mine.md").write_text("x")
        (app / ".claude/settings.local.json").write_text('{"permissions": {}}')
        (app / ".claude/rules/av-rig-services.md").symlink_to(REPO / "rules/av-rig-services.md")
        self.assertEqual([f for f, _day in scan.projects(self.home, 90)[0]["own"]], [".claude/commands/mine.md"])
        (app / ".claude/settings.local.json").write_text('{"hooks": {"Stop": [{"hooks": [{"command": "x"}]}]}}')
        self.assertEqual([f for f, _day in scan.projects(self.home, 90)[0]["own"]], [".claude/commands/mine.md", ".claude/settings.local.json"])


class Verdict(unittest.TestCase):

    def test_the_parts_come_from_the_files(self):
        found = u.parts(["skills/a/SKILL.md", "skills/a/references/x.md", "skills/b-deep/DEEP.md", "rules/r.md", "agents/w.md", "hooks/stop.sh", "hooks/lib-x.sh", "hooks/guard.py", "hooks/t.conf"],
                        'SUBCOMMANDS = {\n    "push": cmd_push,\n    "gk-watch": cmd_gk_watch,\n}\n')
        self.assertEqual(found, {"skill:a", "skill:b-deep", "rule:r", "agent:w", "hook:stop", "command:push", "command:gk-watch"})

    def test_shipped_compares_today_with_three_months_ago(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(u, "REPO", Path(d)):
            subprocess.run(["git", "init", "-q", d], check=True)
            for age, files in ((100, {"rules/old.md": "x", "airuleset.py": '"one": cmd_one, "two": cmd_two'}), (80, {"rules/young.md": "x", "hooks/new.sh": "x"})):
                for name, text in files.items():
                    Path(d, name).parent.mkdir(exist_ok=True)
                    Path(d, name).write_text(text)
                when = "%d +0000" % (time.time() - age * DAY)
                subprocess.run(["git", "-C", d, "add", "-A"], check=True)
                subprocess.run(["git", "-C", d, "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-qm", "x"], check=True,
                               env={**os.environ, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when})
            old = {"rule:old", "command:one", "command:two"}
            self.assertEqual(u.shipped(), (old | {"rule:young", "hook:new"}, old))

    def test_the_real_repository_has_all_kinds(self):
        found = u.parts([str(p.relative_to(REPO)) for f in u.FOLDERS for p in (REPO / f).rglob("*") if p.is_file()], (REPO / "airuleset.py").read_text())
        for part in ("skill:autopilot", "skill:gh-cli-recipes-deep", "rule:house-stack", "agent:autopilot-worker", "hook:stop-check-ci", "command:push", "command:publish-app"):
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
        self.argvs, self.busy = [], {}
        answers = {who: a if isinstance(a, Exception) else {"files": 1, "broken": 0, **a} for who, a in answers.items()}

        def run(argv, **kw):
            self.argvs.append(argv)
            self.assertLess(self.busy.setdefault(argv[-2].split("@")[-1], 0), 1, "one account at a time on a box")
            self.busy[argv[-2].split("@")[-1]] += 1
            time.sleep(0.02)
            self.busy[argv[-2].split("@")[-1]] -= 1
            self.assertIn("def scan(", kw["input"])
            who = next((a for a in argv if "@" in a and "=" not in a), "controller")
            if isinstance(answers.get(who), Exception):
                raise answers[who]
            return subprocess.CompletedProcess(argv, 0 if who in answers else 255, json.dumps(answers.get(who, "")), "")
        return u.collect(hosts, run)

    def test_accounts_are_added_up_and_a_silent_one_is_named(self):
        hosts = [account("10.0.0.1", "a@dev1"), account("10.0.0.1", "b@dev1"), account("10.0.0.2", "c@box"), account("10.0.0.2", "d@box")]
        answers = {"controller": {"used": {"skill:x": [1, "2026-12-01"]}, "files": 1, "projects": []},
                   "a@10.0.0.1": {"used": {"skill:x": [2, "2026-12-05"]}, "files": 1, "credentials": ["m.md (github-oauth)"], "projects": [{"project": "erp", "last": "2026-12-01", "own": [["f", "2026-11-01"]]}]},
                   "b@10.0.0.1": {"used": {"skill:x": [0, "2026-07-05"]}, "files": 1, "projects": [{"project": "erp", "last": "2026-12-09", "own": [["g", "2026-11-02"]]}]},
                   "c@10.0.0.2": {"used": {}, "files": 0, "projects": []}, "d@10.0.0.2": subprocess.TimeoutExpired("ssh", 1)}
        seen, read, silent = self.collect(answers, hosts)
        self.assertEqual(seen["used"], {"skill:x": (3, "2026-12-05")})
        self.assertEqual(seen["credentials"], ["a@dev1: m.md (github-oauth)"])
        self.assertEqual(seen["projects"], {"erp": {"last": "2026-12-09", "own": {"f": "2026-11-01", "g": "2026-11-02"}}})
        self.assertEqual((read, silent), (4, ["d@box"]))
        self.assertTrue(all("BatchMode=yes" in a for a in self.argvs if "ssh" in a))

    def test_too_many_silent_accounts_are_no_verdict(self):
        fine = {"used": {}, "projects": []}
        hosts = [account("10.0.0.%d" % n, "a@b%d" % n) for n in range(1, 8)]
        for silent, verdict in ((2, True), (3, False)):         # of 8 accounts with the controller
            answers = {"controller": fine, **{"a@10.0.0.%d" % n: fine for n in range(silent + 1, 8)}}
            if verdict:
                self.assertEqual(self.collect(answers, hosts)[2], ["a@b1", "a@b2"])
            else:
                with self.assertRaisesRegex(RuntimeError, "3 of 8 accounts gave no answer: a@b1, a@b2, a@b3"):
                    self.collect(answers, hosts)

    def test_an_account_whose_sessions_cannot_be_read_and_one_without_a_password_are_silent(self):
        import cli_remote
        hosts = [account("10.0.0.1", "a@dev1"), account("10.0.0.2", "c@box")] + [account("10.0.0.%d" % n, "a@b%d" % n) for n in range(3, 9)]
        answers = {"controller": {"used": {}, "projects": []}, "a@10.0.0.1": {"used": {}, "projects": [], "files": 1, "broken": 9},
                   **{"a@10.0.0.%d" % n: {"used": {}, "projects": []} for n in range(3, 9)}}
        real = cli_remote._ssh_prefix

        def prefix(host, need):
            if host["name"] == "c@box":
                raise OSError("no password file")
            return real(host, need)
        with mock.patch.object(cli_remote, "_ssh_prefix", prefix):
            self.assertEqual(self.collect(answers, hosts)[2], ["a@dev1", "c@box"])


class FakeGh:
    """The answers of ``gh`` for one title: an open ticket or none."""

    def __init__(self, open_number=None, title=None, upgraded=(), body=""):
        self.calls, self.open, self.title, self.upgraded, self.body = [], open_number, title, upgraded, body

    def __call__(self, argv, *a, **kw):
        if argv[1] == "view":
            return 0, json.dumps({"body": self.body})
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
        projects = {"erp": {"last": "", "own": {".claude/commands/resume.md": "", ".claude/commands/client-name.md": "", ".claude/skills/plan-check/SKILL.md": "", ".claude/settings.json": "",
                                                ".claude/rules/house-stack.md": "", ".claude/rules/plan-check.md": "", ".claude/hooks/read.sh": ""}},
                    "quiet": {"last": "", "own": {}}, "read": {"last": "", "own": {".claude/hooks/read.sh": ""}}, "a-client": {"last": "", "own": {".claude/commands/x.md": ""}}}
        lines = u.additions(projects, {"erp": [".claude/hooks/read.sh"], "read": [".claude/hooks/read.sh"]}, {"skill:plan-check", "rule:house-stack"}, {"erp", "quiet", "read"})
        self.assertEqual(lines, ["- [ ] erp: 2 command, 2 rule, 1 setting or import, 1 skill; the name of one of ours or of Claude Code: "
                                 "`.claude/commands/resume.md`, `.claude/rules/house-stack.md`, `.claude/skills/plan-check/SKILL.md`", "- [ ] 1 more, not public"])

    def test_the_public_names_come_from_the_public_registry(self):
        self.assertTrue({"songplayer", "presenter"} <= u.public_names())
        self.assertNotIn("montalu-report", u.public_names())

    def test_nothing_to_do_is_no_ticket(self):
        self.assertIsNone(u.body([], [], [], 0, "", "", 60, ["x@y"], TODAY))

    def test_the_text(self):
        text = u.body([("skill:mdreview", "2026-07-09"), ("hook:x", "")], [("block-y", 700)], ["- [ ] erp: 1 command"], 2, "app, erp", "claude-opus-5-6", 60, ["d@box"], TODAY)
        for line in ("- [ ] skill `mdreview`, last used 2026-07-09", "- [ ] hook `x`", "- [ ] erp: 1 command", "- [ ] `block-y`: 700 times", "## The managed model is now claude-opus-5-6",
                     "- [ ] 2 memory files hold what looks like a credential: it moves to the key store of its account"):
            self.assertIn(line, text.splitlines())
        self.assertIn("Not read, so a part used only there looks unused: d@box.", text)
        self.assertIn("not yet through it: app, erp", text)

    def review(self, last, gh, projects=None, **used):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(u, "RESULT", d + "/usage.json"):
            if last:
                Path(d, "usage.json").write_text(json.dumps(last))
            recent = projects or {"app": {"last": "2026-12-20", "own": {}}, "done": {"last": "2026-12-20", "own": {}}, "asleep": {"last": "2026-09-01", "own": {}}, "a-client": {"last": "2026-12-20", "own": {}}}
            seen = {"used": used, "projects": recent, "credentials": []}
            with mock.patch.object(u, "shipped", return_value=({"skill:a"}, {"skill:a"})), mock.patch.object(u, "collect", return_value=(seen, 3, [])), \
                    mock.patch.object(u, "public_names", return_value={"app", "done", "asleep"}), mock.patch.object(u, "managed_model", return_value="claude-opus-5-6"):
                said = u.review(gh, [], NOW, True)
            return said, json.loads(Path(d, "usage.json").read_text())

    def test_a_new_model_asks_for_the_projects_that_have_not_been_through_it(self):
        gh = FakeGh(upgraded=["sota-upgrade: zbynekdrlik/done, claude-opus-5-6[1m], 2026-12-25", "sota-upgrade: app, claude-opus-5-5, 2026-10-01"])
        said, kept = self.review({"model": "claude-opus-5-5", "when": 1}, gh, **{"skill:a": (1, "2026-12-20")})
        text = gh.calls[-1][gh.calls[-1].index("--body") + 1]
        self.assertTrue(text.rstrip().endswith("not yet through it: app, 1 more, not public"), text)
        self.assertEqual((said.split()[1], kept["model"], kept["when"]), ("create", "claude-opus-5-6", NOW))

    def test_the_same_model_and_everything_used_closes_the_ticket(self):
        gh = FakeGh(open_number=7, title=u.TITLE)
        said, _kept = self.review({"model": "claude-opus-5-6", "when": 1}, gh, **{"skill:a": (1, "2026-12-20")})
        self.assertEqual((said, gh.did()), ("ticket: close 7", ["close"]))

    def test_what_stood_on_a_closed_ticket_was_read_and_what_stands_on_an_open_one_stays(self):
        now = {"app": {"last": "2026-12-20", "own": {".claude/commands/new.md": "", ".claude/commands/seen.md": ""}}}
        last = {"model": "claude-opus-5-6", "when": 1, "new_model": True, "reviewed": {}, "projects": {"app": {"last": "", "own": {".claude/commands/seen.md": ""}}}}
        for number, commands, model in ((None, 1, False), (7, 2, True)):
            gh = FakeGh(open_number=number, title=u.TITLE)
            _said, kept = self.review(last, gh, projects=now, **{"skill:a": (1, "2026-12-20")})
            text = gh.calls[-1][gh.calls[-1].index("--body") + 1]
            self.assertIn("- [ ] app: %d command" % commands, text.splitlines())
            self.assertEqual(("## The managed model" in text, kept["new_model"]), (model, model))
            self.assertEqual(kept["reviewed"], {} if number else {"app": [".claude/commands/seen.md"]})

    def test_a_hook_that_is_cut_off_all_the_time_is_a_line(self):
        gh = FakeGh()
        self.review({"model": "claude-opus-5-6", "when": 1}, gh, **{"skill:a": (1, "2026-12-20"), "late:block-y": (u.LATE, "2026-12-20"), "late:block-z": (u.LATE - 1, "2026-12-20")})
        lines = gh.calls[-1][gh.calls[-1].index("--body") + 1].splitlines()
        self.assertEqual([x for x in lines if x.startswith("- [")], ["- [ ] `block-y`: %d times" % u.LATE])

    def test_what_was_ticked_stays_ticked_while_the_ticket_is_open(self):
        gh = FakeGh(open_number=7, title=u.TITLE, body="intro\n- [x] skill `a` — merged into b\n- [ ] skill `b`\n")
        text = u.ticked(gh, 7, "intro 2\n- [ ] skill `a`\n- [ ] skill `b`\n- [ ] skill `c`")
        self.assertEqual(text, "intro 2\n- [x] skill `a` — merged into b\n- [ ] skill `b`\n- [ ] skill `c`")
        _said, _kept = self.review({"model": "claude-opus-5-6", "when": 1}, gh)         # nobody used skill:a
        self.assertIn("- [x] skill `a` — merged into b", gh.calls[-1][gh.calls[-1].index("--body") + 1].splitlines())

    def test_a_damaged_result_file_is_no_review(self):
        for text in ("", "[]", '{"when": null, "model": "m"}', "{"):
            with tempfile.TemporaryDirectory() as d, mock.patch.object(u, "RESULT", d + "/usage.json"):
                Path(d, "usage.json").write_text(text)
                self.assertEqual(u.last_review(), {}, text)

    def test_only_ticket_files_it_and_the_command_uses_the_real_fleet(self):
        import cli_remote
        for argv, files in (([], False), (["--ticket"], True)):
            with mock.patch.object(u, "review", return_value="said") as review, mock.patch("sys.stdout"):
                u.main(argv)
            gh, hosts, _now, file_it = review.call_args.args
            self.assertEqual((gh, hosts, file_it), (disk_guard_exhausted.default_gh, cli_remote._deployable_hosts(), files))
        gh = FakeGh()
        with mock.patch.object(u, "shipped", return_value=({"skill:a"}, {"skill:a"})), mock.patch.object(u, "last_review", return_value={}), \
                mock.patch.object(u, "collect", return_value=({"used": {}, "projects": {}, "credentials": []}, 3, [])):
            self.assertIn("- [ ] skill `a`", u.review(gh, [], NOW, False))
        self.assertEqual(gh.did(), [])

    def test_a_ticket_that_cannot_be_written_leaves_no_result(self):
        def gh(argv, *a, **kw):
            return 1, "boom"
        with tempfile.TemporaryDirectory() as d, mock.patch.object(u, "RESULT", d + "/usage.json"), mock.patch.object(u, "shipped", return_value=(set(), set())), \
                mock.patch.object(u, "collect", return_value=({"used": {}, "projects": {}, "credentials": []}, 3, [])):
            with self.assertRaises(RuntimeError):
                u.review(gh, [], NOW, True)
            self.assertFalse(os.path.exists(d + "/usage.json"))


class Job(unittest.TestCase):

    def run_job(self, now, state, last, gh=None, here=True, saves=True, starts=(True, "started"), **kw):
        self.started, self.gh, self.saved = [], gh or FakeGh(), []

        def launch(*argv):
            self.started.append(argv)
            return starts

        def persist():
            self.saved.append(json.dumps(state))
            return saves
        with mock.patch.object(u, "managed_model", return_value="m1"):
            return job.run_job(now, state, persist, here=here, last=last, gh=self.gh, launch=launch, **kw)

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
        self.assertEqual(json.loads(self.saved[0])[job.STATE_KEY]["next"], NOW + 2 * DAY)
        self.assertEqual(self.run_job(NOW + DAY + 60, state, {"model": "m1", "when": NOW + 60}), [])
        self.run_job(NOW + 2 * DAY, state, {"model": "m1", "when": NOW + 60}, gh=FakeGh(open_number=8, title=job.FAILED))
        self.assertEqual((self.gh.did(), state), (["close"], {}))

    def test_a_state_that_cannot_be_saved_starts_nothing_and_a_failed_start_is_said(self):
        self.assertIn("cannot be saved", self.run_job(NOW, {}, {}, saves=False)[0])
        self.assertEqual(self.started, [])
        self.assertEqual(self.run_job(NOW, {}, {}, starts=(False, "systemd-run absent")), ["usage-review: systemd-run absent"])

    def test_the_unit_gets_two_hours(self):
        with mock.patch("watchdog.disk_guard_escalation.running_under_pytest", return_value=False), mock.patch.object(user_unit, "launch", return_value=(True, "started")) as launch:
            job._launch("x.py", "--ticket")
        self.assertEqual(launch.call_args.args, ("airuleset-usage-review", str(REPO), [sys.executable, "x.py", "--ticket"], 7200))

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
