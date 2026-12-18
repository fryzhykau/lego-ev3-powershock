"""Self-driving with the range sensor alone: the car wanders and steers clear of what it finds.

It drives only while someone holds a button (L1 on the controller, G on the keyboard) with Motors
on, and only when Self-driving is set to Sensors on the Driving page. It stands in for the sticks:
its throttle and steering go through the controls mapping like a controller's, then through the
obstacle brake, so Stop, the handbrake, the brake and the brick's watchdog all still apply.

One infrared or ultrasonic sensor sees a narrow line straight ahead, so the plan is simple:
  - cruise: drive ahead slowly;
  - turn:   something is near, so steer to the clearer side (the map remembers where things
            were seen) until it has turned a good way and the way ahead is clear;
  - back:   blocked while turning, or the wheels stalled: back up a little with the wheels turned
            the other way (a three-point turn), then turn again. The sensors only look ahead, but
            the map remembers what they saw before the car turned, so it backs up only as far as
            the map shows room, and stops if the wheels stall (it bumped into something unseen);
  - unstick: stuck with the wheels turned (the gyro sees no turning): the same way with them
            straight, briefly; if it moves, it was grip (thick carpet), not something in the way;
  - boxed:  a car too close to turn, with no room behind either: wait for the way ahead to clear,
            or for someone to drive it out, trying to back out straight every BOXED_RETRY_S;
  - blind:  no fresh reading: wait.
A stick pushed while it drives hands control back at once, for as long as the stick is held.
"""
import math

CRUISE = 40           # % of the stick it drives at, by default (the speed limit still applies on top)
TURN_SHARE = 0.6      # of the cruising speed, while turning or backing up
TURN_EXTRA = 15.0     # cm: start turning this far beyond where the brake starts slowing down
CLEAR_EXTRA = 15.0    # cm: ... and the way counts as clear again this much further than that
TURN_MIN_DEG = 40.0   # turn at least this far before going straight again ...
TURN_MIN_S = 1.2      # ... or for this long, when the heading can't be trusted (no gyro, steering not measured)
TURN_MAX_S = 4.0      # a turn that takes longer than this is stuck: back up
BACK_CM = 25.0        # back up this far (the sensor looks ahead, so backing up is blind: keep it short) ...
BACK_MAX_S = 7.0      # ... or for this long at most: on thick carpet with tired batteries a car backed up
                      # at 4 cm/s, so a shorter limit left it 10 cm back, too little room to turn
UNSTICK_S = 2.0       # stuck with the wheels turned: the same way with them straight for this long at most ...
UNSTICK_CM = 6.0      # ... and if it moves this far, it was grip, not something in the way
BOXED_RETRY_S = 8.0   # boxed in this long: try backing out straight
BACK_SPARE = 12.0     # cm: stop this far short of anything the map shows behind (the tail behind the axle, map slack)
BACK_MIN = 5.0        # cm: less room than this behind isn't worth backing into
STALL_S = 1.5         # driving, but the wheels haven't moved for this long: stalled
STALL_CMS = 2.0       # cm/s: slower than this is standing still
TAKEOVER = 0.3        # a stick pushed further than this takes over from the autopilot
AGAIN_S = 3.0         # hitting something again this soon after a turn: keep turning the same way
TEST_SPEED = 30       # the page's tests drive at no more than this % (or Speed, if that's lower)
TESTS = {             # ... and stop by themselves after this long at most
    "home": 120.0,    # Test 1: out at least HOME_OUT_CM, then back to where it started
    "roam": 60.0,     # Test 2: free roam
    "circle": 150.0,  # Test 3: a full circle each way at full lock (measures the turning circle)
    "uturn": 90.0,    # Test 4: turn round, 180 degrees, as near the same spot as it can
}
MANOEUVRES = ("circle", "uturn")  # tests that drive a set manoeuvre rather than roam
HOME_EXTRA_S = 60.0   # Test 1 out of time before it got that far: this long more to come back
HOME_OUT_CM = 500.0   # Test 1 drives at least this far (by the wheels) before heading back
HOME_ARRIVE_CM = 20.0  # ... and is back once the map puts it this close to the start
HOME_NEAR_CM = 60.0   # ... or, once it has been this close, as soon as it gets further away again
HOME_PASSED_CM = 15.0  # ... by this much (a car can't always turn tightly enough to hit the spot)
GOAL_GAIN = 1.5       # steering per radian the goal is off to one side
GOAL_SLOW_CM = 60.0   # nearer the goal than this, it slows down
MODES = ("off", "sensors")
FLOORS = ("unknown", "hardwood", "tiles", "carpet", "rug", "other")  # what it drives on, for the drive recordings
BOXED = "Boxed in: too close to turn, and something behind. Drive it out with the sticks, then let go."


