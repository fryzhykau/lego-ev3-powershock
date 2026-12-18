"""Self-driving with the range sensor (pc/autopilot.py): the plan on its own, then on the practice car."""
import math
import time
import unittest

import autopilot as ap
import brake
import ev3_console as c
import mapping

BRAKE = brake.settings({})            # stop 15 cm, slow from 40 cm
CONF = ap.settings({"mode": "sensors", "speed": 40})
TURN_AT = BRAKE["slow"] + ap.TURN_EXTRA


def see(dist=None, fresh=True, heading=0.0, travel=0.0, speed=10.0, tank=False, left=None, right=None, behind=None):
    return {"dist": dist, "hit": dist is not None, "fresh": fresh, "heading": heading, "travel": travel,
            "speed": speed, "tank": tank, "clear_left": left, "clear_right": right, "behind": behind}


def blocked_while_turning(a, **kw):
    """Cruise, meet something, then get too close to turn (a car): returns the last step's output."""
    a.step(0.0, see(), CONF, BRAKE)
    a.step(0.1, see(dist=TURN_AT - 5, left=0, right=9), CONF, BRAKE)
    return a.step(0.3, see(dist=BRAKE["stop"] + 2, travel=100, **kw), CONF, BRAKE)


class PlanTest(unittest.TestCase):
    def test_cruises_while_clear(self):
        a = ap.Autopilot()
        self.assertEqual(a.step(0.0, see(), CONF, BRAKE), (0.4, 0.0))
        self.assertEqual(a.step(0.1, see(dist=TURN_AT + 20), CONF, BRAKE), (0.4, 0.0))
        self.assertEqual(a.state, "cruise")

    def test_turns_to_the_clearer_side_then_goes_on(self):
        a = ap.Autopilot()
        a.step(0.0, see(), CONF, BRAKE)
        thr, steer = a.step(0.1, see(dist=TURN_AT - 5, left=12, right=3), CONF, BRAKE)
        self.assertEqual(a.state, "turn")
        self.assertEqual(steer, -1.0)  # left is clearer
        self.assertGreater(thr, 0)
        # still near: keeps turning, even after turning far enough
        a.step(0.5, see(dist=TURN_AT, heading=math.radians(50)), CONF, BRAKE)
        self.assertEqual(a.state, "turn")
        # clear, but hasn't turned far enough yet
        a.step(0.6, see(dist=None, heading=math.radians(20)), CONF, BRAKE)
        self.assertEqual(a.state, "turn")
        self.assertEqual(a.step(0.7, see(dist=None, heading=math.radians(45)), CONF, BRAKE), (0.4, 0.0))
        self.assertEqual(a.state, "cruise")

    def test_without_a_heading_it_turns_for_a_while(self):
        a = ap.Autopilot()
        a.step(0.0, see(heading=None), CONF, BRAKE)
        a.step(0.1, see(dist=TURN_AT - 5, heading=None), CONF, BRAKE)
        a.step(0.5, see(heading=None), CONF, BRAKE)
        self.assertEqual(a.state, "turn")
        a.step(0.1 + ap.TURN_MIN_S + 0.05, see(heading=None), CONF, BRAKE)
        self.assertEqual(a.state, "cruise")

    def test_a_car_blocked_while_turning_backs_up_with_the_wheels_the_other_way(self):
        a = ap.Autopilot()
        a.step(0.0, see(), CONF, BRAKE)
        _, steer = a.step(0.1, see(dist=TURN_AT - 5, left=0, right=9), CONF, BRAKE)
        self.assertEqual(steer, 1.0)
        thr, steer = a.step(0.3, see(dist=BRAKE["stop"] + 2, travel=100), CONF, BRAKE)
        self.assertEqual(a.state, "back")
        self.assertLess(thr, 0)
        self.assertEqual(steer, -1.0)
        a.step(0.6, see(dist=BRAKE["stop"] + 4, travel=100 + ap.BACK_CM - 5), CONF, BRAKE)
        self.assertEqual(a.state, "back")
        thr, steer = a.step(0.9, see(dist=BRAKE["stop"] + 8, travel=100 + ap.BACK_CM), CONF, BRAKE)
        self.assertEqual(a.state, "turn")
        self.assertEqual((thr > 0, steer), (True, 1.0))  # turns the same way again

    def test_a_slow_back_up_still_makes_room(self):
        """On the real car (thick carpet, tired batteries) it backed up at about 4 cm/s, and every
        back-up ended after 2.5 s at 10 cm: too little room for a long car to turn."""
        a = ap.Autopilot()
        blocked_while_turning(a)
        self.assertEqual(a.state, "back")
        now, travel = 0.3, 100.0
        while a.state == "back" and now < 0.3 + ap.BACK_MAX_S + 1:
            now, travel = now + 0.25, travel + 1.0  # 4 cm/s
            a.step(now, see(dist=BRAKE["stop"] + 4, travel=travel, speed=-4.0), CONF, BRAKE)
        self.assertEqual(a.state, "turn")
        self.assertGreaterEqual(travel - 100, ap.BACK_CM)  # the whole way, not cut short by the clock

    def test_backing_up_is_short_even_if_the_wheels_say_otherwise(self):
        a = ap.Autopilot()
        a.step(0.0, see(), CONF, BRAKE)
        a.step(0.1, see(dist=TURN_AT - 5), CONF, BRAKE)
        a.step(0.2, see(dist=BRAKE["stop"]), CONF, BRAKE)
        self.assertEqual(a.state, "back")
        a.step(0.2 + ap.BACK_MAX_S + 0.01, see(dist=BRAKE["stop"]), CONF, BRAKE)
        self.assertEqual(a.state, "turn")

    def test_backs_up_only_as_far_as_the_map_shows_room(self):
        a = ap.Autopilot()
        blocked_while_turning(a, behind=ap.BACK_SPARE + 15)
        self.assertEqual(a.state, "back")
        a.step(0.5, see(dist=BRAKE["stop"] + 4, travel=108, behind=ap.BACK_SPARE + 7), CONF, BRAKE)
        self.assertEqual(a.state, "back")
        thr, steer = a.step(0.7, see(dist=BRAKE["stop"] + 6, travel=115, behind=ap.BACK_SPARE), CONF, BRAKE)
        self.assertEqual(a.state, "turn")  # 15 cm back, not BACK_CM: the map showed something there
        self.assertEqual((thr > 0, steer), (True, 1.0))
        self.assertIn("map", a.note)

    def test_a_car_with_no_room_behind_waits_instead_of_reversing_into_it(self):
        a = ap.Autopilot()
        self.assertEqual(blocked_while_turning(a, behind=ap.BACK_SPARE + 2), (0.0, 0.0))
        self.assertEqual(a.state, "boxed")
        self.assertEqual(a.step(1.0, see(dist=BRAKE["stop"] + 2, behind=ap.BACK_SPARE + 2), CONF, BRAKE), (0.0, 0.0))
        self.assertIn("Boxed in", a.note)
        # whatever was ahead moved away
        self.assertEqual(a.step(2.0, see(dist=None, behind=ap.BACK_SPARE + 2), CONF, BRAKE), (0.4, 0.0))
        self.assertEqual(a.state, "cruise")

    def test_a_stall_while_backing_up_means_something_unseen_behind(self):
        a = ap.Autopilot()
        blocked_while_turning(a)
        self.assertEqual(a.state, "back")
        a.step(0.5, see(dist=BRAKE["stop"] + 10, travel=100, speed=0.0), CONF, BRAKE)
        thr, _ = a.step(0.5 + ap.STALL_S + 0.05, see(dist=BRAKE["stop"] + 10, travel=100, speed=0.0), CONF, BRAKE)
        self.assertEqual((a.state, thr > 0), ("turn", True))  # forwards again, turning
        # still too close to turn, and the map shows nothing behind, but it bumped into something there
        self.assertEqual(a.step(2.5, see(dist=BRAKE["stop"] + 2), CONF, BRAKE), (0.0, 0.0))
        self.assertEqual(a.state, "boxed")
        a.step(3.0, see(), CONF, BRAKE)  # clear ahead: drives off, and may back up again later
        self.assertEqual(a.state, "cruise")
        self.assertFalse(a.bumped)

    def test_a_tank_with_no_room_behind_keeps_turning_the_other_way(self):
        a = ap.Autopilot()
        a.step(0.0, see(tank=True), CONF, BRAKE)
        a.step(0.1, see(dist=BRAKE["stop"] + 2, tank=True, left=0, right=5), CONF, BRAKE)
        self.assertEqual(a.side, 1)
        thr, steer = a.step(0.1 + ap.TURN_MAX_S + 0.05, see(dist=BRAKE["stop"] + 2, tank=True, behind=ap.BACK_SPARE),
                            CONF, BRAKE)
        self.assertEqual(a.state, "turn")
        self.assertEqual(thr, 0.0)
        self.assertLess(steer, 0)  # turning on the spot the other way, instead of backing up

    def test_a_tank_turns_on_the_spot_and_never_backs_up_for_room(self):
        a = ap.Autopilot()
        a.step(0.0, see(tank=True), CONF, BRAKE)
        thr, steer = a.step(0.1, see(dist=BRAKE["stop"] + 2, tank=True, left=0, right=5), CONF, BRAKE)
        self.assertEqual((a.state, thr), ("turn", 0.0))
        self.assertGreater(steer, 0)
        a.step(0.3, see(dist=BRAKE["stop"] + 2, tank=True, speed=10), CONF, BRAKE)
        self.assertEqual(a.state, "turn")
        for now in (1.0, 2.0, 3.0):  # no forward speed while it turns on the spot: that isn't a stall
            a.step(now, see(dist=BRAKE["stop"] + 2, tank=True, speed=0.0), CONF, BRAKE)
        self.assertEqual(a.state, "turn")

    def test_cruising_towards_a_goal_steers_to_it(self):
        a = ap.Autopilot()
        thr, steer = a.step(0.0, dict(see(), goal=(math.radians(30), 200.0)), CONF, BRAKE)  # off to the left
        self.assertEqual(thr, 0.4)
        self.assertLess(steer, 0)
        thr, steer = a.step(0.1, dict(see(), goal=(math.radians(-5), 40.0)), CONF, BRAKE)  # nearly there, a bit right
        self.assertLess(thr, 0.4)
        self.assertGreater(steer, 0)
        self.assertIn("back to the start", a.note)
        # something in the way still comes first
        a.step(0.2, dict(see(dist=TURN_AT - 5), goal=(0.0, 200.0)), CONF, BRAKE)
        self.assertEqual(a.state, "turn")

    def test_a_tank_faces_the_goal_on_the_spot(self):
        a = ap.Autopilot()
        thr, steer = a.step(0.0, dict(see(tank=True, speed=0.0), goal=(math.radians(120), 200.0)), CONF, BRAKE)
        self.assertEqual(thr, 0.0)
        self.assertLess(steer, 0)
        for now in (1.0, 2.0, 3.0):  # turning on the spot isn't a stall
            a.step(now, dict(see(tank=True, speed=0.0), goal=(math.radians(100), 200.0)), CONF, BRAKE)
        self.assertEqual(a.state, "cruise")

    def test_a_felt_mark_ahead_counts_like_something_seen(self):
        a = ap.Autopilot()
        a.step(0.0, see(), CONF, BRAKE)
        a.step(0.1, dict(see(), felt=TURN_AT - 5), CONF, BRAKE)  # the sensor sees nothing; the map remembers
        self.assertEqual(a.state, "turn")

    def test_spinning_wheels_back_off_at_once(self):
        """Wheels turning against a table leg it can't see: the wheels' speed looks fine, so the stall
        check alone never fired; the map's slip check does."""
        a = ap.Autopilot()
        a.step(0.0, see(), CONF, BRAKE)
        a.step(1.0, see(speed=10.0), CONF, BRAKE)
        self.assertEqual(a.state, "cruise")
        thr, _ = a.step(ap.STALL_S + 0.1, dict(see(speed=10.0), slipping=True), CONF, BRAKE)
        self.assertEqual(a.state, "back")
        self.assertLess(thr, 0)

    def test_stuck_backing_at_full_lock_tries_straight_first(self):
        """On the real car, on thick carpet, it got stuck backing at full lock with nothing behind: the
        front wheels ploughed the pile and the back ones spun. Straight, it would have moved."""
        a = ap.Autopilot()
        blocked_while_turning(a)
        self.assertEqual(a.state, "back")
        thr, steer = a.step(0.3 + ap.STALL_S + 0.1, dict(see(dist=BRAKE["stop"] + 4, travel=100), slipping=True),
                            CONF, BRAKE)
        self.assertEqual(a.state, "unstick")
        self.assertEqual((thr < 0, steer), (True, 0.0))  # back, wheels straight
        a.step(0.3 + ap.STALL_S + 0.6, see(dist=BRAKE["stop"] + 6, travel=100 + ap.UNSTICK_CM), CONF, BRAKE)
        self.assertEqual(a.state, "turn")  # it moved: it was grip
        self.assertFalse(a.bumped)

    def test_stuck_straight_too_means_something_is_there(self):
        a = ap.Autopilot()
        blocked_while_turning(a)
        start = 0.3 + ap.STALL_S + 0.1
        a.step(start, dict(see(dist=BRAKE["stop"] + 4, travel=100), slipping=True), CONF, BRAKE)
        self.assertEqual(a.state, "unstick")
        a.step(start + ap.UNSTICK_S + 0.1, see(dist=BRAKE["stop"] + 4, travel=101), CONF, BRAKE)
        self.assertTrue(a.bumped)
        self.assertEqual(a.state, "boxed")  # too close to turn, and now sure something is behind

    def test_boxed_in_tries_backing_out_straight_now_and_then(self):
        a = ap.Autopilot()
        blocked_while_turning(a, behind=ap.BACK_SPARE + 2)
        self.assertEqual(a.state, "boxed")
        self.assertEqual(a.step(1.0, see(dist=BRAKE["stop"] + 2, behind=ap.BACK_SPARE + 2), CONF, BRAKE), (0.0, 0.0))
        thr, steer = a.step(0.3 + ap.BOXED_RETRY_S + 0.1, see(dist=BRAKE["stop"] + 2, behind=ap.BACK_SPARE + 2),
                            CONF, BRAKE)
        self.assertEqual(a.state, "unstick")
        self.assertEqual((thr < 0, steer), (True, 0.0))

    def test_no_fresh_reading_waits(self):
        a = ap.Autopilot()
        a.step(0.0, see(), CONF, BRAKE)
        self.assertEqual(a.step(0.1, see(fresh=False), CONF, BRAKE), (0.0, 0.0))
        self.assertEqual(a.state, "blind")
        self.assertEqual(a.step(0.2, see(), CONF, BRAKE), (0.4, 0.0))

    def test_stalled_wheels_back_off(self):
        a = ap.Autopilot()
        a.step(0.0, see(speed=0.0), CONF, BRAKE)
        a.step(1.0, see(speed=0.0), CONF, BRAKE)
        self.assertEqual(a.state, "cruise")
        thr, _ = a.step(1.0 + ap.STALL_S + 0.05, see(speed=0.0), CONF, BRAKE)
        self.assertEqual(a.state, "back")
        self.assertLess(thr, 0)

    def test_meeting_something_again_soon_keeps_turning_the_same_way(self):
        a = ap.Autopilot()
        a.step(0.0, see(heading=None), CONF, BRAKE)
        a.step(0.1, see(dist=TURN_AT - 5, heading=None, left=0, right=9), CONF, BRAKE)
        a.step(2.0, see(heading=None), CONF, BRAKE)  # turned right, clear again
        self.assertEqual(a.state, "cruise")
        _, steer = a.step(3.0, see(dist=TURN_AT - 5, heading=None, left=9, right=0), CONF, BRAKE)
        self.assertEqual(steer, 1.0)  # still right: it's going round something


