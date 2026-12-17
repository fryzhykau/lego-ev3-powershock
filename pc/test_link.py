"""The console's link to the brick, against the built-in practice brick (no hardware)."""
import socket
import threading
import time
import unittest
from unittest.mock import patch

import ev3_console as c


GO = {"lx": 0, "ly": -1.0, "rx": 0, "ry": -1.0, "l2": 0, "r2": 0, "pad": False}


class LinkTest(unittest.TestCase):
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
        self.link = c.Link(practice=True)

    def tearDown(self):
        self.link.disconnect()

    def test_connect_opens_exactly_one_connection(self):
        deadline = time.monotonic() + 2  # an earlier test's connections may still be closing
        while self.fake.clients and time.monotonic() < deadline:
            time.sleep(0.02)
        before = self.fake.clients
        self.assertTrue(self.link.connect("127.0.0.1"))
        time.sleep(2.0)  # the sender thread must not open a second one
        self.assertEqual(self.fake.clients - before, 1)

    def test_stop_is_not_undone_by_late_input(self):
        self.assertTrue(self.link.connect("127.0.0.1"))
        before = self.link.status()["epoch"]
        old = self.link.arm(before)["epoch"]
        self.assertTrue(self.link.set_input(GO, old))
        self.assertTrue(self.link.stop())
        self.assertFalse(self.link.arm(before)["ok"])  # a delayed arm request cannot undo Stop
        self.assertFalse(self.link.set_input(GO, self.link.status()["epoch"]))  # knowing the epoch does not arm
        self.assertFalse(self.link.set_input(GO, old))
        self.assertFalse(self.link.send_line("M A rotate 90 30", old))
        self.assertFalse(self.link.calibrate_steer(old)["ok"])
        self.assertFalse(self.link.turn("start", "left", old)["ok"])
        new = self.link.arm(self.link.status()["epoch"])["epoch"]
        self.assertTrue(self.link.set_input(GO, new))
        self.assertFalse(self.link.set_input({}, old))
        with self.link.lock:
            self.assertEqual(self.link.inp, GO)

    def test_stop_rejects_a_motor_line_waiting_for_the_socket(self):
        self.assertTrue(self.link.connect("127.0.0.1"))
        epoch = self.link.arm(self.link.status()["epoch"])["epoch"]
        self.assertTrue(self.link.set_input(GO, epoch))
        queued, cancelled = threading.Event(), threading.Event()
        send, disarm = self.link._send, self.link._disarm
        result = []

        def observe_send(s, gen, line):
            if line.startswith("M A"):
                queued.set()
            return send(s, gen, line)

        def observe_disarm():
            disarm()
            cancelled.set()

        with patch.object(self.link, "_send", observe_send), patch.object(self.link, "_disarm", observe_disarm):
            with self.link.send_lock:
                test = threading.Thread(target=lambda: result.append(self.link.send_line("M A rotate 90 30", epoch)))
                test.start()
                self.assertTrue(queued.wait(1))
                stop = threading.Thread(target=self.link.stop)
                stop.start()
                self.assertTrue(cancelled.wait(1))
            test.join(1)
            stop.join(1)
        self.assertEqual(result, [False])
        self.assertFalse(stop.is_alive())

    def test_free_roll_rolls_on_and_stop_still_brakes(self):
        ports = {"A": {"mode": "position", "input": "LX", "range": 45, "speed": 60},
                 "B": {"mode": "speed", "input": "RY", "smooth": 0, "coast": True},
                 "C": {"mode": "follow", "leader": "B"}}
        # the obstacle brake off: the practice room's walls would slow it down
        self.link.set_mapping(c.mapping.validate(
            {"speed": {"base": 100, "boost": "none"}, "brake": {"on": False}, "ports": ports}))
        self.assertTrue(self.link.connect("127.0.0.1"))
        epoch = self.link.arm(self.link.status()["epoch"])["epoch"]

        def feed(inp, secs):
            end = time.monotonic() + secs
            while time.monotonic() < end:
                self.assertTrue(self.link.set_input(inp, epoch))
                time.sleep(0.05)

        def b_speed():
            return ((self.link.status()["telemetry"] or {}).get("motors") or {}).get("B", {}).get("speed", 0)

        feed(GO, 1.0)
        self.assertGreater(b_speed(), 500)
        feed(dict(GO, ry=0.0), 0.4)
        self.assertEqual(self.link.status()["sending"]["B"][0], "f")  # let go: it rolls
        self.assertGreater(b_speed(), 100)  # still turning, slowing down by itself
        self.assertTrue(self.link.stop())
        deadline = time.monotonic() + 1.0
        while b_speed() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(b_speed(), 0)  # Stop brakes a rolling robot at once

    def test_spin_is_measured_from_the_tacho(self):
        since, t = {}, {"battery": {"volts": 8.0}, "motors": {"B": {"tacho": 0}}}
        self.assertEqual(c.spin(since, {}, t, 10.0), {})  # one reading: no speed yet
        t["motors"]["B"]["tacho"] = 200
        self.assertAlmostEqual(c.spin(since, {}, t, 10.25)["B"], 100.0)  # 800°/s, top speed at 8 V
        t["motors"]["B"]["tacho"] = 210
        self.assertAlmostEqual(c.spin(since, {"B": 100.0}, t, 10.27)["B"], 100.0)  # a burst: keeps the last
        t["motors"]["B"]["tacho"] = 260
        self.assertAlmostEqual(c.spin(since, {}, t, 10.5)["B"], 30.0)  # measured from the last kept reading
        self.assertEqual(c.spin(since, {}, t, 12.0), {})  # too long since: not trusted

    def test_input_timeout_stops_an_active_motor_test_and_disarms(self):
        self.assertTrue(self.link.connect("127.0.0.1"))
        epoch = self.link.arm(self.link.status()["epoch"])["epoch"]
        self.assertTrue(self.link.send_line("M A rotate 3600 20", epoch))

        def speed():
            t = self.link.status()["telemetry"] or {}
            return t.get("motors", {}).get("A", {}).get("speed", 0)

        deadline = time.monotonic() + 2
        while not speed() and time.monotonic() < deadline:
            self.assertTrue(self.link.set_input({}, epoch))
            time.sleep(0.02)
        self.assertNotEqual(speed(), 0)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if not speed() and not self.link.status()["armed"]:
                break
            time.sleep(0.02)
        else:
            self.fail("Motor test did not move and then stop when the input expired")
        self.assertFalse(self.link.set_input(GO, epoch))

    def test_stop_cancels_steering_calibration_before_a_late_worker_can_move(self):
        self.assertTrue(self.link.connect("127.0.0.1"))
        self.link.set_mapping(c.mapping.validate(c.mapping.CAR))
        epoch = self.link.arm(self.link.status()["epoch"])["epoch"]
        started, finish = threading.Event(), threading.Event()
        sent = []
        find = self.link.cal.find_steer

        def calibrate(port, send, reading, **kw):
            started.set()
            finish.wait(1)
            sent.append(send(f"M {port} rotate 90 30"))
            return find(port, send, reading, **kw)

        with patch.object(self.link.cal, "find_steer", calibrate):
            self.assertTrue(self.link.calibrate_steer(epoch)["ok"])
            self.assertTrue(started.wait(1))
            self.link.stop()
            new_epoch = self.link.arm(self.link.status()["epoch"])["epoch"]
            self.assertTrue(self.link.set_input({}, new_epoch))
            finish.set()
            deadline = time.monotonic() + 1
            while self.link.cal_port and time.monotonic() < deadline:
                time.sleep(0.01)
        self.assertEqual(sent, [False])
        result = self.link.cal.snapshot()
        self.assertEqual(result["job"]["state"], "stopped")
        self.assertIsNone(result["steer"])

    def test_motors_on_does_not_survive_a_dropped_link(self):
        go = {"lx": 0, "ly": 0, "rx": 0, "ry": -1.0, "l2": 0, "r2": 0, "stop": False}
        self.assertFalse(self.link.set_input(go, epoch=self.link.epoch))  # no link: nothing to switch on
        self.assertTrue(self.link.connect("127.0.0.1"))
        armed_on = self.link.arm(self.link.status()["epoch"])["epoch"]
        self.assertTrue(self.link.set_input(go, epoch=armed_on))
        self.link.disconnect()  # the link drops ...
        self.assertTrue(self.link.connect("127.0.0.1"))  # ... and comes straight back
        with self.link.lock:
            self.assertIsNone(self.link.inp)  # nothing left over to drive with
        self.assertFalse(self.link.set_input(go, epoch=armed_on))  # the page must switch Motors on again
        with self.link.lock:
            self.assertIsNone(self.link.inp)
        self.assertTrue(self.link.set_input(go, epoch=self.link.arm(self.link.status()["epoch"])["epoch"]))

    def test_a_dropped_link_and_a_chosen_disconnect_say_so(self):
        self.assertTrue(self.link.connect("127.0.0.1"))
        self.link.arm(self.link.status()["epoch"])
        with self.link.lock:
            s = self.link.sock
            self.link._lost("timed out")  # the brick went away while wanted
        s.close()
        self.assertEqual(self.link.status()["stopWhy"], "the link to the brick dropped")
        self.assertTrue(self.link.status()["stopAuto"])  # the page may switch Motors back on
        self.assertTrue(self.link.connect("127.0.0.1"))
        self.link.arm(self.link.status()["epoch"])
        self.assertFalse(self.link.status()["stopAuto"])
        self.link.disconnect()
        self.assertEqual(self.link.status()["stopWhy"], "the console disconnected from the brick")
        self.assertFalse(self.link.status()["stopAuto"])  # chosen: Motors stays off

    def test_only_a_stall_is_an_automatic_stop_not_stop_pressed(self):
        self.assertTrue(self.link.connect("127.0.0.1"))
        epoch = self.link.arm(self.link.status()["epoch"])["epoch"]
        self.assertTrue(self.link.set_input(GO, epoch))
        deadline = time.monotonic() + 2  # the page goes quiet: no more input
        while self.link.status()["armed"] and time.monotonic() < deadline:
            time.sleep(0.02)
        st = self.link.status()
        self.assertFalse(st["armed"])
        self.assertTrue(st["stopAuto"])
        self.assertIn("no driving input", st["stopWhy"])
        self.assertFalse(self.link.set_input(GO, epoch))  # switching back on still needs a new arm
        epoch = self.link.arm(st["epoch"])["epoch"]
        self.assertFalse(self.link.status()["stopAuto"])
        self.link.stop(why="Stop pressed")
        st = self.link.status()
        self.assertEqual(st["stopWhy"], "Stop pressed")
        self.assertFalse(st["stopAuto"])
        self.link.stop(why="a late automatic stop")  # already off: neither the reason nor the flag changes
        self.assertEqual(self.link.status()["stopWhy"], "Stop pressed")

    def drive_until(self, epoch, done, limit):
        """Keeps the controls held forward, like the page, until done() or the time limit."""
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            self.assertTrue(self.link.set_input(GO, epoch))
            if done():
                return True
            time.sleep(0.03)
        return False

    def test_a_short_stall_pauses_the_motors_without_dropping_the_link(self):
        self.assertTrue(self.link.connect("127.0.0.1"))
        epoch = self.link.arm(self.link.status()["epoch"])["epoch"]
        self.drive_until(epoch, lambda: False, 0.4)
        sent, send = [], self.link._send
        with patch.object(self.link, "_send", lambda s, gen, line: sent.append(line) or send(s, gen, line)):
            self.fake.mute_until = time.monotonic() + 1.8  # the brick goes quiet for longer than the old 1.5 s limit
            self.assertTrue(self.drive_until(epoch, lambda: self.link.status()["holding"], 1.2), "never paused")
            self.assertEqual(self.link.status()["sending"], dict.fromkeys(c.mapping.PORTS))
            at_hold = len(sent)
            self.drive_until(epoch, lambda: False, 0.5)
            during = sent[at_hold - 1:]
            self.assertLessEqual(len(sent) - at_hold, 1, "nothing new queues up while the brick is quiet")
            self.assertEqual(during[-1], c.mapping.line({}), "the last line sent before the pause stops every motor")
            self.assertTrue(self.drive_until(epoch, lambda: not self.link.status()["holding"], 2.0), "never resumed")
            resumed = len(sent)
            self.drive_until(epoch, lambda: len(sent) > resumed + 5, 1.0)
        st = self.link.status()
        self.assertTrue(st["connected"])
        self.assertTrue(st["armed"], "Motors stays on through a short stall")
        self.assertEqual((st["holds"], st["drops"]), (1, 0))
        self.assertGreater(len(sent), resumed + 5, "driving goes on once the brick answers")
        self.assertNotEqual(sent[-1], c.mapping.line({}))

    def test_a_new_connection_takes_over_only_once_it_sends_a_command(self):
        self.assertTrue(self.link.connect("127.0.0.1"))
        epoch = self.link.arm(self.link.status()["epoch"])["epoch"]
        self.drive_until(epoch, lambda: self.link.status()["telemetry"], 1.0)
        self.assertTrue(c.is_receiver("127.0.0.1"))  # the console's scan only looks ...
        with socket.create_connection(("127.0.0.1", c.EV3_PORT), timeout=1):
            self.drive_until(epoch, lambda: False, 1.0)  # ... and a connection that says nothing just waits
        st = self.link.status()
        self.assertTrue(st["connected"] and st["armed"] and st["telemetry"] and not st["holding"])
        # the PC came back on a new connection while the brick still holds the old one: the new one drives
        with patch.object(self.link, "_open", lambda *a: False), \
                socket.create_connection(("127.0.0.1", c.EV3_PORT), timeout=1) as s:  # no reconnecting meanwhile
            s.sendall(b"P A=- B=- C=- D=-\n")
            dropped, deadline = False, time.monotonic() + 1.0
            while time.monotonic() < deadline and not dropped:
                dropped = not self.link.status()["armed"]
                time.sleep(0.02)
            self.assertTrue(dropped, "the old connection is closed and Motors goes off")
            s.settimeout(1)
            got = b""
            while b"\nT " not in got:
                got += s.recv(4096)
            self.assertTrue(got.startswith(b"V "))

    def test_a_brick_driven_by_its_controller_is_only_watched(self):
        # the direct program: status lines with the controller's state, and nothing it reads moves a motor
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        old, c.EV3_PORT = c.EV3_PORT, srv.getsockname()[1]
        got, stop = [], threading.Event()
        line = b"T 7.9 0.2 0.0 A=125:7h B=125:7h C=126:126 D=125:8h 1=126:126 2=126:126 3=126:126 4=126:126 mB=0:0:0:- ds=driving\n"

        def brick():
            conn, _ = srv.accept()
            conn.settimeout(0.05)
            conn.sendall(b"V 0.8.0\n")
            while not stop.is_set():
                conn.sendall(line)
                try:
                    got.append(conn.recv(4096))
                except socket.timeout:
                    pass
                time.sleep(0.1)
            conn.close()

        t = threading.Thread(target=brick, daemon=True)
        t.start()
        try:
            self.assertTrue(self.link.connect("127.0.0.1"))
            deadline = time.monotonic() + 2
            while self.link.status()["direct"] != "driving" and time.monotonic() < deadline:
                time.sleep(0.05)
            st = self.link.status()
            self.assertEqual(st["direct"], "driving")
            r = self.link.arm(st["epoch"])
            self.assertFalse(r["ok"])
            self.assertIn("Back to the laptop", r["error"])
            before = b"".join(got)
            time.sleep(0.6)
            self.assertEqual(b"".join(got), before, "the console sends nothing while the controller drives")
            self.assertTrue(self.link.status()["connected"])
        finally:
            stop.set()
            t.join(2)
            srv.close()
            c.EV3_PORT = old

    def test_silent_brick_is_dropped(self):
        # a server that accepts but never sends status lines
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        old = c.EV3_PORT
        c.EV3_PORT = port
        try:
            self.assertTrue(self.link.connect("127.0.0.1"))
            conn, _ = srv.accept()
            srv.close()  # no reconnecting to it afterwards
            dropped = held = False
            for _ in range(45):
                time.sleep(0.1)
                held = held or self.link.status()["holding"]
                with self.link.lock:
                    if self.link.sock is None:
                        dropped = True
                        break
            self.assertTrue(held, "motors pause first, while the link may still recover")
            self.assertTrue(dropped, "a brick that never answers should be dropped within ~3 s")
            self.assertEqual(self.link.status()["drops"], 1)
            conn.close()
        finally:
            c.EV3_PORT = old
            srv.close()


