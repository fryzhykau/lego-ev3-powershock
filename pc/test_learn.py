"""Learning how far the wheels really carry the robot (pc/learn.py), and the map using it."""
import math
import os
import tempfile
import time
import unittest

import ev3_brick
import learn
import mapping
import worldmap as w

TRUE_CPD = 0.06   # cm per motor degree, really
SET_CPD = 0.16    # ... and what a wrong gearing setting says (as on the real car: 2.7 times out)


def approach(learner, floor="carpet", start=110.0, steps=12, deg=50.0, noise=(), turn=0.0, moving=0.0):
    """Drives straight at a wall: the ultrasonic distance shrinks by TRUE_CPD per degree. Then stops
    and turns, which ends the stretch. Returns the verdict."""
    d = start
    for i in range(steps):
        d -= deg * TRUE_CPD - moving
        reading = d + (noise[i % len(noise)] if noise else 0.0)
        out = learner.step(floor, {"us": reading}, deg, turn, False, SET_CPD)
        if out:
            return out
    return learner.step(floor, {"us": d}, 10.0, 20.0, False, SET_CPD)  # a turn ends it


class LearnerTest(unittest.TestCase):
    def test_fit(self):
        slope, r2 = learn.fit([(0, 10), (1, 12), (2, 14)])
        self.assertAlmostEqual(slope, 2.0)
        self.assertAlmostEqual(r2, 1.0)
        self.assertIsNone(learn.fit([(1, 1)]))

    def test_a_straight_stretch_measures_cm_per_degree(self):
        lr = learn.WheelLearner(None)
        out = approach(lr, noise=(0.4, -0.3, 0.2, -0.5))  # the ultrasonic is a centimetre-ish sensor
        self.assertTrue(out["ok"], out)
        self.assertAlmostEqual(out["cmPerDeg"], TRUE_CPD, delta=0.004)
        self.assertIsNone(lr.cm_per_deg("carpet"))  # one stretch isn't enough to go by
        approach(lr)
        approach(lr)
        self.assertAlmostEqual(lr.cm_per_deg("carpet"), TRUE_CPD, delta=0.003)
        self.assertIsNone(lr.cm_per_deg("tiles"))  # each floor learns for itself

    def test_jumpy_readings_teach_nothing(self):
        lr = learn.WheelLearner(None)
        out = approach(lr, noise=(0.0, 9.0, -7.0, 12.0, -10.0, 0.0))
        self.assertFalse(out["ok"])
        self.assertEqual(lr.floors, {})

    def test_something_moving_ahead_teaches_nothing(self):
        lr = learn.WheelLearner(None)
        out = approach(lr, moving=2.95)  # walking away almost as fast as it drives
        self.assertTrue(out is None or not out["ok"], out)
        self.assertEqual(lr.floors, {})

    def test_turning_or_spinning_ends_a_stretch(self):
        lr = learn.WheelLearner(None)
        for _ in range(3):
            lr.step("carpet", {"us": 100.0}, 50.0, 0.0, False, SET_CPD)
        self.assertIsNotNone(lr.run)
        lr.step("carpet", {"us": 97.0}, 50.0, 5.0, False, SET_CPD)  # turned 5° in one line
        self.assertIsNone(lr.run)
        lr.step("carpet", {"us": 90.0}, 50.0, 0.0, True, SET_CPD)  # wheels spinning
        self.assertIsNone(lr.run)

    def test_standing_still_doesnt_end_a_stretch(self):
        lr = learn.WheelLearner(None)
        lr.step("carpet", {"us": 100.0}, 50.0, 0.0, False, SET_CPD)
        lr.step("carpet", {"us": 97.0}, 0.0, 0.0, False, SET_CPD)
        self.assertIsNotNone(lr.run)

    def test_only_the_ultrasonic_unless_told(self):
        lr = learn.WheelLearner(None)
        lr.step("carpet", {"ir": 50.0}, 50.0, 0.0, False, SET_CPD)
        self.assertIsNone(lr.run)  # the infrared's centimetres are only rough
        lr = learn.WheelLearner(None, kinds=("us", "ir"))
        lr.step("carpet", {"ir": 50.0}, 50.0, 0.0, False, SET_CPD)
        self.assertIsNotNone(lr.run)

    def test_kept_and_forgotten(self):
        path = os.path.join(tempfile.mkdtemp(), "learned.json")
        lr = learn.WheelLearner(path)
        for _ in range(3):
            approach(lr)
        again = learn.WheelLearner(path)
        self.assertAlmostEqual(again.cm_per_deg("carpet"), TRUE_CPD, delta=0.003)
        again.forget("carpet")
        self.assertIsNone(learn.WheelLearner(path).cm_per_deg("carpet"))

    def test_gear_for(self):
        r = w.ROBOT
        self.assertAlmostEqual(learn.gear_for(w.cm_per_deg(r), r["wheel"]), r["gear"])


