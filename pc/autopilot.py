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
TEST_S = 10.0         # the page's Test drive: self-driving for this long, then it stops by itself ...
TEST_SPEED = 30       # ... at no more than this % (or Speed, if that's lower)
MODES = ("off", "sensors")
BOXED = "Boxed in: too close to turn, and something behind. Drive it out with the sticks, then let go."


def settings(d):
    """Checked self-driving settings, kept with the controls."""
    d = d if isinstance(d, dict) else {}
    out = {"mode": d.get("mode") if d.get("mode") in MODES else "off", "speed": CRUISE}
    try:
        out["speed"] = int(max(15, min(80, float(d.get("speed", CRUISE)))))
    except (TypeError, ValueError, OverflowError):
        pass
    return out


def times(n):
    return "once" if n == 1 else "twice" if n == 2 else f"{n} times"


def test_summary(why, test):
    """How a Test drive went, in a sentence for the page."""
    cm = test.get("travel", test["travel0"]) - test["travel0"]
    did = [f"{what} {times(test[k])}" for what, k in (("turned", "turns"), ("backed up", "backs"),
                                                       ("was boxed in", "boxed")) if test[k]]
    if not did:
        return f"{why} It drove {cm:.0f} cm without having to turn."
    return f"{why} It drove {cm:.0f} cm, " + (" and ".join(did) if len(did) < 3 else f"{did[0]}, {did[1]} and {did[2]}") + "."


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

    def step(self, now, see, conf, brake_conf):
        """One tick. see: {"dist" (cm) or None, "hit", "fresh", "heading" (radians) or None,
        "travel" (cm), "speed" (cm/s), "tank", "clear_left", "clear_right"}. conf: settings();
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
        on_the_spot = see.get("tank") and self.state == "turn"  # no forward speed, by design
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
