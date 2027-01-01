"""#1333 — the house stack reaches the session at the moment a stack is chosen.

Owner, 21.11.2026: new projects keep starting on ad-hoc technology and must be
rebuilt. Root cause: the stack lived only in two ``paths:``-scoped rules
(``*.rs`` / ``Cargo.toml``), which never load in an empty repo or a JS project,
and one of them was not even in the install profile. This file locks the four
non-hook surfaces of the fix:

1. ONE rule body, ``rules/house-stack.md``, replacing the two old rules.
2. The always-on pointer in ``modules/quality/architecture-first.md``.
3. Situational trigger rows: ``test_house_stack_triggers_1333.py``.
4. ``onboard-project`` seed + audit: ``test_house_stack_audit_1333.py``.

The PreToolUse frontend-framework gate has its own file
(``test_frontend_gate_1333.py``).
"""

import os
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))

import airuleset  # noqa: E402

RULE = REPO / "rules" / "house-stack.md"
OLD_NAMES = ("rust-web-" + "stack", "rust-web-" + "tray")
MARKER = "<!-- airuleset:stack-exception <what> — <owner ref> -->"


def _norm(text):
    return " ".join(text.split())


# --------------------------------------------------------------------------- #
# 1) One rule body replaces the two old rules.
# --------------------------------------------------------------------------- #
class TestHouseStackRule(unittest.TestCase):
    def setUp(self):
        self.raw = RULE.read_text(encoding="utf-8")
        self.text = _norm(self.raw)

    def test_old_rule_files_are_gone(self):
        for name in OLD_NAMES:
            self.assertFalse((REPO / "rules" / (name + ".md")).exists(), name)

    def test_no_reference_to_the_old_rules_remains(self):
        hits = []
        for dirpath, dirnames, filenames in os.walk(REPO):
            dirnames[:] = [d for d in dirnames
                           if d not in (".git", "worktrees", "__pycache__",
                                        "node_modules", "target")]
            for fn in filenames:
                p = Path(dirpath) / fn
                if p.suffix not in (".md", ".py", ".sh", ".profile", ".conf",
                                    ".json", ".toml"):
                    continue
                try:
                    body = p.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                for name in OLD_NAMES:
                    if name + ".md" in body:
                        hits.append("%s: %s" % (p.relative_to(REPO), name))
        self.assertEqual(hits, [])

    def test_rule_is_installed_through_the_universal_profile(self):
        entries = airuleset.parse_profile(airuleset.UNIVERSAL_PROFILE)
        _modules, rules = airuleset.categorize_entries(entries)
        self.assertIn("rules/house-stack.md", rules)
        for name in OLD_NAMES:
            self.assertNotIn("rules/%s.md" % name, rules)

    def test_paths_cover_rust_and_web_files(self):
        self.assertTrue(self.raw.startswith("---\npaths:\n"))
        head = self.raw.split("---", 2)[1]
        globs = [ln.strip()[2:] for ln in head.splitlines() if ln.strip().startswith("- ")]
        # round 3/4 (I, 8): manifests only; index.html / *.rs / crates/** loaded the
        # whole rule on any read in a Rust or web project
        self.assertEqual(globs, ['"**/Cargo.toml"', '"**/Trunk.toml"'])

    def test_every_layer_is_pinned(self):
        for needle in (
                "Rust Cargo workspace", "`crates/<prefix>-*`",
                "axum + tokio", "`GET /api/status`", "WebSocket",
                "Leptos (latest 0.8.x) CSR → WASM", "built by Trunk", "PWA",
                "version visible on the dashboard",
                "`wstack-tray` (from `wstack`, by a git tag) in a `<prefix>-tray` crate",
                "`windows` crate Direct3D 11", "NDI between PCs, Spout inside one PC",
                "paced on vblank",
                "`cargo build --release --target x86_64-pc-windows-gnu`",
                "system-wide", "scheduled tasks",
                "`C:\\ProgramData\\<App>\\logs`"):
            self.assertIn(needle, self.text, needle)

    def test_reference_projects_are_named(self):
        for needle in ("fohmixer `crates/fohmixer-ui`",
                       "songplayer `sp-server` (`/api/v1/status` with the version, "
                       "WebSocket); fohmixer `fohmixer-hub` (`/api/version`, WebSocket)",
                       "intercom `tray` (`wstack-tray`); fohmixer `crates/fohmixer-tray` "
                       "(Tauri 2 tray, no window)",
                       "songplayer `sp-gpu`", "`wb-spout`", "`wb-scanout`",
                       "Spout senders"):
            self.assertIn(needle, self.text, needle)
        self.assertNotIn("iemmixer", self.text)

    # section -> what the rule states there (whitespace collapsed)
    FACTS = {
        "### House Stack": (
            "A new standalone app or deployable (a new repo, or a new deployable inside a "
            "house project) is built on this stack",
            "Read it before you choose any technology, in an empty repo too",
            "Its stack is the `stack` field of its row in "
            "airuleset's `projects-registry.json`",
            "Only airuleset sets that field",
            "A new repo of a kind that has a platform id follows that platform, and "
            "airuleset records its `stack` after onboarding",
            "maintained until its migration ticket lands; new features use the house stack "
            "or need the marker below",
            "where the user arranges controls or panels, a customizable UI (ARRANGE: "
            "reorder + hide/show, saved server-side)",
            "(ARRANGE: `crates/fohmixer-ui/src/behave/arrange_drag.rs` + "
            "`behave/arrange_edit.rs`)",
            "take versions from the \"Last reviewed\" cell, because the reference projects "
            "may be older",
            "Not a reference: wall-bridge's dashboard",
            "release artefacts come from the CI Windows runner; the local check is the dev1 "
            "cross-build",
            "`wstack-tray` (from `wstack`, by a git tag) in a `<prefix>-tray` crate; an app that is built with Tauri 2 uses its tray (no window needed)",
        ),
        "#### Exceptions": (
            "Another technology in a house project needs the owner's approval, recorded in "
            "the repo-root `CLAUDE.md` as `" + MARKER + "`",
            "`<what>` names one technology (React, askama, plain JavaScript, …), one marker "
            "each",
            "`<owner ref>` is the `#N` or GitHub URL where the owner approved it; never add "
            "the marker on your own judgement",
            "`## Stack` section only restates house rows; anything else in its Technology "
            "column needs the marker too",
            "a `package.json` Write or Edit that brings a new JS UI framework is refused",
            "after a package-manager command the repo is compared with the default branch, so "
            "committing does not make a framework allowed",
            "`stack-unpinned` (no known `stack`)",
            "one `stack-deviation` per technology without a marker: a JS framework, a "
            "template or UI crate (askama, tera, maud, yew, dioxus, sycamore, actix-web, "
            "warp, rocket, egui, iced, slint), hand-written JS outside a Trunk or WASM crate",
        ),
        "#### Stack evolution": (
            "**At every design step (`Architektúra:`)** check for each layer you touch",
            "from release notes, source, docs or benchmarks you read, not from memory",
            "neither use it silently nor stay silently on the weaker one",
            "(what, why it is better for this need, cost of moving, affected projects)",
            "on the one open airuleset ticket labelled `stack-proposal` + `needs-decision`",
            "`gh issue create -R zbynekdrlik/airuleset -l stack-proposal -l needs-decision`",
            "`Scope-gate: needs-user-decision`",
            "`Dedup-checked: label stack-proposal`",
            "`Requested by <owner>/<repo>#N`",
            "then `peer_send` it to airuleset",
            "`python3 ~/devel/airuleset/airuleset.py gk-request --repo zbynekdrlik/airuleset`",
            "Your design ticket links it and goes on with the current row; the owner decides",
            "airuleset updates the row and its \"Last reviewed\" cell, and each affected "
            "project gets an upgrade ticket",
            "adds a line with the reason under Considered; propose it again only with new "
            "evidence",
            "**Considered (rejected, with reason):**",
        ),
        "#### Web UI": (
            "Every web UI of a house app is Leptos compiled to WASM and served by axum",
            "excludes plain HTML/JS/CSS, React, Vue, Svelte, Angular, Yew, Dioxus, Sycamore, "
            "server-side templates (Tera, Askama, Maud) and htmx",
            "A small or simple dashboard is no exception",
            "`trunk build --release` gives a static `dist/`",
            "**SSR** (cargo-leptos on axum) only when the project needs server functions",
            "with `cargo test`, component behaviour with `wasm-bindgen-test`, and the user's "
            "workflow with Playwright against the running app, with zero console errors",
        ),
        "#### Tray": (
            "Every Rust app that serves a web UI and runs on a desktop machine (Windows or "
            "Linux) has a tray",
            "Both variants from the table are accepted",
            "**Exit:** ends the tray only; the service keeps running",
            "opts out in its `CLAUDE.md` with `<!-- airuleset:tray=n/a <reason> -->`",
        ),
    }

    def test_every_section_states_its_facts(self):
        sections = re.split(r"(?m)^(?=#{3,4} )", self.raw)
        for heading, facts in self.FACTS.items():
            found = [_norm(s) for s in sections if s.startswith(heading)]
            self.assertEqual(len(found), 1, heading)
            for fact in facts:
                with self.subTest(section=heading, fact=fact):
                    self.assertIn(fact, found[0])

    def test_the_shared_parts_name_registered_projects(self):
        """#1568 (owner 25.12.2026): the same parts were written again in every project."""
        import json
        part = self.raw.split("#### Shared parts", 1)[1].split("####", 1)[0]
        named = set(re.findall(r"`([a-z]+stack)`", part))
        known = {p["name"] for p in json.loads((REPO / "projects-registry.json").read_text(encoding="utf-8"))}
        self.assertEqual(len(named), 5)
        self.assertLessEqual(named, known)
        # the parts themselves are in the made list (#1651)
        listed = (REPO / "rules" / "stack-parts.md").read_text(encoding="utf-8")
        self.assertEqual(set(re.findall(r"(?m)^\*\*(\w+)\*\* v", listed)), named)
        self.assertIn("`~/.claude/rules/stack-parts.md`", part)
        self.assertIn("`Stack parts:`", part)

    def test_every_row_says_when_it_applies(self):
        rows = [ln for ln in self.raw.splitlines() if ln.startswith("| ")]
        self.assertEqual(rows[0].split("|")[2].strip(), "Applies when")
        applies = {r.split("|")[1].strip(): r.split("|")[2].strip()
                   for r in rows[2:]}
        self.assertEqual(applies["Tray"], "a desktop app (Windows or Linux)")
        self.assertEqual(applies["Service"], "an app that runs as a service or serves "
                         "a UI / API (not a CLI or library)")
        self.assertEqual(applies["Install"], "a Windows desktop app with a UI or video")
        self.assertEqual(applies["Graphics engine"], "a Windows app that renders video")
        self.assertIn("A headless Linux service uses the Workspace, Service and Web UI "
                      "rows.", self.text)

    # --- owner 21.11.: the stack is a living default, never a freeze ------ #
    def test_every_table_row_carries_a_last_reviewed_cell(self):
        rows = [ln for ln in self.raw.splitlines() if ln.startswith("| ")]
        self.assertEqual(rows[0].split("|")[-2].strip(), "Last reviewed")
        body = rows[1:]
        self.assertEqual(len(body), 7, body)
        for row in body:
            cell = row.split("|")[-2].strip()
            self.assertRegex(cell, r"^\d{1,2}\.\d{1,2}\.\d{4}", row)


# --------------------------------------------------------------------------- #
# 2) The always-on pointer: inside the framework-first bullet, one sentence.
# --------------------------------------------------------------------------- #
class TestArchitectureFirstPointer(unittest.TestCase):
    def test_architecture_module_points_at_the_house_stack(self):
        raw = (REPO / "modules" / "quality" / "architecture-first.md").read_text(encoding="utf-8")
        line = next(ln for ln in raw.splitlines() if "house-stack.md" in ln)
        for need in ("new standalone app", "owner approved", "keeps its stack"):
            self.assertIn(need, line)
        self.assertEqual(raw.count("house-stack.md"), 1)


if __name__ == "__main__":
    unittest.main()
