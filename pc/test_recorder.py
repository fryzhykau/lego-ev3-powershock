"""Drive recordings (pc/recorder.py): the files on their own, then a drive on the practice brick."""
import json
import os
import tempfile
import time
import unittest

import ev3_console as c
import mapping
import recorder


def read(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(x) for x in f]


class RecorderTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def files(self):
        return sorted(n for n in os.listdir(self.dir) if n.endswith(".jsonl")) if os.path.isdir(self.dir) else []

    def test_one_file_per_drive_with_a_header_lines_and_why_it_stopped(self):
        r = recorder.Recorder(self.dir)
        r.line({"kind": "tick", "x": 1})  # no drive yet: nothing
        r.start({"floor": "carpet", "controls": {"name": "car"}})
        r.line({"kind": "tick", "x": 2})
        r.event("drive-check", ok=True)
        r.stop("Stop pressed")
        r.line({"kind": "tick", "x": 3})  # after the drive: nothing
        r.flush()
        (name,) = self.files()
        lines = read(os.path.join(self.dir, name))
        self.assertEqual([x["kind"] for x in lines], ["start", "tick", "event", "stop"])
        self.assertEqual((lines[0]["floor"], lines[0]["format"]), ("carpet", recorder.FORMAT))
        self.assertEqual(lines[1]["x"], 2)
        self.assertEqual(lines[2]["what"], "drive-check")
        self.assertEqual(lines[3]["why"], "Stop pressed")
        self.assertTrue(all(x["t"] >= 0 for x in lines[1:]))
        st = r.status()
        self.assertEqual((st["now"], st["files"]), (None, 1))
        self.assertGreater(st["bytes"], 50)

    def test_a_long_drive_goes_on_in_a_new_file(self):
        r = recorder.Recorder(self.dir, file_max=300)
        r.start({"floor": "tiles"})
        for i in range(20):
            r.line({"kind": "tick", "i": i, "pad": "x" * 40})
        r.stop("Motors off")
        r.flush()
        names = self.files()
        self.assertGreater(len(names), 1)
        later = read(os.path.join(self.dir, names[1]))
        self.assertEqual((later[0]["kind"], later[0]["floor"], later[0]["part"]), ("start", "tiles", 1))
        ticks = [x["i"] for n in names for x in read(os.path.join(self.dir, n)) if x["kind"] == "tick"]
        self.assertEqual(sorted(ticks), list(range(20)))  # nothing lost between the files

    def test_the_oldest_recordings_go_when_the_folder_is_full(self):
        for n in ("2026-01-01_00-00-00.jsonl", "2026-01-02_00-00-00.jsonl"):
            with open(os.path.join(self.dir, n), "w") as f:
                f.write("x" * 1000)
        r = recorder.Recorder(self.dir, folder_max=1500)
        r.start({})
        r.stop("Motors off")
        r.flush()
        names = self.files()
        self.assertNotIn("2026-01-01_00-00-00.jsonl", names)
        self.assertIn("2026-01-02_00-00-00.jsonl", names)
        self.assertEqual(len(names), 2)

    def test_a_slow_disk_never_holds_up_driving(self):
        class Stuck(recorder.Recorder):
            def _write(self):
                time.sleep(30)  # the writer can't keep up at all
        keep, recorder.QUEUE_MAX = recorder.QUEUE_MAX, 5
        try:
            r = Stuck(self.dir)
        finally:
            recorder.QUEUE_MAX = keep
        r.start({})
        t = time.monotonic()
        for i in range(50):
            r.line({"kind": "tick", "i": i})
        self.assertLess(time.monotonic() - t, 0.5)
        self.assertGreater(r.status()["dropped"], 40)


class PracticeDriveTest(unittest.TestCase):
    """A drive on the practice brick, recorded as the real brick's would be."""

    @classmethod
    def setUpClass(cls):
        cls.fake = c.FakeEV3()
        err = cls.fake.start()
        if err:
            raise unittest.SkipTest(err)

    @classmethod
    def tearDownClass(cls):
        cls.fake.stop()

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.link = c.Link(practice=True)
        self.assertIsNone(self.link.rec)  # Practice isn't recorded unless asked, as here
        self.link.rec = recorder.Recorder(self.dir)
        self.still = {"lx": 0.0, "ly": 0.0, "rx": 0.0, "ry": 0.0, "l2": 0.0, "r2": 0.0, "pad": False}

    def tearDown(self):
        self.link.disconnect()

    def drive(self, auto):
        self.link.set_mapping(mapping.validate(dict(mapping.CAR, auto=auto)))
        self.assertTrue(self.link.connect("127.0.0.1"))
        t = time.monotonic()
        while self.link.world.eye_now()[0] is None and time.monotonic() - t < 3:
            time.sleep(0.05)
        epoch = self.link.arm(self.link.status()["epoch"])["epoch"]
        t = time.monotonic()
        while time.monotonic() - t < 1.5:
            self.link.set_input(dict(self.still, ry=-0.5), epoch)
            time.sleep(0.03)
        self.link.stop(epoch)
        self.link.rec.flush()

    def test_a_drive_is_recorded_with_what_it_was_told_and_did(self):
        self.drive({"mode": "off", "floor": "rug"})
        names = [n for n in os.listdir(self.dir) if n.endswith(".jsonl")]
        self.assertEqual(len(names), 1)
        lines = read(os.path.join(self.dir, names[0]))
        head, ticks, end = lines[0], [x for x in lines if x["kind"] == "tick"], lines[-1]
        self.assertEqual((head["kind"], head["floor"]), ("start", "rug"))
        self.assertIn("ports", head["controls"])
        self.assertIn("wheel", head["robot"])
        self.assertGreaterEqual(len(ticks), 3)  # about 4 a second
        moving = [x for x in ticks if x["in"]["ry"] == -0.5]
        self.assertTrue(moving)
        self.assertTrue(any(abs(x["motors"]["B"]["speed"]) > 0 for x in moving))
        self.assertTrue(any(x["out"].get("B") for x in moving))
        self.assertIn("S4", ticks[-1]["sensors"])
        self.assertGreater(ticks[-1]["map"]["travel"], 1)
        self.assertEqual((end["kind"], end["why"]), ("stop", "Stop pressed"))
        self.assertEqual(self.link.status()["recording"]["files"], 1)

    def test_nothing_is_recorded_with_recording_off(self):
        self.drive({"mode": "off", "record": False})
        self.assertEqual([n for n in os.listdir(self.dir) if n.endswith(".jsonl")] if os.path.isdir(self.dir) else [], [])


if __name__ == "__main__":
    unittest.main()
