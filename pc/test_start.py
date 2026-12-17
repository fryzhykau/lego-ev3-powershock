"""Starting a brick program: through the leJOS menu first, so its screen doesn't blink (no hardware)."""
import itertools
import unittest
from unittest.mock import patch

import ev3_brick as b


class StartTest(unittest.TestCase):
    def start(self, menu_reply, running):
        calls = []
        with patch.object(b, "menu", side_effect=lambda *a, **k: calls.append(("menu",) + a[1:]) or menu_reply), \
                patch.object(b, "_running", side_effect=lambda h, j: next(running)), \
                patch.object(b, "ssh", side_effect=lambda h, cmd, **k: calls.append(("ssh", cmd)) or ""), \
                patch.object(b, "MENU_START_S", 0.01), patch("time.sleep"):
            how = b._start("<brick address>", "powershock-wifi.jar")
        return how, calls

    def test_the_menu_starts_it_and_jrun_is_not_used(self):
        how, calls = self.start({"ok": True}, iter([False, True]))
        self.assertEqual(how, "menu")
        self.assertEqual(calls, [("menu", "run", "powershock-wifi")])  # the menu adds ".jar" itself

    def test_a_menu_that_never_answers_may_still_have_started_it(self):
        how, calls = self.start({"ok": False, "error": "leJOS menu didn't answer"}, iter([True]))
        self.assertEqual(how, "menu")
        self.assertFalse([c for c in calls if c[0] == "ssh"])

    def test_an_ignored_request_falls_back_to_jrun_once(self):
        how, calls = self.start({"ok": True}, itertools.repeat(False))
        self.assertEqual(how, "jrun")
        jrun = [c for c in calls if c[0] == "ssh"]
        self.assertEqual(len(jrun), 1)
        self.assertIn("jrun -jar powershock-wifi.jar", jrun[0][1])

    def test_the_process_search_cannot_find_itself(self):
        with patch.object(b, "ssh", return_value="") as ssh:
            self.assertFalse(b._running("<brick address>", "powershock-bt.jar"))
        self.assertIn("'powershock-b[t].jar'", ssh.call_args[0][1])
        self.assertNotIn("for d in", ssh.call_args[0][1])  # one grep, not one per process: too slow on the brick

    def test_a_brick_too_busy_to_answer_has_not_started_it_yet(self):
        with patch.object(b, "ssh", side_effect=b.BrickError("the brick didn't answer in 15 s")):
            self.assertFalse(b._running("<brick address>", "powershock-wifi.jar"))


if __name__ == "__main__":
    unittest.main()