class PretendCar:
    """Drives along a line towards a wall `wall` cm ahead. reverse: forward drives it backwards;
    steer_reverse: right steers it left. gyro: it has one (2° of turn per cm at full lock)."""

    def __init__(self, wall=60.0, reverse=False, stuck=False, reach=70.0, gyro=False, steer_reverse=False, coast=0.0):
        self.pos = self.travel = self.th = self.last = 0.0
        self.coast = coast  # cm it rolls on after the throttle goes to 0
        self.wall, self.reverse, self.stuck, self.reach = wall, reverse, stuck, reach
        self.gyro, self.steer_reverse = gyro, steer_reverse

    def see(self, now):
        d = self.wall - self.pos
        return {"dist": d if d <= self.reach else None, "hit": d <= self.reach, "fresh": True, "at": now,
                "travel": self.travel, "gyro": self.gyro, "heading": math.radians(self.th) if self.gyro else None}

    def run(self, check, limit=20.0):
        now = 0.0
        while now < limit:
            thr, steer, res = check.step(now, self.see(now))
            self.steered = getattr(self, "steered", False) or steer != 0.0
            if res is not None:
                return res
            if not self.stuck:
                dx = thr / ap.CHECK_THROTTLE * 2.0 * (-1 if self.reverse else 1)  # 2 cm per 0.1 s
                if thr == 0 and self.last != 0:
                    dx = math.copysign(self.coast, self.last) * (-1 if self.reverse else 1)
                self.last = thr
                self.pos += dx
                self.travel += abs(dx)
                self.th -= dx * 2.0 * steer * (-1 if self.steer_reverse else 1)  # right turns clockwise
            now += 0.1
        raise AssertionError("the check never finished")