def settings(d):
    """Checked self-driving settings, kept with the controls."""
    d = d if isinstance(d, dict) else {}
    out = {"mode": d.get("mode") if d.get("mode") in MODES else "off", "speed": CRUISE,
           "record": d.get("record") is not False, "floor": d.get("floor") if d.get("floor") in FLOORS else "unknown"}
    try:
        out["speed"] = int(max(15, min(80, float(d.get("speed", CRUISE)))))
    except (TypeError, ValueError, OverflowError):
        pass
    return out


def times(n):
    return "once" if n == 1 else "twice" if n == 2 else f"{n} times"


def test_summary(why, test):
    """How a Test drive went, in a sentence for the page."""
    after = f" Before it set off: {test['check'][0].lower()}{test['check'][1:]}" if test.get("check") else ""
    if test.get("kind") in MANOEUVRES:
        return f"{why}{after}"  # the manoeuvre says what it did
    cm = max(0.0, test.get("travel", test["travel0"]) - test["travel0"])
    did = [f"{what} {times(test[k])}" for what, k in (("turned", "turns"), ("backed up", "backs"),
                                                       ("was boxed in", "boxed")) if test[k]]
    if not did:
        return f"{why} It drove {cm:.0f} cm without having to turn.{after}"
    return (f"{why} It drove {cm:.0f} cm, " + (" and ".join(did) if len(did) < 3 else f"{did[0]}, {did[1]} and {did[2]}")
            + f".{after}")


def taking_over(inp):
    """Is someone pushing a stick or trigger? Then they drive, not the autopilot."""
    return any(abs(float(inp.get(k, 0) or 0)) > TAKEOVER for k in ("lx", "ly", "rx", "ry", "l2", "r2"))


def as_input(inp, mapping, throttle, steer):
    """The page's input with the sticks set to drive at `throttle` and steer at `steer` (-1..1 each,
    forward and right positive), through whichever axes the controls use for them. Sticks count as
    the keyboard's (no stick calibration), so the values go through as given."""
    out = dict(inp, lx=0.0, ly=0.0, rx=0.0, ry=0.0, l2=0.0, r2=0.0, pad=False)
    d = mapping["drive"]
    for axis, v in ((d["throttle"], throttle), (d["steer"], steer)):
        if axis in ("LX", "RX"):
            out[axis.lower()] = v
        elif axis in ("LY", "RY"):
            out[axis.lower()] = -v  # up is negative
        elif axis == "R2-L2":
            out["r2"], out["l2"] = max(0.0, v), max(0.0, -v)
        elif axis in ("R2", "L2"):
            out[axis.lower()] = max(0.0, v)
    return out


def ready(mapping, lay, eye_kind, facing):
    """Why the autopilot can't drive with these controls and sensors, or None when it can."""
    if not lay:
        return "No motor drives the robot: set the drive ports on the Driving page."
    if mapping["drive"]["throttle"] in ("R2", "L2"):
        return "The throttle is a trigger, which can't reverse: give the drive a stick on the Driving page."
    if eye_kind is None:
        return "Self-driving needs an infrared or ultrasonic sensor, facing ahead."
    if facing != 1:
        return "The range sensor doesn't face ahead: check Sensor angle in the robot's sizes."
    return None


CHECK_CM = 10.0      # the drive check: forward this far, then back as far
CHECK_S = 2.5        # ... each way for this long at most (the brake may slow it)
CHECK_THROTTLE = 0.3  # ... at this much stick
CHECK_STEER = 0.5    # ... with the wheels turned right this much when a gyro can see the car turn
CHECK_SETTLE_S = 0.5  # stopped this long before reading the distance, so the reading is from where it stopped
CHECK_SAMPLES = 3     # ... and from this many readings (the brick sends 4 a second)
CHECK_MIN_CM = 3.0   # the wheels must turn at least this far each way
CHECK_SEEN_CM = 4.0  # the distance ahead must change at least this much to count
CHECK_CLOSE_CM = 45.0  # something nearer than this ahead at the start: back first, then forward
CHECK_TURN_DEG = 3.0  # the gyro must see it turn at least this much each way to count
FLIP = "Turn Reverse on (or off) for the {} on the Driving page."


