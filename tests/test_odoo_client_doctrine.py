"""The facts a session needs from `skills/odoo-client-messaging/` stay in the text.

One table instead of a content lock per ticket. A row names the file, the section
and the facts it must state: a gate, a marker, a limit, a recipient. How the
sentence is written is free. Two parity tests tie the text to the code.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / "skills" / "odoo-client-messaging"

BOARD_FILES = ("client-board-tasks.md", "client-board-stages.md",
               "client-board-questions.md", "client-board-attachments.md")

FACTS = [
    ("SKILL.md", "## Order of work on a client message",
     ("read-with-attachments.md", "read-reactions.md", "ack-reaction.md",
      "React 👷", "before you file a ticket", "no interim workaround",
      "approval of its exact text", "handover-compose.md", "client-board-tasks.md")),
    ("SKILL.md", "## Acceptance markers on the GitHub ticket",
     ("Acceptance-thread:", "Discuss-thread: <channel-id>", "Acceptance-cited: msg <id>",
      "Acceptance-defer:", "Discuss-closed:", "Discuss-defer:")),

    ("client-board-tasks.md", "### 1. Task name", ("client's language", "without English")),
    ("client-board-tasks.md", "### 2. Description",
     ("2–4 plain sentences", "Je nasadené. (GitHub #N)", "channel ids", "version numbers")),
    ("client-board-tasks.md", "### 7. NO GitHub",
     ("github.com", "gates/clientbody.py", "GitHub ticket: #N", "airuleset:client-body-ok")),
    ("client-board-tasks.md", "### 9. ATOMIC tasks",
     ("new topic", "create a new task for it at once", "téma X pokračuje v úlohe Y")),
    ("client-board-tasks.md", "### 11. Stream account name",
     ("ZbynekAI <N>", "own odoo-erp task")),
    ("client-board-tasks.md", "### 12. Owner corrections", ("gk-request", "every stream")),
    ("client-board-tasks.md", "### 13. Posting mechanics",
     ("body_is_html=True", "read-back", "not from a browser", "not with an ad-hoc script",
      "not edited or deleted", "cleanup the owner orders", "recorded on the GitHub ticket")),
    ("client-board-tasks.md", "### 16. Meeting / decision outcome",
     ("each affected board task", "only on GitHub is not recorded", "plain Slovak",
      "no ticket numbers and no code", "mail.mt_note", "no e-mail to followers",
      "after the owner approved the text")),

    ("client-board-stages.md", "### 3. Handover chatter note",
     ("Verifikácia, Na overenie or Čaká", "**Čo**", "**Kde**", "**Čo skúsiť**", "**stačí 👍**",
      "client's PROD", "only what the reader can use now", "what they already used",
      "never delivered", "without mention anchors", "without `partner_ids`",
      "body_is_html=True", "odoo_post.py --handover", "Acceptance-thread:")),
    ("client-board-stages.md", "### 5. Assignee", ("no assignee", "`user_ids` empty")),
    ("client-board-stages.md", '### 6. "Done" stage',
     ("only after the client confirmed", "not on the stream's own judgment", "the owner moves it",
      "Acceptance-cited: msg <message_id> task <task_id>",
      "set by a stream account is not acceptance evidence", "the client's own stage move",
      "`meeting <recording id>`", "`issuecomment-<id>`", "Discord message URL")),
    ("client-board-stages.md", "### 14. Udalosť → fáza",
     ("at once on every client comment", "owner's approval", "V riešení + ticket (bounce)",
      "Požadujú sa zmeny (rule 4)", "Čaká with the handover note")),
    ("client-board-questions.md", "### 4. Client question",
     ("question stage", "full question", "one person per question")),
    ("client-board-questions.md", "### 8. Client answers",
     ("Nobody human answers on GitHub", "live in the Odoo task", "needs-answer")),
    ("client-board-questions.md", "### 10. Mixed communication",
     ("create a new task", "one line pointing to it")),

    ("client-board-attachments.md", "### 15. Prílohy",
     ("before you file a ticket from it or park it", "~/.claude/work-products/", "not `/tmp`",
      "Cite every attachment id", "only for what the attachments do not contain", "do not wait",
      "Prílohy: att <ids> prečítané (<hodnoty>)", "Prílohy: žiadne")),
    ("client-board-attachments.md", "## Where a task keeps attachments",
     ('["res_model", "=", "project.task"]', '["res_field", "=", False]',
      '["res_field", "!=", False]', "/web/(?:image|content)/", "three-part form",
      "attachment_ids", "base64.b64decode")),

    ("read-with-attachments.md", "# Reading a client Discuss message",
     ("equal to the text", "before you interpret the text", '"attachment_ids"', '"datas"',
      "base64.b64decode", "Read tool", "no browser needed")),
    ("read-reactions.md", "# Reading a client's REACTION",
     ("is a full answer", "clears `ops-wait`", "403", "base.group_user",
      "message_reactions_guarded", "company_base", "`partner_id` or `guest_id`", "404",
      "REFRESH-DEV-BOX-FROM-PROD: <stream>", "partner_id, guest_id FROM mail_message_reaction")),

    ("ack-reaction.md", "# Acknowledging a client message",
     ("before it files a ticket", "needs no owner approval", "is not a substitute",
      "👷", "👀", "ack_reaction_emoji(owner, tenant)", "ask airuleset to add the override",
      "message_reaction_guarded(message_id, content, action)", "message_reaction_add_guarded",
      "do not claim a reaction", "ack-pending", "Ack-reaction: msg <message_id> 👷",
      "Ack-reaction: pending — <reason>")),

    ("handover-compose.md", "# Composing the client handover proposal",
     ("every sub-dev stream", "the first handover, a reply, a question, a reminder",
      ".claude/rules/odoo-task-sync.md")),
    ("handover-compose.md", "## The owner approves the exact text of every message",
     ("complete proposal in the chat", "does not read tickets", "on its own line", "Vlákno: „",
      "/odoo/discuss?active_id=discuss.channel_", "`> ` quoted block", "teba pridám do vlákna",
      "One decision", "airuleset:owner-approved <when and where", "record it on the ticket",
      "Only two routine messages")),
    ("handover-compose.md", "## The thread",
     ("ends with the stream's number", "at most 30 characters", "without digits uses 1",
      "Discuss-thread: <channel-id>", "Discuss-ticket: #<N>", "One thread = one topic",
      "separate threads at the start", "its own name, binding and approval",
      "do not develop it there", "message id, author and date")),
    ("handover-compose.md", "## The text",
     ("First react to the client's last answer", "only in the first message of a thread",
      "Vykanie for everyone", "every client addressee gets a mention anchor",
      'class="o_mail_redirect"', 'data-oe-model="res.partner"', "silent control recipient",
      "without an anchor and never as the first name", "say in one sentence what the thing is",
      "its own deep link", "opened by you before sending", "Only what works now",
      "never delivered", "does not go to the client", "Potrebovali by sme od vás X",
      "No promises on the client's behalf", "last line of every message is `ZbynekAI <N>`")),
    ("handover-compose.md", "### Len minulé, overené udalosti",
     ("already happened", "GATEKEEPER-ACTION:", "read-back", "past tense",
      "airuleset:artifact-verified <")),
    ("handover-compose.md", "## Posting",
     ("body_is_html=True", "Never use an ad-hoc driver", "read-back",
      "block-discuss-thread-name.sh", "block-odoo-message-post-without-html.sh")),
    ("handover-compose.md", "## Before an acceptance message",
     ("before you reply or file the GitHub ticket", "origin thread", "source of truth, not Discuss",
      "no interim workaround", "gates/questionscope.py", "`Prod-transfer-status:` is `pending`",
      "needs-owner-action", "client's words", "`OUT #N`", "`FAIL` row", "gates/spec_question.py",
      "`Part of #E`", "airuleset.py decisions", "which are not", "needs-acceptance",
      "Introduction / Začíname", "links to the live section", "Návody: pripravujeme, #<ticket>",
      "gates/navody.py", "startup-guide.md")),
    ("handover-compose.md", "## Acceptance and closing",
     ("your judgment", "in the same cycle", "Acceptance-cited: vlákno", "Acceptance-defer: siblings",
      "`issuecomment-<id>`", "one factual reminder", "Acceptance-reminder: msg <id>",
      "3 working days", "Acceptance-tacit:", "template:final-reminder", "template:closing-note",
      "No other template name", "the last message there", "Discuss-closed: msg <id>",
      "does not post into client threads", "schedule_close_hide_guarded(channel_id, hours=None)",
      "disarm it explicitly", "active=False", "block-discuss-archive.sh")),

    # #1651: out of handover-compose.md, which has to fit into what Claude sees of a hook's text
    ("startup-guide.md", "# Štartovací Introduction v produkte",
     ("docs/<tenant>/navody-<oblasť>.html", "ir.attachment", "CSP", "Fully Kiosk", "OTP",
      "navody_url: NONE — #<ticket>", "gates/navody.py", "# airuleset:intro-link-ok")),
    ("posting-checks.md", "# Checks of a post to a client",
     ("airuleset:discuss-close-ok", "airuleset:discuss-archive-ok")),
]


def _norm(text):
    return " ".join(text.split())


def _section(text, heading):
    """From `heading` (a line prefix) to the next heading of the same or a higher level."""
    level = len(heading) - len(heading.lstrip("#"))
    lines, out, on, fence = text.splitlines(), [], False, False
    for line in lines:
        if line.startswith("```"):
            fence = not fence
        m = None if fence else re.match(r"(#+) ", line)
        if on and m and len(m.group(1)) <= level:
            break
        if line.startswith(heading):
            on = True
        if on:
            out.append(line)
    return "\n".join(out)


class TestFacts(unittest.TestCase):
    def test_every_section_states_its_facts(self):
        for name, heading, facts in FACTS:
            section = _norm(_section((DIR / name).read_text(encoding="utf-8"), heading))
            self.assertTrue(section, "%s has no section %r" % (name, heading))
            for fact in facts:
                with self.subTest(file=name, section=heading, fact=fact):
                    self.assertIn(fact, section)

    def test_board_files_name_no_removed_client(self):
        for name in BOARD_FILES:
            with self.subTest(file=name):
                self.assertNotIn("montalu", (DIR / name).read_text(encoding="utf-8").lower())

    def test_meeting_outcomes_point_at_rule_16(self):
        text = _norm((ROOT / "skills" / "meeting-analysis" / "SKILL.md").read_text(encoding="utf-8"))
        self.assertIn("client-board-tasks.md` rule 16", text)


class TestParityWithTheGates(unittest.TestCase):
    def test_every_marker_in_the_text_is_known_to_a_gate(self):
        code = "\n".join(p.read_text(encoding="utf-8") for g in ("hooks/*.sh", "gates/*.py", "*.py")
                         for p in ROOT.glob(g))
        markers = set()
        for path in DIR.glob("*.md"):
            markers |= set(re.findall(r"airuleset:[a-z]+(?:-[a-z]+)+", path.read_text(encoding="utf-8")))
        self.assertGreater(len(markers), 8)
        for marker in sorted(markers):
            with self.subTest(marker=marker):
                self.assertIn(marker, code)

    def test_the_text_names_every_marker_of_the_thread_gate(self):
        gate = (ROOT / "hooks" / "block-discuss-thread-name.sh").read_text(encoding="utf-8")
        text = "".join((DIR / f).read_text(encoding="utf-8") for f in ("handover-compose.md", "posting-checks.md"))
        for marker in sorted(set(re.findall(r"airuleset:(?:discuss-[a-z]+-ok|owner-approved|artifact-verified)", gate))):
            with self.subTest(marker=marker):
                self.assertIn(marker, text)


if __name__ == "__main__":
    unittest.main()