class DriveCheckTest(unittest.TestCase):
    def test_forward_is_forward(self):
        car = PretendCar()
        res = car.run(ap.DriveCheck())
        self.assertEqual((res["ok"], res["confirmed"]), (True, True), res)
        self.assertIn("Forward is forward", res["note"])
        self.assertAlmostEqual(car.pos, 0.0, delta=2.5)  # back where it started
        self.assertGreaterEqual(car.travel, 2 * ap.CHECK_CM)

    def test_a_reversed_drive_motor_is_caught(self):
        res = PretendCar(reverse=True).run(ap.DriveCheck())
        self.assertFalse(res["ok"])
        self.assertIn("Forward drives the car backwards", res["note"])
        self.assertIn("Reverse", res["note"])

    def test_driving_out_of_reach_going_forward_is_backwards(self):
        res = PretendCar(wall=65, reverse=True).run(ap.DriveCheck())  # 65 cm, then 75: past the 70 cm reach
        self.assertFalse(res["ok"])
        self.assertIn("went out of reach", res["note"])
        res = PretendCar(wall=75).run(ap.DriveCheck())  # 75, then 65: into reach
        self.assertEqual((res["ok"], res["confirmed"]), (True, True), res)

    def test_it_ends_where_it_began_even_if_it_rolls_on(self):
        for gyro in (False, True):
            car = PretendCar(coast=3.0, gyro=gyro)
            res = car.run(ap.DriveCheck())
            self.assertTrue(res["confirmed"], res)
            self.assertAlmostEqual(car.pos, 0.0, delta=1.0)
            self.assertAlmostEqual(car.th, 0.0, delta=2.0)

    def test_nose_up_to_something_it_backs_up_first(self):
        """On the real car, Test 3 left the nose 19 cm from something: forward only met the brake."""
        for gyro in (False, True):
            car = PretendCar(wall=30, gyro=gyro, coast=2.0)
            check = ap.DriveCheck()
            res = car.run(check)
            self.assertEqual(check.first, -1)
            self.assertTrue(res["ok"] and res["confirmed"], res)
            self.assertAlmostEqual(car.pos, 0.0, delta=1.0)  # ends where it began
        res = PretendCar(wall=30, reverse=True).run(ap.DriveCheck())
        self.assertFalse(res["ok"])  # still catches a reversed drive
        self.assertIn("backwards", res["note"])

    def test_without_a_gyro_the_wheels_stay_straight(self):
        car = PretendCar()
        car.run(ap.DriveCheck())
        self.assertFalse(car.steered)

    def test_the_gyro_confirms_it_with_nothing_in_reach(self):
        car = PretendCar(wall=300, gyro=True)
        res = car.run(ap.DriveCheck())
        self.assertEqual((res["ok"], res["confirmed"]), (True, True), res)
        self.assertIn("gyro saw it turn the right way", res["note"])
        self.assertTrue(car.steered)
        self.assertAlmostEqual(car.th, 0.0, delta=3)  # back the way it was facing

    def test_a_tank_drives_the_check_straight_even_with_a_gyro(self):
        car = PretendCar(gyro=True)
        car.see = lambda now, f=car.see: dict(f(now), tank=True)
        res = car.run(ap.DriveCheck())
        self.assertFalse(car.steered)  # turning a tank either way says nothing about forward
        self.assertTrue(res["confirmed"], res)  # the range sensor does

    def test_the_gyro_catches_a_reversed_drive_with_nothing_in_reach(self):
        res = PretendCar(wall=300, gyro=True, reverse=True).run(ap.DriveCheck())
        self.assertFalse(res["ok"])
        self.assertIn("disagree with the gyro", res["note"])

    def test_range_and_gyro_together_point_at_the_steering(self):
        res = PretendCar(gyro=True, steer_reverse=True).run(ap.DriveCheck())
        self.assertFalse(res["ok"])
        self.assertIn("steering is the wrong way round", res["note"])
        res = PretendCar(gyro=True, reverse=True).run(ap.DriveCheck())
        self.assertFalse(res["ok"])
        self.assertIn("Forward drives the car backwards", res["note"])

    def test_it_says_how_far_the_wheels_and_the_sensor_saw_it_go(self):
        res = PretendCar(gyro=True).run(ap.DriveCheck())
        self.assertAlmostEqual(res["wheels"], ap.CHECK_CM, delta=2.5)
        self.assertAlmostEqual(res["seen"], ap.CHECK_CM, delta=2.5)

    def test_nothing_in_range_carries_on_unconfirmed(self):
        res = PretendCar(wall=300).run(ap.DriveCheck())
        self.assertEqual((res["ok"], res["confirmed"]), (True, False))
        self.assertIn("nothing was within", res["note"])

    def test_wheels_that_dont_turn_fail(self):
        res = PretendCar(stuck=True).run(ap.DriveCheck())
        self.assertFalse(res["ok"])
        self.assertIn("hardly turned", res["note"])

    def test_waits_for_a_reading_first(self):
        check, car = ap.DriveCheck(), PretendCar()
        blind = dict(car.see(0.0), fresh=False)
        self.assertEqual(check.step(0.0, blind), (0.0, 0.0, None))
        self.assertEqual(check.step(1.0, blind), (0.0, 0.0, None))
        self.assertEqual(check.phase, "start")