def tel(b, c, d=0, us=None, gy=None):
    line = f"T 8.0 0.1 0.0 A=0:0 B=125:7 C=125:7 D=0:0 1=0:0 2=0:0 3=0:0 4=0:0 mB={b}:0:0:L mC={c}:0:0:R mD={d}:0:0:-"
    if us is not None:
        line += f" s4=us:{us}"
    if gy is not None:
        line += f" s1=gy:{gy}"
    return ev3_brick.parse_telemetry(line)


class MapLearnsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.m = w.WorldMap(os.path.join(self.dir, "worldmap.json"))
        self.tank = mapping.validate(dict(mapping.TANK, auto={"floor": "carpet"}))

    def test_the_map_uses_what_a_floor_taught_it(self):
        set_cpd = w.cm_per_deg(self.m.robot)
        true_cpd = set_cpd / 2.5  # the setting says the wheels carry it 2.5 times further than they do
        tacho = 0
        for _ in range(3):  # three straight runs at a wall, backing off between them
            d = 110.0
            for _ in range(22):
                self.m.feed(tel(tacho, tacho, us=round(d)), self.tank)
                tacho += 60
                d -= 60 * true_cpd
            for _ in range(22):
                tacho -= 60
                self.m.feed(tel(tacho, tacho, us=round(d)), self.tank)
                d += 60 * true_cpd
        self.assertTrue(self.m.learned()["using"], self.m.learned())
        self.assertAlmostEqual(self.m.learned()["gear"] / self.m.robot["gear"], 2.5, delta=0.25)
        x0 = self.m.position()[0]
        self.m.feed(tel(tacho + 360, tacho + 360, us=50), self.tank)
        self.assertAlmostEqual(self.m.position()[0] - x0, 360 * true_cpd, delta=360 * true_cpd * 0.12)
        self.assertTrue(os.path.exists(os.path.join(self.dir, "learned.json")))


