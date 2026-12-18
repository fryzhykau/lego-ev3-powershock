"""Car calibration (pc/calibrate.py): steering limits, turning circle, top speed against the battery."""
import math
import os
import tempfile
import time
import unittest

import calibrate as cb
import ev3_console as c
import mapping


def fresh():
    return cb.Calibration(os.path.join(tempfile.mkdtemp(), "calibration.json"))


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class SteeringMotor:
    """A pretend steering motor with end stops at lo..hi (in its own count), driven by test lines.
    Like the brick, it reports its angle 4 times a second; `gaps` are (from, to) times with no reports,
    as when WiFi stalls."""

    def __init__(self, clock, lo=-40.0, hi=70.0, gaps=()):
        self.clock, self.gaps = clock, gaps
        self.angle, self.lo, self.hi, self.lines = 0.0, lo, hi, []
        self.report = None
        self.short = []  # degrees each rotate stops short by, in turn (friction with the wheels on the floor)

    def send(self, line):
        self.lines.append(line)
        if " run " in line and self.report and self.clock.t - self.report[1] > 0.6:
            self.blind = getattr(self, "blind", 0) + 1  # told to turn with no recent reading
        _, _, action, value, _ = line.split()
        v = int(value)
        if action == "run":
            self.angle = max(self.lo, min(self.hi, self.angle + v * 0.5))
        elif action == "rotate":
            miss = min(abs(v), self.short.pop(0)) if self.short else 0
            self.angle = max(self.lo, min(self.hi, self.angle + v - math.copysign(miss, v)))
        elif action == "zero":
            self.lo, self.hi, self.angle = self.lo - self.angle, self.hi - self.angle, 0.0
        return True

    def reading(self):
        slot = math.floor(self.clock.t / 0.25 + 1e-9)  # a new report every 0.25 s, stamped when it arrives
        if not any(a <= slot * 0.25 < b for a, b in self.gaps) and (self.report is None or slot > self.slot):
            self.report, self.slot = (round(self.angle), self.clock.t), slot
        return self.report