class ArcCar:
    """A pretend car that turns on a circle of radius `radius` cm at full lock (a tank: on the spot),
    2 cm per step forward, with a gyro. `wall`: something this far ahead stops it going forward."""

    def __init__(self, radius=40.0, tank=False, wall=None, stuck=False, spin=False):
        self.radius, self.tank, self.wall, self.stuck, self.spin = radius, tank, wall, stuck, spin
        self.x = self.y = self.th = self.travel = 0.0

    def see(self, now):
        near = self.wall is not None and self.wall - self.x
        return {"dist": near if near is not False and near is not None else None,
                "hit": near is not False and near is not None, "fresh": True, "at": now, "heading": self.th,
                "gyro": True, "travel": self.travel, "tank": self.tank, "x": self.x, "y": self.y,
                "clear_left": 0, "clear_right": 0, "behind": None}

    def run(self, man, limit=200.0):
        now = 0.0
        while now < limit:
            thr, steer, res = man.step(now, self.see(now), BRAKE)
            if res is not None:
                return res
            if not self.stuck:
                if self.tank:
                    self.th -= math.radians(6) * steer / ap.MOVE_THROTTLE  # on the spot, right is clockwise
                else:
                    ds = 2.0 * thr / ap.MOVE_THROTTLE
                    if self.wall is not None and ds > 0 and self.x + ds > self.wall - BRAKE["stop"]:
                        ds = 0.0  # the brake holds it
                    self.travel += abs(ds)
                    if not self.spin:  # spinning: the wheels turn, the car stays put
                        self.th -= ds / self.radius * steer
                        self.x += ds * math.cos(self.th)
                        self.y += ds * math.sin(self.th)
            now += 0.1
        raise AssertionError("never finished")


