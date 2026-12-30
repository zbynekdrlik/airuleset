"""#1636 — a session whose request Claude Code's safeguards refused gets no text from a machine.

songplayer, 30.12.2026: job 1 took the refusal for an outage and typed `continue` every few minutes. Each one was refused
again, sent the whole conversation again, and counted as the first try, because the text ends with a new request number.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import watchdog  # noqa: E402
from test_autocompact_thrash_1260 import THRASH_ENTRY, _FakeTmux  # noqa: E402
from test_autocompact_thrash_1260 import JobOneNeverContinuesAThrash as _Sweeps  # noqa: E402
from watchdog import thrash  # noqa: E402


def refused(n=1, **more):
    """The row as Claude Code 2.1.358 writes it."""
    text = ("API Error: Opus 5.6's safeguards flagged this message. Claude Code can't respond to this message with Opus 5.6.\n"
            "Request ID: req_011CiY1ZRQ%d\nMessage ID: msg_011CiY1ZRU%d" % (n, n))
    return {"type": "assistant", "isApiErrorMessage": True, "error": "invalid_request",
            "message": {"role": "assistant", "model": "<synthetic>", "stop_reason": "refusal", "content": [{"type": "text", "text": text}]}, **more}


def overloaded(n):
    return {"type": "assistant", "isApiErrorMessage": True, "message": {
        "role": "assistant", "content": [{"type": "text", "text": "API Error: 529 Overloaded. Request ID: req_01%d" % n}]}}


SAID = {"type": "user", "message": {"role": "user", "content": "continue"}}


class Sweeps(_Sweeps):
    test_thrash_stop_gets_no_continue_on_any_sweep = test_a_529_still_gets_its_continue = None

    def sweeps(self, *rows_of_each):
        """Run a sweep every five minutes; the transcript has one more row each time."""
        now, cwd, rows = 1_000_000, "/devel/app", []
        self.fake, self.logs = _FakeTmux("%5\tclaude\t" + cwd + "\n"), []
        for i, more in enumerate(rows_of_each):
            rows += more
            self._transcript(cwd, rows, 301, now + i * 310)
            self.logs += self.w.run_once(now=now + i * 310, **self._kw(self.fake))
        return self.fake.continues_sent()

    def test_a_refusal_gets_no_continue_and_one_line(self):
        self.assertEqual(self.sweeps([refused(1)], [], [], []), 0)
        self.assertEqual(len([ln for ln in self.logs if "refused" in ln]), 1, self.logs)
        self.assertEqual(self.sweeps([SAID, refused(2)], [SAID, refused(3)]), 0)

    def test_the_same_error_under_new_numbers_is_one_episode(self):
        # 300 s apart three times, then 600, 1200, ...: ten sweeps of 310 s, not ten tries
        self.assertEqual(self.sweeps(*[[SAID, overloaded(i)] for i in range(10)]), 5)


class Held(_Sweeps):
    test_thrash_stop_gets_no_continue_on_any_sweep = test_a_529_still_gets_its_continue = None

    def held(self, *rows):
        return thrash.held(self._transcript("/devel/app", rows, 1, 1_000_000))

    def test_nothing_else_is_typed_there_until_it_works_again(self):
        self.assertTrue(self.held(refused()))
        self.assertTrue(self.held(refused(), SAID))
        self.assertTrue(self.held(THRASH_ENTRY))
        self.assertFalse(self.held(refused(), SAID, {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Hotovo."}]}}))
        self.assertFalse(self.held(overloaded(1)))
        # only the row that stands last says it
        self.assertFalse(self.held(refused(), SAID, overloaded(1)))

    def test_the_words_of_the_text_are_not_what_counts(self):
        plain = refused()
        plain["message"]["content"][0]["text"] = "This one cannot be answered."
        self.assertTrue(self.held(plain))
        del plain["message"]["stop_reason"]
        self.assertFalse(self.held(plain))

    def test_the_notice_names_the_reason(self):
        for row, word in ((refused(), "odmietol"), (THRASH_ENTRY, "thrashing")):
            sent, tpath = [], self._transcript("/devel/app", [row], 1, 1_000_000)
            thrash.hold({}, "k", {}, "app", [], lambda text, **k: sent.append(text), None, "d", False, tpath)
            self.assertIn(word, sent[0])


class Texts(_Sweeps):
    test_thrash_stop_gets_no_continue_on_any_sweep = test_a_529_still_gets_its_continue = None

    def test_two_errors_are_compared_without_their_numbers(self):
        same = [watchdog.error_hash(e["message"]["content"][0]["text"]) for e in (overloaded(1), overloaded(2))]
        self.assertEqual(same[0], same[1])
        self.assertNotEqual(watchdog.error_hash("API Error: 529 Overloaded"), watchdog.error_hash("API Error: 500"))