class SteerTest(unittest.TestCase):
    def test_finds_both_stops_and_centres(self):
        cal, clock = fresh(), Clock()
        motor = SteeringMotor(clock)
        r = cal.find_steer("D", motor.send, motor.reading, sleep=clock.sleep, clock=clock)
        self.assertAlmostEqual(r["eachWay"], 55, delta=2)
        self.assertEqual(r["range"], int(r["eachWay"] - cb.MARGIN))
        self.assertEqual((motor.lo, motor.hi), (-55.0, 55.0))  # centre is now 0
        self.assertIn("M D zero 0 50", motor.lines)
        self.assertTrue(all(abs(int(x.split()[3])) <= cb.STEER_SPEED for x in motor.lines if " run " in x))  # gently
        self.assertEqual(fresh().snapshot()["steer"], None)
        self.assertEqual(cb.Calibration(cal.config).snapshot()["steer"]["eachWay"], r["eachWay"])  # saved

    def test_a_turn_back_that_stops_short_is_finished_off(self):
        """On the car, with the wheels on the floor, the turn back to the centre stopped short and
        the search failed, though it had found both stops."""
        cal, clock = fresh(), Clock()
        motor = SteeringMotor(clock, lo=-100.0, hi=100.0)
        motor.short = [12, 5]
        r = cal.find_steer("D", motor.send, motor.reading, sleep=clock.sleep, clock=clock)
        self.assertAlmostEqual(r["eachWay"], 100, delta=2)
        self.assertEqual(len([x for x in motor.lines if " rotate " in x]), 3)
        self.assertLessEqual(abs(motor.lo + motor.hi) / 2, cb.CENTRE_DEG)  # centre is near 0 now

    def test_a_centre_a_few_degrees_off_is_close_enough(self):
        """On the real car, with flat batteries, the steering stopped 4° from the centre after 3 tries:
        on a rack that's about 1° at the wheels, not worth failing for."""
        cal, clock = fresh(), Clock()
        motor = SteeringMotor(clock, lo=-100.0, hi=100.0)
        motor.short = [20, 8, 4]
        r = cal.find_steer("D", motor.send, motor.reading, sleep=clock.sleep, clock=clock)
        self.assertLessEqual(cb.CENTRE_DEG, abs(r["off"]))
        self.assertLessEqual(abs(r["off"]), cb.CENTRE_OK)

    def test_steering_that_wont_reach_the_centre_isnt_set(self):
        cal, clock = fresh(), Clock()
        motor = SteeringMotor(clock, lo=-100.0, hi=100.0)
        motor.short = [80, 80, 80]
        with self.assertRaisesRegex(RuntimeError, "stopped .*° from the centre after 3 tries"):
            cal.find_steer("D", motor.send, motor.reading, sleep=clock.sleep, clock=clock)
        self.assertIsNone(cal.snapshot()["steer"])

    def test_a_link_that_stalls_mid_turn_is_not_an_end_stop(self):
        """On the car, readings that stopped for a moment (WiFi) looked like the steering standing
        still: the right stop was "found" about 96° short, and the centre set 48° off."""
        cal, clock = fresh(), Clock()
        motor = SteeringMotor(clock, lo=-150.0, hi=150.0, gaps=((1.0, 1.5), (4.3, 4.8)))  # 0.75 s without a reading, twice
        r = cal.find_steer("D", motor.send, motor.reading, sleep=clock.sleep, clock=clock)
        self.assertAlmostEqual(r["eachWay"], 150, delta=3)
        self.assertAlmostEqual(motor.lo, -150, delta=3)  # centred
        self.assertAlmostEqual(motor.hi, 150, delta=3)

    def test_a_long_stall_pauses_the_motor_and_then_goes_on(self):
        """On the car the readings also stopped for over a second, and the first fix gave up."""
        cal, clock = fresh(), Clock()
        motor = SteeringMotor(clock, lo=-150.0, hi=150.0, gaps=((1.0, 3.0), (5.0, 7.5)))
        r = cal.find_steer("D", motor.send, motor.reading, sleep=clock.sleep, clock=clock)
        self.assertAlmostEqual(r["eachWay"], 150, delta=3)
        self.assertAlmostEqual(motor.lo, -150, delta=3)
        self.assertEqual(getattr(motor, "blind", 0), 0)  # it never turned without knowing where it was

    def test_readings_that_stop_end_it_without_changing_anything(self):
        cal, clock = fresh(), Clock()
        motor = SteeringMotor(clock, lo=-150.0, hi=150.0, gaps=((1.0, 9.0),))
        with self.assertRaisesRegex(RuntimeError, "No fresh readings"):
            cal.find_steer("D", motor.send, motor.reading, sleep=clock.sleep, clock=clock)
        self.assertEqual(motor.lines[-1], "M D stop 0 50")
        self.assertNotIn("M D zero 0 50", motor.lines)
        self.assertIsNone(cal.snapshot()["steer"])

    def test_a_motor_that_doesnt_move(self):
        cal, clock = fresh(), Clock()
        motor = SteeringMotor(clock, lo=-1, hi=1)
        with self.assertRaises(RuntimeError):
            cal.find_steer("D", motor.send, motor.reading, sleep=clock.sleep, clock=clock)

    def test_no_reading(self):
        cal, clock = fresh(), Clock()
        with self.assertRaises(RuntimeError):
            cal.find_steer("D", lambda line: True, lambda: None, sleep=clock.sleep, clock=clock)


class TurnTest(unittest.TestCase):
    def test_circle_to_wheel_angle(self):
        cal = fresh()
        # rear axle on a circle 40 cm across, axle spacing 14 cm: wheels at atan(14 / 20) = 35 degrees
        r = cal.turn_result("left", 40 * math.pi, 45, 14)
        self.assertAlmostEqual(r["across"], 40, delta=0.1)
        self.assertAlmostEqual(r["wheel"], 35.0, delta=0.1)
        self.assertAlmostEqual(r["ratio"], 35.0 / 45, delta=0.001)
        cal.turn_result("right", 44 * math.pi, 45, 14)
        self.assertAlmostEqual(cal.steer_ratio(), (r["ratio"] + math.degrees(math.atan(14 / 22)) / 45) / 2, delta=0.002)

    def test_too_short(self):
        with self.assertRaises(RuntimeError):
            fresh().turn_result("left", 10, 45, 14)