class ManoeuvreTest(unittest.TestCase):
    def test_test_3_drives_a_full_circle_each_way(self):
        res = ArcCar(radius=40).run(ap.Circle())
        self.assertTrue(res["ok"], res)
        for side in ("right", "left"):
            self.assertAlmostEqual(res["circles"][side], 2 * math.pi * 40, delta=6)

    def test_test_3_stops_for_something_in_the_way(self):
        res = ArcCar(radius=40, wall=0.0).run(ap.Circle())  # right in front of a wall
        self.assertFalse(res["ok"])
        self.assertIn("in the way", res["note"])

    def test_test_3_measures_from_part_of_a_circle(self):
        """On the real car something came within reach 67° into the circle; that was still enough."""
        car = ArcCar(radius=40, wall=50.0)
        res = car.run(ap.Circle())  # the wall ends it about 50° round
        self.assertFalse(res["ok"])
        self.assertIn("part of the circle", res["note"])
        self.assertAlmostEqual(res["circles"]["right"], 2 * math.pi * 40, delta=12)
        # and it went back along its arc to where it began (the owner asked for that)
        self.assertIn("drove back to where it began", res["note"])
        self.assertLess(math.hypot(car.x, car.y), 3)
        self.assertLess(abs(math.degrees(car.th)), 5)

    def test_test_3_stops_if_the_wheels_do(self):
        res = ArcCar(stuck=True).run(ap.Circle())
        self.assertFalse(res["ok"])
        self.assertIn("stopped turning", res["note"])

    def test_test_3_going_back_stops_for_something_behind(self):
        car = ArcCar(radius=40, wall=50.0)
        see = car.see
        car.see = lambda now: dict(see(now), behind=ap.BACK_SPARE)  # the map: something right behind
        res = car.run(ap.Circle())
        self.assertIn("stopped", res["note"])
        self.assertIn("something behind", res["note"])

    def test_test_4_turns_round_in_legs_near_the_same_spot(self):
        car = ArcCar(radius=40)
        res = car.run(ap.UTurn(side=1))
        self.assertTrue(res["ok"], res)
        self.assertGreaterEqual(res["turned"], ap.UTURN_DEG)
        self.assertGreater(res["legs"], 2)  # forward and back, not one big circle
        self.assertLess(res["drift"], 60)

    def test_test_4_with_a_wall_ahead_uses_shorter_legs(self):
        res = ArcCar(radius=40, wall=35.0).run(ap.UTurn(side=1))
        self.assertTrue(res["ok"], res)

    def test_test_4_that_cannot_finish_goes_back_to_where_it_began(self):
        keep = ap.UTURN_LEGS
        ap.UTURN_LEGS = 3  # too few legs to turn round: it gives up
        try:
            car = ArcCar(radius=40)
            res = car.run(ap.UTurn(side=1))
        finally:
            ap.UTURN_LEGS = keep
        self.assertFalse(res["ok"])
        self.assertIn("went back over its legs to where it began", res["note"])
        self.assertLess(math.hypot(car.x, car.y), 3)
        self.assertLess(abs(math.degrees(car.th)), 5)

    def test_spinning_wheels_stop_tests_3_and_4(self):
        """On the real car (thick carpet, flat batteries) Test 4's legs each counted 12 cm on the wheels
        while the gyro saw no turning at all: the car wasn't going anywhere."""
        for man, name in ((ap.Circle(), "Test 3"), (ap.UTurn(side=1), "Test 4")):
            res = ArcCar(spin=True).run(man)
            self.assertFalse(res["ok"])
            self.assertTrue(res["note"].startswith(name + " stopped"), res["note"])
            self.assertIn("spinning", res["note"])
            self.assertNotIn("went back", res["note"])

    def test_test_4_boxed_in_gives_up(self):
        res = ArcCar(stuck=True).run(ap.UTurn(side=1))
        self.assertFalse(res["ok"])
        self.assertIn("boxed in", res["note"])

    def test_a_tank_turns_round_on_the_spot(self):
        car = ArcCar(tank=True)
        res = car.run(ap.UTurn(side=1))
        self.assertTrue(res["ok"], res)
        self.assertEqual((car.x, car.y), (0.0, 0.0))

    def test_the_summary_is_the_manoeuvre_s_own(self):
        t = {"kind": "circle", "travel0": 0.0, "turns": 0, "backs": 0, "boxed": 0, "check": "Forward is forward: x."}
        self.assertEqual(ap.test_summary("Test 3 finished.", t), "Test 3 finished. Before it set off: forward is forward: x.")


