"""#1429: on a shared-stream box (subdev) the heavy-build hook also blocks the
JS/TS build and test toolchain (jest, tsc, eslint, npm ci, npm run build ...)
and local odoo test runs; they belong on dev2 or CI. Other box classes keep the
#778 set only. Node itself, MCP servers via npx and `npx playwright install`
stay allowed."""

import json
import os
import subprocess
import tempfile
from pathlib import Path
from unittest import TestCase, main

import cli_resource_guards as rg

HOOK = Path(__file__).resolve().parent.parent / "hooks" / "block-heavy-build-toolchain.sh"


def run(cmd, box_class="shared-stream"):
    payload = json.dumps({"tool_input": {"command": cmd}})
    with tempfile.TemporaryDirectory() as home:
        os.makedirs(os.path.join(home, ".claude"))
        with open(os.path.join(home, ".claude", "airuleset-box-class"), "w") as fh:
            fh.write(box_class + "\n")
        return subprocess.run(["bash", str(HOOK)], input=payload, capture_output=True,
                              text=True, env={**os.environ, "HOME": home})


BLOCKED = [
    "jest --ci",
    "cd frontline && npx jest --maxWorkers=2",
    "npx tsc --noEmit",
    "tsc --noEmit -p frontline",
    "npx eslint .",
    "eslint src",
    "npx vitest run",
    "npx expo export --platform web",
    "npm ci",
    "cd frontline && npm install",
    "npm i",
    "npm test",
    "npm run test -- --watch=false",
    "npm run build",
    "npm run lint",
    "npm run typecheck",
    "yarn install",
    "yarn test",
    "pnpm install",
    "pnpm run build",
    "timeout 600 npx jest",
    "bash -c 'npx tsc --noEmit'",
    "odoo-bin -d test --test-enable --stop-after-init",
    # review round 1: option-before-subcommand, exec forms, direct node runs
    "npm --prefix frontline ci",
    "npm -C frontline test",
    "npm --workspace app test",
    "npm run --prefix frontline build",
    "pnpm --filter web build",
    "yarn --cwd frontline test",
    "yarn workspace web build",
    "npm exec jest",
    "npm exec -- jest",
    "npm x tsc",
    "node node_modules/.bin/jest",
    "python3 odoo-bin -d test --test-enable",
    # review round 2
    "npm -w web run build",
    "npm --registry https://registry.npmjs.org ci",
    "npm --loglevel silent ci",
    "npm run test:e2e",
    "npm run build:web",
    "(cd frontline && npm ci)",
    "x=$(npm test)",
    "if npm test; then echo ok; fi",
    "npx playwright test",
    "npm test -- -g pattern",
]

ALLOWED = [
    "node --version",
    "npx -y @playwright/mcp@latest --headless",
    "npx playwright install chromium",
    "npm view react version",
    "npm ls --depth=0",
    "yarn --version",
    "yarn -v",
    "pnpm --version",
    "npm --version",
    "node server.js",
    "npm i --global=true some-cli",
    "npm run dev",
    "npm start",
    "pnpm -w --version",
    'gh issue comment 5 --body "ran \\`npm ci\\` on dev2"',
    "git status",
    "npx jest  # airuleset:heavy-build-ok one test file, owner asked",
    "echo 'npx jest is blocked here'",
]


class TestStreamBuildBlock(TestCase):
    def test_blocks_js_build_and_test_tooling_on_shared_stream(self):
        for cmd in BLOCKED:
            with self.subTest(cmd=cmd):
                r = run(cmd)
                self.assertEqual(r.returncode, 2, "expected BLOCK: %s\n%s" % (cmd, r.stderr))
                self.assertIn("dev2", r.stderr)
                self.assertIn("1429", r.stderr)

    def test_allows_node_mcp_and_light_commands(self):
        for cmd in ALLOWED:
            with self.subTest(cmd=cmd):
                r = run(cmd)
                self.assertEqual(r.returncode, 0, "expected ALLOW: %s\n%s" % (cmd, r.stderr))

    def test_other_box_classes_keep_the_778_set_only(self):
        for cls in ("controller", "gk", "workstation"):
            for cmd in ("npx jest", "npm ci", "tsc --noEmit"):
                with self.subTest(cls=cls, cmd=cmd):
                    self.assertEqual(run(cmd, cls).returncode, 0)

    def test_gradle_still_blocked_with_its_own_message(self):
        r = run("./gradlew assembleRelease")
        self.assertEqual(r.returncode, 2)
        self.assertIn("gradle", r.stderr)


class TestCpuQuota(TestCase):
    def test_stream_cpu_quota_is_four_cores(self):
        # #1429: with builds blocked a session + subagents fits in 4 of 8 vCPU;
        # one leak past the block leaves half the box to the other streams.
        self.assertEqual(rg.CPU_QUOTA_PCT, 400)


if __name__ == "__main__":
    main()