class DriveCheck:
    """Before driving itself, the robot drives forward a little and back again, and checks with its
    sensors that the controls do what they say: the wheel angles can't tell, since they follow the
    controls' Reverse settings too. It works from wherever the car stands:
      - the range sensor, when something is in reach ahead: forward must bring it closer;
      - the gyro, from anywhere, on a car: with the wheels turned right, forward must turn the car
        clockwise and back must turn it anticlockwise. That can't tell a reversed drive from reversed steering
        (either flips the turn), but it does show that something is the wrong way round.
    With neither, it says it couldn't confirm, and the car drives on."""

    def __init__(self):
        self.phase, self.since, self.travel0, self.heading0 = "start", None, 0.0, None
        self.dist, self.moved, self.turned, self.samples = [], [], [], {}
        self.leg0 = 0.0     # travel when the leg began, to count the roll-on after it stopped too
        self.target = CHECK_CM  # how far this leg drives: back as far as forward went, to end where it began
        self.coast = 0.0    # cm it rolled on after the forward leg stopped
        self.gyro = False
        self.first = 1      # forward first; -1: back first, when something is close ahead
        self.note = "Checking which way is forward: a little forward, then back."

    def _go(self, phase, now, see):
        self.phase, self.since, self.travel0 = phase, now, see.get("travel", 0.0)
        if phase in ("forward", "back"):
            self.heading0 = see.get("heading")
        self.samples = {}  # readings taken standing still: {when it arrived: cm, or None for nothing seen}

    def _standing(self, now, see):
        """While standing still: gathers readings that arrived after it stopped. Returns the distance
        (the middle of a few readings, since one can drop out or jump) or None for nothing seen, once
        there are enough; or False while it's still waiting."""
        t = now - self.since
        if see["fresh"] and see.get("at", now) > self.since + 0.1:
            self.samples[see.get("at", now)] = see["dist"] if see["hit"] and see["dist"] is not None else None
        if (t < CHECK_SETTLE_S or len(self.samples) < CHECK_SAMPLES) and t < CHECK_SETTLE_S + 3:
            return False
        if self.phase == "start" and not self.samples:
            return False  # no reading at all yet: don't set off blind
        hits = sorted(d for d in self.samples.values() if d is not None)
        if not hits or len(hits) * 2 < len(self.samples):
            return None  # mostly nothing in reach
        return hits[len(hits) // 2]

    def step(self, now, see):
        """Returns (throttle, steer, result): result is None while it runs, then
        {"ok", "confirmed", "note", "wheels", "seen"}."""
        if self.since is None:
            self._go("start", now, see)
            # a car's turn flips when it backs up; a tank's doesn't (each side just runs the other way
            # round), so on a tank the gyro can't tell forward from back, and it drives straight
            self.gyro = bool(see.get("gyro")) and see.get("heading") is not None and not see.get("tank")
        steer = CHECK_STEER if self.gyro else 0.0
        t = now - self.since
        moved = abs(see.get("travel", 0.0) - self.travel0)
        if self.phase in ("forward", "back"):
            if moved < self.target and t < CHECK_S:
                return (CHECK_THROTTLE if self.phase == "forward" else -CHECK_THROTTLE), steer, None
            self.driven = moved
            leg0 = self.heading0
            self._go("settle-" + self.phase, now, see)
            self.heading0 = leg0
            return 0.0, steer, None
        # standing still (before, or after a move): a few readings from here
        d = self._standing(now, see)
        if d is False:
            return 0.0, steer, None
        self.dist.append(d)
        if self.phase != "start":
            total = abs(see.get("travel", 0.0) - self.leg0)  # with the roll-on after it stopped
            self.moved.append(total)
            if len(self.moved) == 1:
                self.coast = max(0.0, total - self.driven)
                self.target = max(1.0, total - self.coast)  # stop early by as much as it rolls on
        if self.phase != "start" and self.gyro and see.get("heading") is not None and self.heading0 is not None:
            self.turned.append(math.degrees(see["heading"] - self.heading0))  # anticlockwise positive
        if self.phase == "start":
            # nose up to something, forward would only meet the brake: back first, then forward
            self.first = -1 if d is not None and d < CHECK_CLOSE_CM else 1
            if self.first < 0:
                self.note = "Checking which way is forward: a little back, then forward."
            self._go("forward" if self.first > 0 else "back", now, see)
            self.leg0 = self.travel0
            return CHECK_THROTTLE * self.first, steer, None
        if len(self.moved) == 1:
            self._go("back" if self.first > 0 else "forward", now, see)
            self.leg0 = self.travel0
            return -CHECK_THROTTLE * self.first, steer, None
        self._forward_first()
        return 0.0, 0.0, self._verdict()

    def _forward_first(self):
        """Puts a back-first check's readings in forward-first order, so one verdict serves both:
        dist as (before going forward, after it, after then going back as far), and moved and turned
        as (forward leg, back leg)."""
        if self.first > 0:
            return
        d0, d1, d2 = self.dist  # start, after backing up, after coming forward again
        self.dist = [d1, d2, None if None in (d0, d1, d2) else d2 + (d1 - d0)]
        self.moved = self.moved[::-1]
        self.turned = self.turned[::-1]

    def _range(self):
        """What the range sensor says: (True, False or None for can't tell, how it saw it, cm it saw it move)."""
        d0, d1, d2 = self.dist
        if self.gyro and None in (d0, d1, d2):
            # driving an arc, the sensor's line swings sideways: losing something or finding it
            # says nothing about which way it went, so the gyro decides
            return None, "the range sensor lost sight of what was ahead while it turned", None
        if d0 is not None and d1 is None and d2 is not None:
            return False, "what's ahead went out of reach driving forward, and came back driving back", None
        if d0 is None and d1 is not None and d2 is None:
            return True, "something came into reach driving forward, and went again driving back", None
        if None in (d0, d1, d2):
            return None, "nothing was within the range sensor's reach", None
        df, db = d1 - d0, d2 - d1
        seen = (abs(df) + abs(db)) / 2
        if df <= -CHECK_SEEN_CM and db >= CHECK_SEEN_CM:
            return True, f"what's ahead came {-df:.0f} cm closer driving forward, and went {db:.0f} cm back", seen
        if df >= CHECK_SEEN_CM and db <= -CHECK_SEEN_CM:
            return False, f"what's ahead got {df:.0f} cm further away driving forward", seen
        return None, f"the distance ahead hardly changed ({df:+.0f} cm, then {db:+.0f} cm)", seen

    def _turn(self):
        """What the gyro says: True, False, or None for can't tell."""
        if not self.gyro or len(self.turned) < 2:
            return None
        fwd, back = self.turned
        if fwd <= -CHECK_TURN_DEG and back >= CHECK_TURN_DEG:
            return True
        if fwd >= CHECK_TURN_DEG and back <= -CHECK_TURN_DEG:
            return False
        return None

    def _verdict(self):
        fwd, back = self.moved
        wheels = (fwd + back) / 2
        out = {"wheels": round(wheels, 1), "seen": None}
        if fwd < CHECK_MIN_CM or back < CHECK_MIN_CM:
            way = "forward" if fwd < CHECK_MIN_CM else "back"
            return dict(out, ok=False, confirmed=False,
                        note=f"The drive check failed: the wheels hardly turned going {way} "
                             f"({min(fwd, back):.0f} cm). Is the car free to move, with something not too close ahead?")
        ahead, how, seen = self._range()
        out["seen"] = None if seen is None else round(seen, 1)
        turn = self._turn()
        if ahead is False:
            return dict(out, ok=False, confirmed=False,
                        note=f"Forward drives the car backwards: {how}. " + FLIP.format("drive motor"))
        if turn is False:
            if ahead:
                return dict(out, ok=False, confirmed=False,
                            note="The steering is the wrong way round: steering right turned the car left. "
                                 + FLIP.format("steering motor") + " (If the map turns the wrong way too, "
                                 "it's the gyro: set its direction in the robot's sizes.)")
            return dict(out, ok=False, confirmed=False,
                        note="Forward and the steering disagree with the gyro: steering right while driving forward "
                             "turned the car left. Either forward drives backwards or the steering is reversed: watch "
                             "it drive, then turn Reverse on (or off) for that motor on the Driving page.")
        if ahead or turn:
            said = [x for x in (how if ahead else None, "the gyro saw it turn the right way" if turn else None) if x]
            return dict(out, ok=True, confirmed=True, note="Forward is forward: " + " and ".join(said) + ".")
        why = how + ", and the gyro saw too little turning" if self.gyro else how
        return dict(out, ok=True, confirmed=False,
                    note=f"Forward wasn't confirmed: {why}, while the wheels counted {wheels:.0f} cm each way. "
                         "It drives on: watch that it goes the right way.")


MOVE_THROTTLE = 0.3   # the manoeuvres drive at this much stick
STUCK_S = 1.5         # a leg whose wheels haven't moved for this long is stuck
STUCK_CM = 1.0        # ... moving less than this
SLIP_CM = 8.0         # at full lock, this far by the wheels ...
SLIP_DEG = 1.5        # ... with less turning than this by the gyro: the wheels spin but the car doesn't move
SPINNING = ("the wheels turn but the car doesn't: the gyro sees no turning. They're spinning on the floor, "
            "or the car is stuck against something.")
ARC_MIN_DEG = 45.0    # Test 3: a part of a circle this big still measures the turning circle
LEG_CM = 25.0         # Test 4: each leg forward or back drives at most this far
UTURN_DEG = 175.0     # ... and it's turned round once the gyro has seen this much
UTURN_LEGS = 16       # ... giving up after this many legs


def _unwrap(prev, now):
    """The change in heading from prev to now (radians), the short way round."""
    d = now - prev
    return math.atan2(math.sin(d), math.cos(d))


class Circle:
    """Test 3: a full circle to the right at full lock, then one to the left, counted by the gyro.
    The distance the wheels covered on each is the turning circle's circumference, which with the
    wheelbase tells how far the front wheels really turn (calibrate.turn_result). A tank spins on
    the spot instead, and there's nothing to measure."""

    def __init__(self):
        self.side, self.since, self.heading, self.turned = 1, None, None, 0.0
        self.travel0, self.moving_at, self.last_travel = 0.0, None, 0.0
        self.done = {}  # side ("right"/"left") -> cm the wheels covered
        self.ending = None  # stopped early: (result, travel when it turned back, cm to go back)
        self.slip_at = None  # (travel, turned) a little way back, to tell spinning wheels
        self.note = "Driving a full circle to the right."
        self.state = "circling"

    def _early(self, now, name, see, why):
        """Stopped before the circle was whole: a part of one still gives the turning circle, if it
        turned far enough to measure (ARC_MIN_DEG); the distance is scaled up to a whole circle.
        Then it drives back along the same arc to where this circle began (a whole circle before it
        already ended there), and the test ends once it's back."""
        deg = abs(math.degrees(self.turned))
        out = {"ok": False, "circles": dict(self.done), "note": why}
        if deg >= ARC_MIN_DEG and not self.done.get(name):
            out["circles"][name] = (see["travel"] - self.travel0) * 360 / deg
            out["note"] += _arc_note(deg)
        self.ending = (out, see["travel"], see["travel"] - self.travel0)
        self.moving_at, self.last_travel = now, see["travel"]
        self.state, self.note = "circling", "Going back to where the circle began."
        return self._back(now, see)

    def _back(self, now, see):
        """Reversing along the arc it came: same lock, the other way. Returns what step() returns."""
        out, at, cm = self.ending
        moved = abs(see["travel"] - at)
        if abs(see["travel"] - self.last_travel) >= STUCK_CM:
            self.moving_at, self.last_travel = now, see["travel"]
        behind = see.get("behind")
        blocked = behind is not None and behind - BACK_SPARE <= 0
        if moved >= cm - 1 or blocked or now - self.moving_at > STUCK_S * 2:
            short = max(0.0, cm - moved)
            out["note"] += (" It drove back to where it began." if short < 3 else
                            f" It drove back, but stopped {short:.0f} cm short of where it began"
                            + (" (the map shows something behind)." if blocked else " (the wheels stopped)."))
            return 0.0, 0.0, out
        self.note = f"Going back to where the circle began: {cm - moved:.0f} cm to go."
        return -MOVE_THROTTLE, float(self.side), None

    def step(self, now, see, brake_conf):
        """Returns (throttle, steer, result): result is None while it runs, then {"ok", "note", "circles"}."""
        if self.since is None:
            self.since, self.heading, self.travel0 = now, see["heading"], see["travel"]
            self.moving_at, self.last_travel = now, see["travel"]
        if self.ending:
            return self._back(now, see)
        if see["heading"] is None:
            return 0.0, 0.0, {"ok": False, "note": "Test 3 lost the gyro's heading, so it stopped.", "circles": self.done}
        self.turned += _unwrap(self.heading, see["heading"])
        self.heading = see["heading"]
        tank = see.get("tank")
        near = see["hit"] and see["dist"] is not None and see["dist"] <= brake_conf["stop"] + 5
        name = "right" if self.side > 0 else "left"
        if near and not tank:
            return self._early(now, name, see, f"Test 3 stopped: something {see['dist']:.0f} cm ahead is in the way "
                                                    "of the circle. A whole one needs about a metre and a half of clear floor.")
        if abs(see["travel"] - self.last_travel) >= STUCK_CM or tank:
            self.moving_at, self.last_travel = now, see["travel"]
        elif now - self.moving_at > STUCK_S * 2:
            return self._early(now, name, see, "Test 3 stopped: the wheels stopped turning.")
        if not tank:
            if self.slip_at is None or see["travel"] - self.slip_at[0] < 0:
                self.slip_at = (see["travel"], self.turned)
            elif see["travel"] - self.slip_at[0] >= SLIP_CM:
                if abs(math.degrees(self.turned - self.slip_at[1])) < SLIP_DEG:
                    return 0.0, 0.0, {"ok": False, "circles": dict(self.done), "note": "Test 3 stopped: " + SPINNING}
                self.slip_at = (see["travel"], self.turned)
        if abs(math.degrees(self.turned)) >= 360:
            self.done[name] = see["travel"] - self.travel0
            if self.side < 0:
                return 0.0, 0.0, {"ok": True, "circles": self.done, "note": "Test 3 finished: a full circle each way."}
            self.side, self.turned, self.travel0 = -1, 0.0, see["travel"]
            self.moving_at = now
            name = "left"
        self.note = f"Driving a full circle to the {name}: {abs(math.degrees(self.turned)):.0f}° so far."
        if tank:
            return 0.0, self.side * MOVE_THROTTLE, None
        return MOVE_THROTTLE, float(self.side), None


def _arc_note(deg):
    return f" Measured from part of the circle ({deg:.0f}°)."


class Retrace:
    """Undoes a manoeuvre that couldn't be finished: the segments it drove, (direction, steering, cm)
    in the order driven, are driven again last first, each the other way at the same steering, which
    takes the car back along the same arcs to where it began. A segment stops early for something
    near ahead (going forward), something on the map behind (going back), or stalled wheels."""

    def __init__(self, segments, now, see):
        self.todo = [list(x) for x in segments if x[2] >= 1][::-1]
        self._begin(now, see)

    def _begin(self, now, see):
        self.at, self.moving_at, self.last = see["travel"], now, see["travel"]

    def step(self, now, see, brake_conf):
        """Returns (throttle, steer, done, cm it fell short)."""
        while self.todo:
            sign, steer, cm = self.todo[0]
            moved = abs(see["travel"] - self.at)
            if moved < cm - 1:
                break
            self.todo.pop(0)
            self._begin(now, see)
        if not self.todo:
            return 0.0, 0.0, True, 0.0
        sign, steer, cm = self.todo[0]
        way = -sign
        moved = abs(see["travel"] - self.at)
        if abs(see["travel"] - self.last) >= STUCK_CM:
            self.moving_at, self.last = now, see["travel"]
        behind = see.get("behind")
        if way > 0:
            blocked = see["hit"] and see["dist"] is not None and see["dist"] <= brake_conf["stop"] + 5
        else:
            blocked = behind is not None and behind - BACK_SPARE <= 0
        if blocked or now - self.moving_at > STUCK_S * 2:
            return 0.0, 0.0, True, (cm - moved) + sum(x[2] for x in self.todo[1:])
        return way * MOVE_THROTTLE, steer, False, 0.0


class UTurn:
    """Test 4: turns the car round (180 degrees by the gyro) as near the same spot as it can: short
    legs at full lock, forward one way and back the other, as a driver turns in a narrow street.
    Each leg ends early when something is near ahead (going forward), when the map shows something
    behind (going back), or when the wheels stop. A tank simply turns on the spot."""

    def __init__(self, side=1):
        self.side, self.leg, self.legs, self.since = side, 1, 1, None
        self.heading, self.turned, self.travel0 = None, 0.0, 0.0
        self.start, self.moving_at, self.last_travel, self.stuck = None, None, 0.0, 0
        self.segments = []  # the legs driven: (direction, steering, cm), to undo them if it can't finish
        self.leg_turned = 0.0  # turned when this leg began
        self.slips = 0         # legs in a row whose wheels turned but the car didn't
        self.ending = None  # (result, Retrace) while it goes back over its legs
        self.note, self.state = "Turning round.", "uturn"

    def _record(self, see):
        self.segments.append((self.leg, float(self.side if self.leg > 0 else -self.side), abs(see["travel"] - self.travel0)))

    def _give_up(self, now, see, out):
        """It can't finish: go back over its legs to where it began, then end."""
        self._record(see)
        self.ending = (out, Retrace(self.segments, now, see))
        self.note = "Going back over its legs to where it began."
        return self._undo(now, see, None)

    def _undo(self, now, see, brake_conf):
        out, back = self.ending
        thr, steer, done, short = back.step(now, see, brake_conf or {"stop": 15.0})
        if not done:
            return thr, steer, None
        out["note"] += (" It went back over its legs to where it began." if short < 3 else
                        f" It went back over its legs, but stopped {short:.0f} cm short of where it began.")
        return 0.0, 0.0, out

    def _next(self, now, see):
        self._record(see)
        cm, deg = self.segments[-1][2], abs(math.degrees(self.turned - self.leg_turned))
        self.slips = self.slips + 1 if cm >= SLIP_CM and deg < SLIP_DEG else 0
        self.leg_turned = self.turned
        self.leg, self.legs = -self.leg, self.legs + 1
        self.since, self.travel0, self.moving_at, self.last_travel = now, see["travel"], now, see["travel"]

    def step(self, now, see, brake_conf):
        """Returns (throttle, steer, result): result is None while it runs, then {"ok", "note", "legs", "turned"}."""
        if self.since is None:
            self.since, self.heading, self.travel0 = now, see["heading"], see["travel"]
            self.moving_at, self.last_travel, self.start = now, see["travel"], (see.get("x", 0.0), see.get("y", 0.0))
        if self.ending:
            return self._undo(now, see, brake_conf)
        if see["heading"] is None:
            return 0.0, 0.0, {"ok": False, "legs": self.legs, "turned": 0, "note": "Test 4 lost the gyro's heading, so it stopped."}
        self.turned += _unwrap(self.heading, see["heading"])
        self.heading = see["heading"]
        deg = abs(math.degrees(self.turned))
        drift = math.hypot(see.get("x", 0.0) - self.start[0], see.get("y", 0.0) - self.start[1])
        if deg >= UTURN_DEG:
            return 0.0, 0.0, {"ok": True, "legs": self.legs, "turned": round(deg), "drift": round(drift),
                              "note": f"Test 4 finished: it turned round ({deg:.0f}°) in {self.legs} "
                                      f"leg{'s' if self.legs != 1 else ''}, ending {drift:.0f} cm from where it began, by the map."}
        if self.legs > UTURN_LEGS:
            return self._give_up(now, see, {"ok": False, "legs": self.legs, "turned": round(deg), "drift": round(drift),
                                            "note": f"Test 4 gave up after {UTURN_LEGS} legs, {deg:.0f}° round: "
                                                    "there isn't room to turn here."})
        self.note = f"Turning round: {deg:.0f}° so far, leg {self.legs}."
        if see.get("tank"):
            return 0.0, self.side * MOVE_THROTTLE, None
        moved = abs(see["travel"] - self.travel0)
        if abs(see["travel"] - self.last_travel) >= STUCK_CM:
            self.moving_at, self.last_travel = now, see["travel"]
        stuck = now - self.moving_at > STUCK_S
        if self.leg > 0:
            near = see["hit"] and see["dist"] is not None and see["dist"] <= brake_conf["stop"] + 5
            end = moved >= LEG_CM or near or stuck
        else:
            behind = see.get("behind")
            end = moved >= LEG_CM or (behind is not None and behind - BACK_SPARE <= 0) or stuck
        if end and (now - self.since) > 0.3:
            self.stuck = self.stuck + 1 if moved < STUCK_CM * 2 else 0
            if self.stuck >= 4:
                return self._give_up(now, see, {"ok": False, "legs": self.legs, "turned": round(deg), "drift": round(drift),
                                                "note": f"Test 4 stopped, {deg:.0f}° round: boxed in, it can't move either way."})
            self._next(now, see)
            if self.slips >= 2:  # it hasn't really moved: nothing to go back over
                return 0.0, 0.0, {"ok": False, "legs": self.legs, "turned": round(deg), "drift": round(drift),
                                  "note": f"Test 4 stopped, {deg:.0f}° round: " + SPINNING}
        if self.leg > 0:
            return MOVE_THROTTLE, float(self.side), None
        return -MOVE_THROTTLE, float(-self.side), None  # back with the wheels the other way: the turn goes on


class Autopilot:
    def __init__(self):
        self.reset()

    def reset(self):
        self.state, self.since, self.side = "cruise", None, 1
        self.turned_at = None   # when the last turn ended
        self.heading0 = None    # heading when the turn or back-up began
        self.travel0 = 0.0      # cm driven when backing up began
        self.moving_at = None   # when the wheels last moved while it asked them to
        self.bumped = False     # backing up stalled: something unseen is behind, until it drives off again
        self.unstuck_tried = False  # tried the same way with the wheels straight since it last cruised
        self.unstick_dir = 1
        self.note = ""

    def _go(self, state, now, see):
        self.state, self.since = state, now
        self.heading0, self.travel0 = see.get("heading"), see.get("travel", 0.0)

    def _room(self, see):
        """cm it may back up, going by the map (inf when the map shows nothing behind)."""
        if self.bumped:
            return 0.0
        behind = see.get("behind")
        return float("inf") if behind is None else behind - BACK_SPARE

    def _back(self, now, see):
        """Back up to make room, if there is room behind: else a tank turns on the spot, and a car waits."""
        if self._room(see) >= BACK_MIN:
            self._go("back", now, see)
        elif see.get("tank"):
            self._go("turn", now, see)
            self.side = -self.side
        else:
            self._go("boxed", now, see)

    def _pick_side(self, now, see):
        if self.turned_at is not None and now - self.turned_at < AGAIN_S:
            return self.side  # it just turned this way and met something again: keep going round
        left, right = see.get("clear_left"), see.get("clear_right")
        if left is not None and right is not None and abs(left - right) >= 1:
            return -1 if left > right else 1
        return -self.side  # nothing to go by: the other way from last time

    def _towards(self, goal, cruise, slow, see):
        """Cruising towards a point: goal is (how far it's off to the left, in radians, and cm away)."""
        err, d = goal
        self.note = f"Heading back to the start: {d / 100:.1f} m to go."
        steer = max(-1.0, min(1.0, -err * GOAL_GAIN))  # off to the left: steer left
        if see.get("tank") and abs(err) > math.radians(60):
            return 0.0, math.copysign(cruise, steer)  # a tank turns on the spot to face it first
        return (cruise if d > GOAL_SLOW_CM else slow), steer

    def step(self, now, see, conf, brake_conf):
        """One tick. see: {"dist" (cm) or None, "hit", "fresh", "heading" (radians) or None,
        "travel" (cm), "speed" (cm/s), "tank", "clear_left", "clear_right", "behind" (cm) or None,
        "goal": (radians off to the left, cm) or None}. conf: settings();
        brake_conf: the obstacle brake's settings. Returns (throttle, steer), each -1..1."""
        if self.since is None:
            self._go("cruise", now, see)
        cruise = conf["speed"] / 100
        slow = cruise * TURN_SHARE
        turn_at = brake_conf["slow"] + TURN_EXTRA
        clear_at = turn_at + CLEAR_EXTRA
        near = see["hit"] and see["dist"] is not None
        dist = see["dist"] if near else float("inf")
        felt = see.get("felt")
        if felt is not None and felt < dist:  # it pushed against something here before that the sensors can't see
            near, dist = True, felt
        t = now - self.since

        if not see["fresh"]:
            if self.state != "blind":
                self._go("blind", now, see)
            self.note = "No fresh reading from the range sensor: waiting."
            return 0.0, 0.0
        if self.state == "blind":
            self._go("cruise", now, see)

        # wheels asked to move but standing still (against a wall the sensor missed, or caught on something)
        goal = see.get("goal")
        facing_goal = self.state == "cruise" and goal and abs(goal[0]) > math.radians(60)
        on_the_spot = see.get("tank") and (self.state == "turn" or facing_goal)  # no forward speed, by design
        spinning = see.get("slipping") and self.state in ("cruise", "turn", "back") and t >= STALL_S
        if spinning or (self.state in ("cruise", "turn", "back") and not on_the_spot
                        and abs(see.get("speed", 0.0)) < STALL_CMS):
            if self.moving_at is None and not spinning:
                self.moving_at = now
            elif spinning or (now - self.moving_at >= STALL_S and t >= STALL_S):
                self.moving_at = None
                if (spinning and self.state in ("back", "turn") and not self.unstuck_tried
                        and not see.get("tank")):
                    # stuck with the wheels turned: on thick carpet that can be grip, not an obstacle
                    # (front wheels at full lock plough the pile). The same way with them straight tells.
                    self.unstuck_tried, self.unstick_dir = True, -1 if self.state == "back" else 1
                    self._go("unstick", now, see)
                elif self.state == "back":
                    self.bumped = True  # the sensors can't see it, but it's there: no more backing up here
                    self._go("turn", now, see)
                else:
                    self._back(now, see)
                t = 0.0
        else:
            self.moving_at = None

        if self.state == "unstick":
            moved = abs(see.get("travel", 0.0) - self.travel0)
            if moved >= UNSTICK_CM:
                self._go("turn", now, see)  # it moves with the wheels straight: it was grip; go on turning
                t = 0.0
            elif t >= UNSTICK_S:
                if self.unstick_dir < 0:
                    self.bumped = True  # it can't back even with the wheels straight: something is there
                    self._go("turn", now, see)
                else:
                    self._back(now, see)
                t = 0.0
            else:
                self.note = "Stuck with the wheels turned: trying with them straight."
                return self.unstick_dir * slow, 0.0

        if self.state == "boxed":
            if dist >= clear_at:
                self._go("cruise", now, see)
            elif t >= BOXED_RETRY_S and not see.get("tank"):
                # what boxed it in may have been grip, or a mark that has faded: try backing out straight
                self.bumped, self.unstuck_tried, self.unstick_dir = False, True, -1
                self._go("unstick", now, see)
                self.note = "Boxed in: trying to back out with the wheels straight."
                return -slow, 0.0
            else:
                self.note = BOXED
                return 0.0, 0.0

        if self.state == "cruise":
            if dist < turn_at:
                self.side = self._pick_side(now, see)
                self._go("turn", now, see)
                t = 0.0
            else:
                self.bumped = False  # driving off forwards: whatever it bumped is behind it now
                self.unstuck_tried = False
                goal = see.get("goal")
                if goal:
                    return self._towards(goal, cruise, slow, see)
                self.note = "Cruising." if not near else f"Cruising: something {dist:.0f} cm ahead."
                return cruise, 0.0

        if self.state == "turn":
            turned = None
            if see.get("heading") is not None and self.heading0 is not None:
                turned = abs(math.degrees(see["heading"] - self.heading0))
            enough = (turned is not None and turned >= TURN_MIN_DEG) or t >= TURN_MIN_S
            if enough and dist >= clear_at:
                self.turned_at = now
                self._go("cruise", now, see)
                self.note = "Clear ahead again."
                return cruise, 0.0
            if t >= TURN_MAX_S or (not see.get("tank") and dist <= brake_conf["stop"] + 5):
                self._back(now, see)  # a car can't turn on the spot: make room first
                t = 0.0
            if self.state == "boxed":
                self.note = BOXED
                return 0.0, 0.0
            if self.state == "turn":
                way = "right" if self.side > 0 else "left"
                self.note = f"Turning {way}: something {dist:.0f} cm ahead." if near else f"Turning {way}."
                if see.get("tank"):
                    return 0.0, self.side * cruise  # a tank turns on the spot
                return slow, float(self.side)

        if self.state == "back":
            backed = abs(see.get("travel", 0.0) - self.travel0)
            room = self._room(see)
            if backed >= BACK_CM or t >= BACK_MAX_S or room <= 0:
                self._go("turn", now, see)
                self.note = "Turning again." if room > 0 else "Turning again: the map shows something just behind."
                return (0.0, self.side * cruise) if see.get("tank") else (slow, float(self.side))
            self.note = f"Backing up to make room ({backed:.0f} cm)."
            if see.get("tank"):
                return -slow, 0.0
            return -slow, float(-self.side)  # reversing with the wheels the other way swings the nose round
        return 0.0, 0.0