class InputTest(unittest.TestCase):
    def test_stands_in_for_the_sticks_the_controls_use(self):
        car = mapping.validate(mapping.CAR)
        out = ap.as_input({"lx": 0.9, "ry": 0.2, "hand": True, "auto": True}, car, 0.5, -1.0)
        self.assertEqual((out["ry"], out["lx"], out["rx"], out["ly"]), (-0.5, -1.0, 0.0, 0.0))
        self.assertTrue(out["hand"] and out["auto"])  # the handbrake still works
        self.assertFalse(out["pad"])  # no stick calibration on made-up values
        m = mapping.validate(dict(mapping.CAR, drive={"throttle": "R2-L2", "steer": "LX", "turn": 100}))
        out = ap.as_input({}, m, -0.4, 0.0)
        self.assertEqual((out["r2"], out["l2"]), (0.0, 0.4))

    def test_a_pushed_stick_takes_over(self):
        self.assertFalse(ap.taking_over({"lx": 0.1, "ry": -0.2, "r2": 0.0}))
        self.assertTrue(ap.taking_over({"lx": 0.0, "ry": -0.6}))
        self.assertTrue(ap.taking_over({"r2": 0.5}))

    def test_test_drive_summary(self):
        t = {"travel0": 100.0, "travel": 184.4, "turns": 3, "backs": 1, "boxed": 0}
        self.assertEqual(ap.test_summary("Test finished.", t),
                         "Test finished. It drove 84 cm, turned 3 times and backed up once.")
        t.update(turns=2, backs=0, boxed=1)
        self.assertEqual(ap.test_summary("X.", t), "X. It drove 84 cm, turned twice and was boxed in once.")
        t.update(turns=0, boxed=0)
        self.assertEqual(ap.test_summary("X.", t), "X. It drove 84 cm without having to turn.")

    def test_settings(self):
        self.assertEqual(ap.settings(None), {"mode": "off", "speed": ap.CRUISE, "record": True, "floor": "unknown"})
        self.assertEqual(ap.settings({"mode": "fly", "speed": 500, "record": "no", "floor": "lava"}),
                         {"mode": "off", "speed": 80, "record": True, "floor": "unknown"})
        self.assertFalse(ap.settings({"record": False})["record"])
        self.assertEqual(ap.settings({"floor": "carpet"})["floor"], "carpet")
        self.assertEqual(ap.settings({"mode": "sensors", "speed": "x"})["speed"], ap.CRUISE)

    def test_what_it_needs(self):
        car = mapping.validate(mapping.CAR)
        lay = c.worldmap.layout(car)
        self.assertIsNone(ap.ready(car, lay, "ir", 1))
        self.assertIn("infrared or ultrasonic", ap.ready(car, lay, None, 0))
        self.assertIn("doesn't face ahead", ap.ready(car, lay, "us", 0))
        self.assertIn("drive ports", ap.ready(car, None, "ir", 1))
        trig = mapping.validate(dict(mapping.CAR, drive={"throttle": "R2", "steer": "LX", "turn": 100}))
        self.assertIn("trigger", ap.ready(trig, lay, "ir", 1))


def inside(px, py, box, margin=0.0):
    x0, y0, x1, y1 = box
    return x0 - margin <= px <= x1 + margin and y0 - margin <= py <= y1 + margin


