"""#1499: every Write|Edit trigger row stays linear in the payload size.

``inject-situational-rule.sh`` matches a Write/Edit against
``json.dumps(tool_input)``: one line, no real newline. A row that starts with an
unanchored ``(?=.*X)`` is retried at every offset and scans to the end each
time, so a 112 KB Write waited 33 s for three client-board rows (21.12.2026).
"""
import json
import random
import re
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONF = ROOT / "hooks" / "situational-triggers.conf"


def write_rows():
    rows = []
    for line in CONF.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = [p for p in line.split("\t") if p]
        if len(parts) in (4, 5) and (re.fullmatch(parts[1], "Write")
                                     or re.fullmatch(parts[1], "Edit")):
            rows.append(parts)
    return rows


def payload(size, extra=""):
    rnd = random.Random(1499)
    words = ("the hub audio stream buffer value file set move mixer scene restart latency "
             "client server message thread update status").split()
    lines = [" ".join(rnd.choice(words) for _ in range(12)) for _ in range(size // 70)]
    return json.dumps({"file_path": "/x/notes.md", "content": "\n".join(lines) + extra},
                      ensure_ascii=False)


class TestLinearRows(unittest.TestCase):
    def test_every_write_row_searches_200_kb_quickly(self):
        hay = payload(200_000)
        self.assertNotIn("\n", hay)
        for topic, _tool, pattern, *_ in write_rows():
            t = time.process_time()
            re.search(pattern, hay)
            self.assertLess(time.process_time() - t, 1.0, topic)

    def test_the_client_board_rows_still_fire_on_both_words(self):
        rows = {(r[0], r[2]) for r in write_rows() if r[0].startswith("odoo-client-board-")}
        pats = {t: p for t, p in rows}
        cases = {
            "odoo-client-board-stages": ("env['project.task'] ... stage_id", "stage_id only"),
            "odoo-client-board-questions": ("project_task needs-answer", "needs-answer only"),
            "odoo-client-board-attachments": ("project.task attachment_ids",
                                              "attachment_ids only"),
        }
        for topic, (both, one) in cases.items():
            rx = re.compile(pats[topic])
            self.assertTrue(rx.search(payload(20_000, "\n" + both)), topic)
            self.assertFalse(rx.search(payload(20_000, "\n" + one)), topic)


if __name__ == "__main__":
    unittest.main()