class TopSpeedTest(unittest.TestCase):
    def test_learns_from_full_power_straight_driving(self):
        cal, t = fresh(), 0.0
        for volts, speed in ((8.0, 40.0), (7.0, 35.0)):
            for _ in range(200):  # 4 s at 50 a second
                cal.observe(100, True, speed, volts, t)
                t += 0.02
            cal.observe(0, True, 0, volts, t)  # let go
            t += 0.02
        snap = cal.snapshot(volts=7.5)
        self.assertGreater(snap["speed"]["samples"], 6)
        self.assertAlmostEqual(snap["speed"]["perVolt"], 5.0, delta=0.05)
        self.assertAlmostEqual(snap["speed"]["now"], 37.5, delta=0.5)

    def test_ignores_turning_part_power_and_the_first_second(self):
        cal, t = fresh(), 0.0
        for straight, power in ((False, 100), (True, 60)):
            for _ in range(200):
                cal.observe(power, straight, 30.0, 8.0, t)
                t += 0.02
        for _ in range(40):  # 0.8 s: still getting up to speed
            cal.observe(100, True, 30.0, 8.0, t)
            t += 0.02
        self.assertEqual(cal.snapshot()["speed"]["samples"], 0)

    def test_forget(self):
        cal = fresh()
        cal.data["speed"]["samples"] = [(8.0, 40.0)]
        self.assertTrue(cal.forget("speed"))
        self.assertEqual(cal.snapshot()["speed"]["samples"], 0)
        self.assertFalse(cal.forget("everything"))