class FitTest(unittest.TestCase):
    """The controls move onto the motors that are plugged in, but never under someone driving."""

    REWIRED = "T 7.9 0.2 0.0 A=125:7 B=125:8 C=125:7 D=126:126 1=126:126 2=126:126 3=122:32 4=122:33"

    def setUp(self):
        self.link = c.Link()
        self.saved = []
        self.link.on_fit = self.saved.append
        steer = {"mode": "position", "input": "LX", "range": 45, "speed": 60}
        self.link.set_mapping(c.mapping.validate({"ports": {
            "A": {"mode": "speed", "input": "RY"}, "B": {"mode": "follow", "leader": "A", "invert": True}, "D": steer}}))
        self.t = c.ev3_brick.parse_telemetry(self.REWIRED)

    def ports(self):
        return {p: v["mode"] for p, v in self.link.mapper.mapping["ports"].items()}

    def test_waits_for_the_motors_to_settle_then_fits(self):
        self.link._fit(self.t, 100.0)
        self.link._fit(self.t, 101.0)
        self.assertEqual(self.ports()["D"], "position")  # cables may still be going in
        self.link._fit(self.t, 101.6)
        self.assertEqual(self.ports(), {"A": "speed", "B": "position", "C": "follow", "D": "off"})
        self.assertEqual(len(self.saved), 1)
        self.assertIn("B steers", self.link.status()["fitted"]["text"])

    def test_never_while_driving(self):
        self.link.inp, self.link.inp_at = {"ry": 1.0}, 101.0
        self.link._fit(self.t, 100.0)
        self.link._fit(self.t, 102.0)
        self.assertEqual(self.ports()["D"], "position")
        self.link._fit(self.t, 103.5)  # 2.5 s since the last input
        self.assertEqual(self.ports()["B"], "position")

    def test_a_rebuilt_robot_fits_by_kind_once_then_a_choice_by_hand_stays(self):
        # every job has a motor, but on the wrong kind: medium A drives, large C steers
        rebuilt = c.ev3_brick.parse_telemetry("T 7.9 0.2 0.0 A=125:8 B=125:7 C=125:7 D=126:126 1=126:126 2=126:126 3=126:126 4=126:126")
        steer = {"mode": "position", "input": "LX", "range": 45, "speed": 60}
        by_hand = c.mapping.validate({"ports": {
            "A": {"mode": "speed", "input": "RY"}, "B": {"mode": "follow", "leader": "A", "invert": True}, "C": steer}})
        self.link.set_mapping(by_hand)
        self.link._fit(rebuilt, 200.0)
        self.link._fit(rebuilt, 201.6)
        self.assertEqual(self.ports(), {"A": "position", "B": "speed", "C": "follow", "D": "off"})
        self.link.set_mapping(by_hand)  # the user puts it back on purpose
        self.link._fit(rebuilt, 210.0)
        self.assertEqual(self.ports()["C"], "position", "the same motors: a choice made by hand stays")
        unplugged = c.ev3_brick.parse_telemetry("T 7.9 0.2 0.0 A=126:126 B=125:7 C=125:7 D=126:126 1=126:126 2=126:126 3=126:126 4=126:126")
        self.link._fit(unplugged, 220.0)
        self.link._fit(unplugged, 221.6)
        self.link._fit(rebuilt, 230.0)  # rebuilt again: fitted again
        self.link._fit(rebuilt, 231.6)
        self.assertEqual(self.ports()["A"], "position")

    def test_a_link_of_its_own_saves_nothing(self):
        link = c.Link()  # tests and tools: only the console's own link writes mapping.json
        self.assertIsNone(link.on_fit)


if __name__ == "__main__":
    unittest.main()