class PracticeCarTest(unittest.TestCase):
    """The practice car in its room (2.8 x 1.8 m, two boxes), infrared sensor ahead."""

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
        m = mapping.validate(dict(mapping.CAR, auto={"mode": "sensors", "speed": 60}))
        self.link.set_mapping(m)
        self.assertTrue(self.link.connect("127.0.0.1"))
        t = time.monotonic()
        while self.link.world.eye_now()[0] is None and time.monotonic() - t < 3:
            time.sleep(0.05)
        self.arm(centred=True)
        self.still = {"lx": 0.0, "ly": 0.0, "rx": 0.0, "ry": 0.0, "l2": 0.0, "r2": 0.0, "pad": False}

    def arm(self, centred=False):
        """Motors on. centred: as if the steering had been found already, which the practice car
        takes about 5 s for: the tests that aren't about that skip it."""
        self.epoch = self.link.arm(self.link.status()["epoch"])["epoch"]
        if centred:
            with self.link.lock:
                self.link.steer_found = self.epoch
                self.link.check_res = (self.epoch, {"ok": True, "confirmed": True, "note": ""})

    def tearDown(self):
        self.link.disconnect()

    def hold(self, seconds, inp, watch=None):
        t = time.monotonic()
        while time.monotonic() - t < seconds:
            self.assertTrue(self.link.set_input(inp, self.epoch), self.link.status()["stopWhy"])
            if watch:
                watch()
            time.sleep(0.03)

    def test_wanders_the_room_without_running_into_anything(self):
        start = self.fake.pose
        boxes = [(70, -10, 100, 30), (140, -75, 175, -45)]
        hits, states = [], set()
        r = c.worldmap.ROBOT

        def watch():
            x, y, th = self.fake.pose
            fx, fy = x + r["eyeAhead"] / 10 * math.cos(th), y + r["eyeAhead"] / 10 * math.sin(th)
            if not inside(fx, fy, (-60, -90, 220, 90)) or any(inside(fx, fy, b) for b in boxes):
                hits.append((round(fx), round(fy)))
            states.add(self.link.status()["auto"]["state"])
        self.hold(14, dict(self.still, auto=True), watch)
        x, y, _ = self.fake.pose
        self.assertEqual(hits, [], "the car's nose went into a wall or a box")
        self.assertGreater(self.link.world.travelled(), 100, "it hardly moved")
        self.assertIn("turn", states)
        self.assertNotEqual((round(x), round(y)), (round(start[0]), round(start[1])))

    def test_letting_go_stops_it_and_it_drives_only_when_switched_on(self):
        self.hold(2.0, dict(self.still, auto=True))
        self.assertGreater(abs(self.link.world.speed), 1)
        self.hold(1.0, self.still)  # button let go: the sticks are at rest
        self.assertLess(abs(self.link.world.speed), 1)
        self.assertEqual(self.link.status()["auto"]["state"], "ready")

        self.link.set_mapping(mapping.validate(dict(mapping.CAR, auto={"mode": "off"})))
        self.hold(1.5, dict(self.still, auto=True))
        self.assertLess(abs(self.link.world.speed), 1)
        self.assertEqual(self.link.status()["auto"]["state"], "off")

    def until_driving(self, inp, limit=10.0):
        """Holds inp until self-driving is past the steering search; returns how long that took and the states seen."""
        t, states = time.monotonic(), []
        self.hold(0.1, inp)  # what the status said before this input is older than the console's next tick
        while time.monotonic() - t < limit:
            self.assertTrue(self.link.set_input(inp, self.epoch), self.link.status()["stopWhy"])
            a = self.link.status()["auto"]
            if not states or states[-1] != a["state"]:
                if a["state"] == "checking":
                    self.pose_before = self.fake.pose
                elif states and states[-1] == "checking":
                    self.pose_after = self.fake.pose
                states.append(a["state"])
            if a["state"] not in ("ready", "centring", "checking"):
                break
            if a["state"] == "centring":  # (while checking, it does drive, a little)
                self.assertLess(abs(self.link.world.speed), 1, "it drove while the steering searched")
            time.sleep(0.03)
        return time.monotonic() - t, states

    def test_self_driving_finds_the_steering_first_once_per_motors_on(self):
        self.link.stop(self.epoch)
        self.arm()
        took, states = self.until_driving(dict(self.still, auto=True), limit=25)
        self.assertIn("centring", states)
        self.assertEqual(states[-1], "cruise", states)
        self.assertEqual(self.link.cal.job["state"], "done", self.link.cal.job)
        self.assertGreater(took, 1)
        self.hold(1.0, self.still)  # let go and hold again: no new search
        took, states = self.until_driving(dict(self.still, auto=True))
        self.assertNotIn("centring", states)
        self.link.stop(self.epoch)  # Motors off and on: it searches again
        self.arm()
        _, states = self.until_driving(dict(self.still, auto=True), limit=25)
        self.assertIn("centring", states)

    def test_self_driving_checks_forward_and_back_after_the_steering(self):
        # from wherever it was left, not facing the box it starts in front of: drive off by hand first
        self.hold(1.5, dict(self.still, ry=-0.5, lx=-1.0))
        self.hold(0.5, self.still)
        self.link.stop(self.epoch)
        self.arm()  # the real thing: steering first, then the check (the practice car's steering starts off centre)
        took, states = self.until_driving(dict(self.still, auto=True), limit=25)
        self.assertEqual([x for x in states if x in ("centring", "checking")], ["centring", "checking"], states)
        self.assertEqual(states[-1], "cruise", (states, self.link.status()["auto"]))
        self.assertIn("Forward is forward", self.link.status()["auto"]["check"])
        (x0, y0, th0), (x1, y1, th1) = self.pose_before, self.pose_after
        self.assertLess(math.hypot(x1 - x0, y1 - y0), 5, "the check didn't end where it began")
        self.assertLess(abs(math.degrees(th1 - th0)), 8)

    def test_a_reversed_drive_motor_stops_self_driving(self):
        m = mapping.validate(dict(mapping.CAR, auto={"mode": "sensors", "speed": 60}))
        for p, c in m["ports"].items():
            if c["mode"] == "speed":
                c["invert"] = not c.get("invert")
        self.link.set_mapping(mapping.validate(m))
        self.link.stop(self.epoch)
        self.arm()
        _, states = self.until_driving(dict(self.still, auto=True), limit=25)
        a = self.link.status()["auto"]
        self.assertEqual(a["state"], "unable", (states, a))
        self.assertRegex(a["note"], "Forward drives the car backwards|disagree with the gyro")
        self.hold(1.0, dict(self.still, auto=True))
        self.assertLess(abs(self.link.world.speed), 1)  # and it stays put

    def test_test_drive_counts_its_seconds_from_when_the_steering_is_centred(self):
        self.link.stop(self.epoch)
        self.arm()
        self.assertTrue(self.short_test(1.5)["ok"])
        took, states = self.until_driving(self.still, limit=25)
        self.assertGreater(took, 1.5)  # longer than the test itself, and it hasn't finished
        self.assertIn("centring", states)
        self.assertIsNotNone(self.link.status()["auto"]["test"])
        self.hold(2.0, self.still)
        last = self.link.status()["auto"]["last"]
        self.assertTrue(last.startswith("Test 2 finished."), last)

    def short_test(self, seconds=2.0, kind="roam"):
        keep, ap.TESTS = ap.TESTS, dict(ap.TESTS, **{kind: seconds})
        try:
            return self.link.test_drive(self.epoch, kind=kind)
        finally:
            ap.TESTS = keep

    def test_test_drive_runs_for_a_while_then_stops_by_itself(self):
        self.link.set_mapping(mapping.validate(dict(mapping.CAR, auto={"mode": "off"})))  # the button is the choice
        self.assertFalse(self.link.test_drive(self.epoch + 1)["ok"])  # an old page
        self.assertTrue(self.short_test(2.0)["ok"])
        self.hold(1.2, self.still)  # no button held, just the page sending
        self.assertGreater(abs(self.link.world.speed), 1)
        self.assertIsNotNone(self.link.status()["auto"]["test"])
        self.hold(1.5, self.still)
        st = self.link.status()["auto"]
        self.assertIsNone(st["test"])
        self.assertTrue(st["last"].startswith("Test 2 finished. It drove "), st["last"])
        self.hold(0.6, self.still)
        self.assertLess(abs(self.link.world.speed), 1)

    def test_test_1_goes_out_and_comes_back(self):
        keep = ap.HOME_OUT_CM, ap.TEST_SPEED
        # a short way out, faster than on a real car: the practice room is small and the tests should be quick
        ap.HOME_OUT_CM, ap.TEST_SPEED = 100.0, 80
        self.link.set_mapping(mapping.validate(dict(mapping.CAR, auto={"mode": "sensors", "speed": 80})))
        try:
            self.link.stop(self.epoch)
            self.arm()  # the whole thing: steering, the drive check, then out and back
            start = self.fake.pose
            self.assertTrue(self.short_test(50.0, kind="home")["ok"])
            far = []
            t = time.monotonic()
            while time.monotonic() - t < 55 and self.link.status()["auto"]["test"] is not None:
                self.hold(0.2, self.still)
                x, y, _ = self.fake.pose
                far.append(math.hypot(x - start[0], y - start[1]))
        finally:
            ap.HOME_OUT_CM, ap.TEST_SPEED = keep
        last = self.link.status()["auto"]["last"]
        self.assertTrue(last.startswith("Test 1 finished: after 1.0 m out, it came back to"), last)
        self.assertGreater(max(far), 40, "it hardly went anywhere")
        x, y, _ = self.fake.pose
        self.assertLess(math.hypot(x - start[0], y - start[1]), 45, last)  # really back, not just by the map

    def run_test(self, kind, limit=60):
        self.link.stop(self.epoch)
        self.arm()  # the whole thing: steering, the drive check, then the manoeuvre
        self.assertTrue(self.link.test_drive(self.epoch, kind=kind)["ok"])
        t = time.monotonic()
        while time.monotonic() - t < limit and self.link.status()["auto"]["test"] is not None:
            self.hold(0.2, self.still)
        return self.link.status()["auto"]["last"]

    def test_test_1_out_of_time_still_comes_back(self):
        keep = ap.HOME_OUT_CM, ap.TEST_SPEED, ap.TESTS
        ap.HOME_OUT_CM, ap.TEST_SPEED = 10000.0, 80  # far further than it can go in the time
        ap.TESTS = dict(ap.TESTS, home=6.0)
        self.link.set_mapping(mapping.validate(dict(mapping.CAR, auto={"mode": "sensors", "speed": 80})))
        try:
            start = self.fake.pose
            last = self.run_test("home", limit=90)
        finally:
            ap.HOME_OUT_CM, ap.TEST_SPEED, ap.TESTS = keep
        self.assertIn("it couldn't get 5 m out in time, so it came back early", last)
        x, y, _ = self.fake.pose
        self.assertLess(math.hypot(x - start[0], y - start[1]), 45, last)

    def test_test_3_measures_the_turning_circle_and_sets_the_steering_ratio(self):
        self.link.world.set_robot(dict(self.link.world.robot, steerRatio=0.4))  # wrong, as on the real car
        last = self.run_test("circle")
        self.assertTrue(last.startswith("Test 3 finished: a full circle each way."), last)
        self.assertIn("The steering ratio is set", last)
        t = time.monotonic()
        while self.link.world.robot["steerRatio"] == 0.4 and time.monotonic() - t < 2:
            time.sleep(0.05)
        # the practice car's front wheels turn as far as its steering motor: a ratio of 1
        self.assertAlmostEqual(self.link.world.robot["steerRatio"], 1.0, delta=0.15)

    def test_test_4_turns_round(self):
        start = self.fake.pose
        last = self.run_test("uturn")
        self.assertTrue(last.startswith("Test 4 finished: it turned round"), last)
        _, _, th = self.fake.pose
        turned = abs(math.degrees(math.atan2(math.sin(th - start[2]), math.cos(th - start[2]))))
        self.assertGreater(turned, 165)  # really round, not just by the gyro's count

    def test_tests_3_and_4_need_the_gyro(self):
        self.link.world.heading = lambda: (0.0, False)
        for kind in ("circle", "uturn"):
            r = self.link.test_drive(self.epoch, kind=kind)
            self.assertFalse(r["ok"])
            self.assertIn("gyro", r["error"])

    def test_test_1_needs_a_heading_it_can_trust(self):
        self.link.world.heading = lambda: (0.0, False)  # no gyro, and the turning circle not measured
        self.link.cal.steer_ratio = lambda: None
        r = self.link.test_drive(self.epoch, kind="home")
        self.assertFalse(r["ok"])
        self.assertIn("which way the car faces", r["error"])
        self.assertTrue(self.link.test_drive(self.epoch, kind="roam")["ok"])  # roaming doesn't need it

    def test_test_drive_is_slower(self):
        self.assertTrue(self.short_test(3.0)["ok"])
        top = []
        self.hold(2.0, self.still, lambda: top.append(abs(self.link.world.speed)))
        self.link.test_drive(self.epoch, "end")
        self.hold(1.0, self.still)
        quick = []
        self.hold(2.0, dict(self.still, auto=True), lambda: quick.append(abs(self.link.world.speed)))
        self.assertLess(max(top), max(quick) * 0.75)  # 30% against Speed 60%

    def test_stop_ends_the_test_drive_for_good(self):
        self.assertTrue(self.short_test(5.0)["ok"])
        self.hold(0.5, self.still)
        self.link.stop(self.epoch)
        self.assertIn("motors went off", self.link.status()["auto"]["last"])
        self.arm(centred=True)
        self.hold(1.0, self.still)
        self.assertLess(abs(self.link.world.speed), 1)
        self.assertIsNone(self.link.status()["auto"]["test"])

    def test_a_quiet_page_or_a_pushed_stick_ends_the_test_drive(self):
        self.assertTrue(self.short_test(5.0)["ok"])
        self.hold(0.5, self.still)
        time.sleep(c.INPUT_STALE_S + 0.3)  # the page stopped sending: lost focus, or closed
        st = self.link.status()
        self.assertIn("page stopped sending", st["auto"]["last"])
        self.assertIsNone(st["auto"]["test"])
        time.sleep(0.5)
        self.assertLess(abs(self.link.world.speed), 1)

        self.arm(centred=True)  # a quiet page switches Motors off too
        self.hold(0.5, self.still)
        self.assertLess(abs(self.link.world.speed), 1)  # and switching them on again doesn't bring the test back
        self.assertTrue(self.short_test(5.0)["ok"])
        self.hold(0.5, dict(self.still, ry=0.8))
        self.assertIn("you took over", self.link.status()["auto"]["last"])
        self.hold(1.0, self.still)
        self.assertLess(abs(self.link.world.speed), 1)

    def test_a_pushed_stick_takes_over(self):
        self.hold(1.0, dict(self.still, auto=True))
        self.hold(1.0, dict(self.still, auto=True, ry=0.8))  # pulled back: reverse, the driver's choice
        self.assertEqual(self.link.status()["auto"]["state"], "you")
        self.assertLess(self.link.world.speed, -1)


if __name__ == "__main__":
    unittest.main()