class PracticeCarTest(unittest.TestCase):
    """Both calibrations on the practice car: steering motor D stops at 55 degrees each way, and
    starts 12 degrees off centre."""

    @classmethod
    def setUpClass(cls):
        cls.fake = c.FakeEV3()
        err = cls.fake.start()
        if err:
            raise unittest.SkipTest(err)

    @classmethod
    def tearDownClass(cls):
        cls.fake.stop()

    def wait(self, cond, limit, keep=None):
        t = time.monotonic()
        while time.monotonic() - t < limit:
            if keep:
                keep()
            if cond():
                return True
            time.sleep(0.05)
        return False

    def test_steering_then_turning_circle(self):
        link = c.Link(practice=True)
        try:
            link.set_mapping(mapping.validate(mapping.CAR))
            self.assertTrue(link.connect("127.0.0.1"))
            self.assertTrue(self.wait(lambda: link.tacho("D") is not None, 3))
            still = {"lx": 0.0, "ly": 0.0, "rx": 0.0, "ry": 0.0, "l2": 0.0, "r2": 0.0, "pad": False}
            self.assertFalse(link.calibrate_steer(link.status()["epoch"])["ok"])
            epoch = link.arm(link.status()["epoch"])["epoch"]
            self.assertTrue(link.calibrate_steer(epoch)["ok"])
            self.assertTrue(self.wait(lambda: (link.cal.snapshot()["job"] or {}).get("state") in ("done", "failed"),
                                      30, lambda: link.set_input(still, epoch)))
            snap = link.cal.snapshot()
            self.assertEqual(snap["job"]["state"], "done", snap["job"])
            self.assertAlmostEqual(snap["steer"]["eachWay"], c.PRACTICE_STOP, delta=4)
            self.assertEqual(link.mapper.mapping["ports"]["D"]["range"], snap["steer"]["range"])

            # the turning circle needs Motors on: the page sends input all the while
            self.assertFalse(link.turn("start", "left", epoch - 1)["ok"])
            self.assertTrue(link.set_input(still, epoch))
            self.assertTrue(link.turn("start", "left", epoch)["ok"])
            th0 = self.fake.pose[2]

            def keep():
                link.set_input(still, epoch)
                link.turn("keep", epoch=epoch)
            self.assertTrue(self.wait(lambda: abs(self.fake.pose[2] - th0) >= 2 * math.pi, 30, keep), "drove a full circle")
            r = link.turn("done", epoch=epoch)
            self.assertTrue(r["ok"], r)
            # the practice car: wheels at full lock (the steering range), axle spacing 14 cm
            lock = snap["steer"]["range"]
            self.assertAlmostEqual(r["result"]["wheel"], lock, delta=4)
            self.assertAlmostEqual(link.world.robot["steerRatio"], 1.0, delta=0.1)
        finally:
            link.disconnect()

    def test_centres_by_itself_after_a_restart_and_waits_to_drive(self):
        link = c.Link(practice=True)
        try:
            link.set_mapping(mapping.validate(mapping.CAR))
            self.assertTrue(link.connect("127.0.0.1"))
            self.assertTrue(self.wait(lambda: link.tacho("D") is not None, 3))
            go = {"lx": 0.0, "ly": 0.0, "rx": 0.0, "ry": -1.0, "l2": 0.0, "r2": 0.0, "pad": False}
            still = dict(go, ry=0.0)
            # never measured by hand: Motors on leaves the steering alone
            epoch = link.arm(link.status()["epoch"])["epoch"]
            self.assertIsNone(link.cal.snapshot()["job"])
            link.stop(epoch)

            link.cal.data["steer"] = {"port": "D", "eachWay": 55.0, "range": 51, "at": 0}
            link.need_centre = True  # as after the brick program started again
            epoch = link.arm(link.status()["epoch"])["epoch"]
            job = link.cal.snapshot()["job"]
            self.assertTrue(job["auto"] and job["state"] == "running", job)
            t = time.monotonic()
            while time.monotonic() - t < 0.6:  # the throttle is pushed, but the car waits
                link.set_input(go, epoch)
                self.assertTrue(all(v is None for v in link.status()["sending"].values()), link.status()["sending"])
                time.sleep(0.05)
            self.assertTrue(self.wait(lambda: link.cal.snapshot()["job"]["state"] != "running", 30,
                                      lambda: link.set_input(still, epoch)))
            self.assertEqual(link.cal.snapshot()["job"]["state"], "done", link.cal.snapshot()["job"])
            self.assertFalse(link.need_centre)
            self.assertTrue(self.wait(lambda: link.status()["sending"]["B"] is not None, 2, lambda: link.set_input(go, epoch)))

            link.stop(epoch)  # centred once: the next Motors on drives at once
            link.arm(link.status()["epoch"])
            self.assertEqual(link.cal.snapshot()["job"]["state"], "done")
        finally:
            link.disconnect()

    def test_a_stop_while_centring_tries_again_next_time(self):
        link = c.Link(practice=True)
        try:
            link.set_mapping(mapping.validate(mapping.CAR))
            self.assertTrue(link.connect("127.0.0.1"))
            self.assertTrue(self.wait(lambda: link.tacho("D") is not None, 3))
            link.cal.data["steer"] = {"port": "D", "eachWay": 55.0, "range": 51, "at": 0}
            epoch = link.arm(link.status()["epoch"])["epoch"]
            self.assertEqual(link.cal.snapshot()["job"]["state"], "running")
            link.stop(epoch)
            self.assertTrue(self.wait(lambda: link.cal.snapshot()["job"]["state"] != "running", 5))
            self.assertTrue(link.need_centre)
        finally:
            link.disconnect()

    def test_only_a_long_drop_may_be_a_restart(self):
        link = c.Link(practice=True)
        try:
            for gap, again in ((1.0, False), (c.RESTART_GAP_S + 1, True)):
                self.assertTrue(link.connect("127.0.0.1"))
                link.need_centre = False
                link.disconnect()
                link.down_since -= gap
                self.assertTrue(link.connect("127.0.0.1"))
                self.assertEqual(link.need_centre, again, gap)
                link.disconnect()
        finally:
            link.disconnect()


if __name__ == "__main__":
    unittest.main()
