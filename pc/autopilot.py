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
  - boxed:  a car too close to turn, with no room behind either: wait for the way ahead to clear,
            or for someone to drive it out;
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
BACK_MAX_S = 2.5      # ... or for this long at most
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
}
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
    cm = max(0.0, test.get("travel", test["travel0"]) - test["travel0"])
    after = f" Before it set off: {test['check'][0].lower()}{test['check'][1:]}" if test.get("check") else ""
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
            if self.phase == "settle-forward":
                self.coast = max(0.0, total - self.driven)
                self.target = max(1.0, total - self.coast)  # stop early by as much as it rolls on
        if self.phase != "start" and self.gyro and see.get("heading") is not None and self.heading0 is not None:
            self.turned.append(math.degrees(see["heading"] - self.heading0))  # anticlockwise positive
        if self.phase == "start":
            self._go("forward", now, see)
            self.leg0 = self.travel0
            return CHECK_THROTTLE, steer, None
        if self.phase == "settle-forward":
            self._go("back", now, see)
            self.leg0 = self.travel0
            return -CHECK_THROTTLE, steer, None
        return 0.0, 0.0, self._verdict()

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
        if self.state in ("cruise", "turn", "back") and not on_the_spot and abs(see.get("speed", 0.0)) < STALL_CMS:
            if self.moving_at is None:
                self.moving_at = now
            elif now - self.moving_at >= STALL_S and t >= STALL_S:
                self.moving_at = None
                if self.state == "back":
                    self.bumped = True  # the sensors can't see it, but it's there: no more backing up here
                    self._go("turn", now, see)
                else:
                    self._back(now, see)
                t = 0.0
        else:
            self.moving_at = None

        if self.state == "boxed":
            if dist >= clear_at:
                self._go("cruise", now, see)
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