class FeltTest(unittest.TestCase):
    def setUp(self):
        self.m = w.WorldMap(None)
        self.car = mapping.validate(mapping.CAR)

    def test_wheels_turning_at_full_lock_with_no_turn_on_the_gyro_mean_it_is_stuck(self):
        """The real car pushed against a table leg it couldn't see: wheels turning, gyro still."""
        self.m.feed(tel(0, 0, d=80, gy=0), self.car)
        for i in range(1, 12):
            self.m.feed(tel(i * 40, i * 40, d=80, gy=0), self.car)
        self.assertTrue(self.m.slipping)
        self.assertEqual(len(self.m.felt), 1)
        # each stretch it counted is taken back once it's checked (every SLIP_CM), except the first after
        # setting off, which isn't judged: never further than two stretches
        self.assertLess(math.hypot(*self.m.position()), 2 * w.SLIP_CM + 1)
        self.assertIsNotNone(self.m.ahead_felt())  # right in front of its nose now
        # with the wheels turned that may have been grip: a tentative mark, off the map's grid, that fades
        self.assertFalse(self.m.snapshot()["felt"][0][2])
        self.assertEqual(self.m.snapshot()["cells"], [])
        self.assertIsNone(self.m.ahead_felt(now=time.monotonic() + w.FELT_TENTATIVE_S + 1))

    def test_understeer_on_carpet_is_not_stuck(self):
        """On the real car the drive check drove with the wheels half turned: on thick carpet it went
        on almost straight (the turned front wheels slid over the pile), the gyro saw little turning,
        and the map took that for stuck. The ultrasonic saw it move 11 cm all along."""
        cpd = w.cm_per_deg(self.m.robot)
        self.m.feed(tel(0, 0, d=80, us=120, gy=0), self.car)
        for i in range(1, 12):
            self.m.feed(tel(i * 40, i * 40, d=80, us=round(120 - i * 40 * cpd), gy=0), self.car)
        self.assertFalse(self.m.slipping)
        self.assertEqual(self.m.felt, [])

    def test_standing_still_clears_the_verdict(self):
        """On the real car the flag stayed on through 36 s of standing boxed in: driving on again,
        self-driving would have taken it for spinning wheels and backed off at once."""
        self.m.feed(tel(0, 0, d=80, gy=0), self.car)
        for i in range(1, 12):
            self.m.feed(tel(i * 40, i * 40, d=80, gy=0), self.car)
        self.assertTrue(self.m.slipping)
        self.m.feed(tel(11 * 40, 11 * 40, d=80, gy=0), self.car)  # the wheels stopped
        self.assertFalse(self.m.slipping)
        self.assertEqual(len(self.m.felt), 1)  # the mark stays

    def test_going_straight_at_something_that_doesnt_get_closer(self):
        self.m.feed(tel(0, 0, us=60), self.car)
        for i in range(1, 12):
            self.m.feed(tel(i * 40, i * 40, us=60), self.car)
        self.assertTrue(self.m.slipping)
        self.assertEqual(self.m.felt[-1][2], 1)
        # straight at it and still stuck: something is there, for good
        self.assertIsNone(self.m.felt[-1][3])
        self.assertTrue(self.m.snapshot()["cells"])
        self.assertIsNotNone(self.m.ahead_felt(now=time.monotonic() + w.FELT_TENTATIVE_S + 1))

    def test_backing_into_something_marks_behind(self):
        self.m.feed(tel(0, 0, us=60), self.car)
        for i in range(1, 12):
            self.m.feed(tel(-i * 40, -i * 40, us=60), self.car)
        self.assertEqual(self.m.felt[-1][2], -1)
        self.assertIsNone(self.m.ahead_felt())
        self.assertIsNotNone(self.m.behind())  # the map's behind() sees it

    def test_the_ultrasonic_lagging_after_a_change_of_direction_is_not_stuck(self):
        """On the real car the ultrasonic stayed put for half a second after it went from forward to
        reverse, while the wheels went 8 cm: that made a wrong felt mark."""
        self.m.feed(tel(0, 0, us=73), self.car)
        for i in range(1, 6):  # the first 8 cm back: the reading hasn't caught up yet
            self.m.feed(tel(-i * 40, -i * 40, us=73), self.car)
        self.assertFalse(self.m.slipping)
        self.assertEqual(self.m.felt, [])
        for i in range(6, 12):  # still unchanged after that: now it means something
            self.m.feed(tel(-i * 40, -i * 40, us=73), self.car)
        self.assertTrue(self.m.slipping)

    def test_one_fast_move_is_not_stuck(self):
        """At speed, one status line can cover the whole stretch: the distance ahead must be compared
        with the reading from before that move (the practice car tripped over this)."""
        cpd = w.cm_per_deg(self.m.robot)
        self.m.feed(tel(0, 0, us=100), self.car)
        self.m.feed(tel(300, 300, us=round(100 - 300 * cpd)), self.car)  # about 15 cm in one go
        self.assertFalse(self.m.slipping)
        self.assertEqual(self.m.felt, [])

    def test_really_moving_is_not_stuck(self):
        cpd = w.cm_per_deg(self.m.robot)
        self.m.feed(tel(0, 0, us=100, gy=0), self.car)
        for i in range(1, 8):
            self.m.feed(tel(i * 40, i * 40, us=round(100 - i * 40 * cpd), gy=0), self.car)
        self.assertFalse(self.m.slipping)
        self.assertEqual(self.m.felt, [])


if __name__ == "__main__":
    unittest.main()
