"""Controls mapping: which controller input drives which EV3 port, and how.

The console runs this 50 times a second. Each motor port gets one of:

  off       - left alone
  drive     - one side of a two-wheel (tank) drive: throttle +/- steer, mixed
  speed     - an axis sets the motor speed (forward/back)
  position  - an axis sets the motor *angle* (steering, arms): -range..+range degrees
  follow    - exactly what another port (its "leader") gets, optionally reversed: two motors
              on one axle, or both sides of a big model, always run together as one

A leader and its followers are a group: they get their commands in the same line, so they
start, stop and change speed together, and the test buttons move the whole group.

Every port has a smoothing time (seconds from 0 to full). That is what makes car-style
control feel gradual: the throttle ramps up and the steering turns smoothly instead of
jumping. Stopping (X, Stop, or losing input) is always immediate.

The handbrake (Circle, or F on the keyboard: inp["hand"]) sends 0 to every motor that drives
while it's held, so they brake, and leaves steering alone. The throttle keeps ramping underneath,
so letting go puts the power straight back: lock the rear wheels in a turn and the car slides.

Free roll ("coast" on a speed or drive port) makes the throttle work like a car's:
  - stick at the centre: the motors go slack and the car rolls on, instead of being slowed down
  - stick the other way while it rolls: it brakes, harder the further the stick goes
  - braked to a stop with the stick still back: it stays stopped; centre the stick, then pull
    back again to reverse, as on a hobby car's speed control
  - throttle again while rolling: the ramp starts from the speed the wheels really turn at
It needs to know how fast each motor really turns (step()'s actual); without that the port
drives as if free roll were off. A slack motor is sent as "s:0:f", which a brick program from
before free roll reads as 0 and brakes: never as "keep going".

Inputs are named: LX, LY, RX, RY (stick axes, Y positive = pushed up), L2, R2 (0..1),
"R2-L2" (gas and brake on the triggers, like driving games), or "none".

Stick feel ("sticks") applies to every stick axis before the ports see it:
  offset    where each axis rests (measured by Calibrate); subtracted so rest reads 0
  span      the furthest each axis reached each way; scaled so full tilt reads exactly 1
  deadzone  percent of travel around the centre that counts as 0 (hides drift)
  curve     0 = linear; up to 100 = gentler near the centre for fine control (expo)
Offset and span are only for a real controller, not the keyboard.
"""

import copy
import json
import os

import autopilot
import brake

AXES = ("LX", "LY", "RX", "RY", "L2", "R2", "R2-L2", "none")
MODES = ("off", "drive", "speed", "position", "follow")
PORTS = ("A", "B", "C", "D")

TANK = {
    "name": "tank",
    "drive": {"throttle": "LY", "steer": "LX", "turn": 100},
    "speed": {"base": 50, "boost": "R2"},
    "ports": {
        "A": {"mode": "speed", "input": "RY", "invert": False, "max": 100, "smooth": 0.0},
        "B": {"mode": "drive", "side": "left", "invert": False, "max": 100, "smooth": 0.0},
        "C": {"mode": "drive", "side": "right", "invert": False, "max": 100, "smooth": 0.0},
        "D": {"mode": "off"},
    },
}

# Car: the left stick steers (a motor turned to an angle), the right stick is the throttle.
CAR = {
    "name": "car",
    "drive": {"throttle": "RY", "steer": "LX", "turn": 100},
    "speed": {"base": 60, "boost": "R2"},
    "ports": {
        "A": {"mode": "off"},
        "B": {"mode": "speed", "input": "RY", "invert": False, "max": 100, "smooth": 0.8},
        "C": {"mode": "speed", "input": "RY", "invert": False, "max": 100, "smooth": 0.8},
        "D": {"mode": "position", "input": "LX", "invert": False, "range": 45, "speed": 60, "smooth": 0.3},
    },
}

PRESETS = {"tank": TANK, "car": CAR}

STICK_AXES = ("lx", "ly", "rx", "ry")
STICKS = {"deadzone": 8, "curve": 0,
          "offset": {a: 0.0 for a in STICK_AXES},
          "span": {a: [-1.0, 1.0] for a in STICK_AXES}}


def default():
    m = copy.deepcopy(TANK)
    m["sticks"] = copy.deepcopy(STICKS)
    m["brake"] = brake.settings({})
    m["auto"] = autopilot.settings({})
    return m


def _sticks(s):
    s = s if isinstance(s, dict) else {}
    off, span = s.get("offset") or {}, s.get("span") or {}
    out = {"deadzone": _num(s.get("deadzone", 8), 0, 40), "curve": _num(s.get("curve", 0), 0, 100), "offset": {}, "span": {}}
    for a in STICK_AXES:
        o = _num(off.get(a, 0.0), -0.3, 0.3)
        lo, hi = (span.get(a) or [-1.0, 1.0])[:2]
        out["offset"][a] = o
        out["span"][a] = [_num(lo, -1.0, o - 0.3), _num(hi, o + 0.3, 1.0)]
    return out


def validate(m):
    """Returns a cleaned copy of a mapping sent by the page, or raises ValueError."""
    if not isinstance(m, dict):
        raise ValueError("mapping must be an object")
    out = {"name": str(m.get("name", "custom"))[:20], "ports": {}, "sticks": _sticks(m.get("sticks")),
           "brake": brake.settings(m.get("brake")), "auto": autopilot.settings(m.get("auto"))}
    d = m.get("drive") or {}
    out["drive"] = {"throttle": _axis(d.get("throttle", "LY")), "steer": _axis(d.get("steer", "LX")),
                    "turn": _num(d.get("turn", 100), 0, 100)}
    sp = m.get("speed") or {}
    out["speed"] = {"base": _num(sp.get("base", 50), 10, 100), "boost": _axis(sp.get("boost", "R2"))}
    ports = m.get("ports") or {}
    for p in PORTS:
        c = ports.get(p) or {}
        mode = c.get("mode", "off")
        if mode not in MODES:
            raise ValueError(f"unknown mode for {p}: {mode}")
        if mode == "follow":
            continue  # once every leader is known
        pc = {"mode": mode}
        if mode != "off":
            pc["invert"] = bool(c.get("invert", False))
            pc["smooth"] = _num(c.get("smooth", 0), 0, 3)
        if mode in ("drive", "speed"):
            pc["coast"] = bool(c.get("coast", False))
        if mode == "drive":
            pc["side"] = "right" if c.get("side") == "right" else "left"
            pc["max"] = _num(c.get("max", 100), 0, 100)
        elif mode == "speed":
            pc["input"] = _axis(c.get("input", "RY"))
            pc["max"] = _num(c.get("max", 100), 0, 100)
        elif mode == "position":
            pc["input"] = _axis(c.get("input", "LX"))
            pc["range"] = _num(c.get("range", 45), 5, 720)
            pc["speed"] = _num(c.get("speed", 60), 5, 100)
        out["ports"][p] = pc
    for p in PORTS:
        c = ports.get(p) or {}
        if c.get("mode") != "follow":
            continue
        lead = c.get("leader")
        # a leader must be a port that does something itself: not off, and not a follower
        ok = lead in PORTS and lead != p and (out["ports"].get(lead) or {}).get("mode") not in (None, "off")
        out["ports"][p] = {"mode": "follow", "leader": lead, "invert": bool(c.get("invert", False))} if ok else {"mode": "off"}
    return {**out, "ports": {p: out["ports"][p] for p in PORTS}}


def effective(ports):
    """The ports with each follower given its leader's settings (and its own direction), as
    the drive layout, the brake and the map see them."""
    out = {}
    for p, c in ports.items():
        if c.get("mode") == "follow" and c.get("leader") in ports:
            lead = ports[c["leader"]]
            out[p] = dict(lead, invert=bool(lead.get("invert")) != bool(c.get("invert")))
        else:
            out[p] = c
    return out


def fit(m, motors, kinds=False):
    """The mapping moved onto the motors that are plugged in, or None to leave it as it is.
    motors: {port: "large" | "medium"} for each motor port with a motor in it.

    A mapping that can't work as it is gets moved (a job on a port with no motor), but only when
    every job finds a motor. With a motor missing it waits instead: moving a mirrored pair's
    leader onto the other motor would turn its direction round. With kinds, a mapping that works
    but has jobs on the wrong kind of motor moves too, when that puts more of them on the right
    kind: the console asks for this once per newly plugged-in set of motors, so a robot that was
    rebuilt (the medium motor steers, the large ones drive) needs no setting up, while a choice
    made by hand afterwards stays. Each job keeps its own settings:
      - steering (a position port) goes to a medium motor if there is one,
      - driving (each leader, then its followers) to the large motors, by port letter,
      - and either takes any motor that's left when its preferred kind runs out."""
    ports = m["ports"]
    jobs = {p: c for p, c in ports.items() if c.get("mode") != "off"}
    if not motors:
        return None
    lead = {p: c.get("leader") if c["mode"] == "follow" else p for p, c in jobs.items()}
    steers = lambda p: jobs.get(lead[p], {}).get("mode") == "position"  # noqa: E731
    want = lambda job: "medium" if steers(job) else "large"  # noqa: E731
    placed = all(p in motors for p in jobs)
    misses = sum(motors[p] != want(p) for p in jobs) if placed else None
    if placed and not (kinds and misses):
        return None
    order = []
    for steering in (True, False):  # steering first, so it gets the medium motor
        for p in PORTS:
            if p in jobs and jobs[p]["mode"] != "follow" and steers(p) == steering:
                order += [p] + [q for q in PORTS if q in jobs and jobs[q]["mode"] == "follow" and lead[q] == p]
    if len(order) != len(jobs) or len(order) > len(motors):
        return None
    free, place = sorted(motors), {}
    for any_kind in (False, True):
        for job in order:
            if job in place:
                continue
            to = next((p for p in free if any_kind or motors[p] == want(job)), None)
            if to:
                place[job] = to
                free.remove(to)
    if placed and sum(motors[to] != want(job) for job, to in place.items()) >= misses:
        return None  # no better than it is: leave it
    new = {p: {"mode": "off"} for p in PORTS}
    for job, to in place.items():
        c = dict(jobs[job])
        if c["mode"] == "follow":
            c["leader"] = place[c["leader"]]
        new[to] = c
    if new == ports:
        return None
    return validate(dict(m, ports=new, name="custom"))


def describe(m):
    """A short account of which motor does what, for telling the user what changed."""
    ports = m["ports"]
    parts = []
    for p in PORTS:
        c = ports[p]
        if c["mode"] == "position":
            parts.append(f"{p} steers")
        elif c["mode"] in ("speed", "drive"):
            mates = [q + (" reversed" if ports[q].get("invert") else "") for q in PORTS
                     if ports[q]["mode"] == "follow" and ports[q].get("leader") == p]
            side = f" ({c['side']})" if c["mode"] == "drive" else ""
            parts.append(f"{p}{side} drives" + (f", with {' and '.join(mates)}" if mates else ""))
    return "; ".join(parts) or "nothing"


def group(m, port):
    """The ports that move with this one, each with its direction relative to it: [(port, 1 or -1)].
    A port in no group is a group of one."""
    ports = (m or {}).get("ports") or {}
    c = ports.get(port) or {}
    lead = c["leader"] if c.get("mode") == "follow" and c.get("leader") in ports else port
    own = lambda q: -1 if q != lead and ports[q].get("invert") else 1  # noqa: E731
    members = [lead] + [q for q in PORTS if q != lead and (ports.get(q) or {}).get("mode") == "follow"
                        and ports[q].get("leader") == lead]
    me = own(port) if port in members else 1
    return [(q, own(q) * me) for q in members]


def test_lines(m, port, action, value, speed):
    """The motor test lines ("M <port> <action> <value> <speed>") for a port and its group."""
    out = []
    for q, sign in group(m, port):
        v = value * sign if action in ("run", "rotate") else value
        out.append(f"M {q} {action} {v} {speed}")
    return out


def _axis(a):
    if a not in AXES:
        raise ValueError(f"unknown input: {a}")
    return a


def _num(v, lo, hi):
    v = float(v)
    return max(lo, min(hi, v))


def stick(axis, raw, sticks=None, pad=True):
    """One stick axis, raw -1..1 -> calibrated, dead-zoned and shaped -1..1."""
    s = sticks or STICKS
    v = max(-1.0, min(1.0, float(raw)))
    if pad:
        o = s["offset"].get(axis, 0.0)
        lo, hi = s["span"].get(axis, [-1.0, 1.0])
        v -= o
        v = v / (hi - o) if v > 0 else v / (o - lo) if v < 0 else 0.0
        v = max(-1.0, min(1.0, v))
    dz = s["deadzone"] / 100.0
    a = abs(v)
    if a <= dz:
        return 0.0
    t = (a - dz) / (1.0 - dz)
    k = s["curve"] / 100.0
    t = (1 - k) * t + k * t * t * t
    return t if v > 0 else -t


def read_axis(name, inp, sticks=None):
    """inp: raw page input {lx, ly, rx, ry, l2, r2, pad}; sticks -1..1 with up negative."""
    pad = inp.get("pad", True)
    if name in ("LX", "LY", "RX", "RY"):
        v = stick(name.lower(), inp.get(name.lower(), 0.0), sticks, pad)
        return -v if name[1] == "Y" else v
    if name == "L2":
        return max(0.0, min(1.0, inp.get("l2", 0.0)))
    if name == "R2":
        return max(0.0, min(1.0, inp.get("r2", 0.0)))
    if name == "R2-L2":
        return max(-1.0, min(1.0, inp.get("r2", 0.0) - inp.get("l2", 0.0)))
    return 0.0


ROLL_STILL = 3.0  # % of top speed: a motor turning slower than this counts as standing still
BRAKE_S = 0.4     # s from full speed to a stop with the stick fully back, under free roll

TRIGGERS = ("L2", "R2", "R2-L2")
TRIGGER_REST = 0.05  # a trigger pressed less than this is let go


def trigger_throttle(m, inp):
    """R2 on a controller is a throttle too, added to the drive stick, as in driving games: 0..1 forward.
    Not on the keyboard, where Shift stands in for R2 only to boost the speed, and not when the
    controls give the triggers jobs of their own (the speed boost on R2 is fine: pressing R2 fully
    then drives at full speed)."""
    d = m["drive"]
    if not inp.get("pad", True) or d["throttle"] in TRIGGERS + ("none",):
        return 0.0
    if d["steer"] in TRIGGERS or any(c.get("input") in TRIGGERS for c in m["ports"].values()):
        return 0.0
    return read_axis("R2", inp)


class Mapper:
    """Keeps the smoothed value per port between ticks."""

    def __init__(self, mapping=None):
        self.mapping = mapping or default()
        self.value = {p: 0.0 for p in PORTS}  # speed %, or angle in degrees for position ports
        # R2 drives only once it has been let go since the motors went on or anything stopped them:
        # a trigger still held from before mustn't move the robot the moment the motors switch on
        self.trigger_ready = False
        self.stick = {}  # how far each speed port's stick is pushed, 0..1, from the last targets()
        # free roll, per port: None (driven), "coast" (slack), "brake", or "held" (braked to a stop,
        # stick still back), with the direction it was rolling in while braking or held
        self.roll = {p: None for p in PORTS}
        self.roll_dir = {p: 0 for p in PORTS}

    def set_mapping(self, mapping):
        """Ports keep their smoothed value unless their mode changed, so moving a slider
        while driving doesn't snap the steering back to centre."""
        old = self.mapping["ports"]
        self.mapping = mapping
        for p in PORTS:
            if (old.get(p) or {}).get("mode") != mapping["ports"][p]["mode"]:
                self.value[p] = 0.0

    def targets(self, inp):
        """What each port should do right now, before smoothing."""
        m = self.mapping
        sp = m["speed"]
        st = m.get("sticks")
        boost = read_axis(sp["boost"], inp, st) if sp["boost"] != "none" else 0.0
        scale = (sp["base"] + (100 - sp["base"]) * max(0.0, boost)) / 100
        d = m["drive"]
        trig = trigger_throttle(m, inp) if self.trigger_ready else 0.0
        thr = max(-1.0, min(1.0, read_axis(d["throttle"], inp, st) + trig))
        steer = read_axis(d["steer"], inp, st) * d["turn"] / 100
        left, right = thr + steer, thr - steer
        n = max(1.0, abs(left), abs(right))
        left, right = left / n, right / n
        out = {}
        self.stick = {}
        for p, c in m["ports"].items():
            mode = c["mode"]
            sign = -1.0 if c.get("invert") else 1.0
            if mode == "drive":
                v = left if c["side"] == "left" else right
                self.stick[p] = abs(v)
                out[p] = ("s", sign * v * scale * c["max"])
            elif mode == "speed":
                v = read_axis(c["input"], inp, st)
                if c["input"] == d["throttle"]:
                    v = max(-1.0, min(1.0, v + trig))
                self.stick[p] = abs(v)
                out[p] = ("s", sign * v * scale * c["max"])
            elif mode == "position":
                out[p] = ("p", sign * read_axis(c["input"], inp, st) * c["range"])
            else:
                out[p] = None
        return out

    def _roll(self, p, goal, a, dt):
        """Free roll for one speed port: ("f", a) to let it roll, ("s", pct) to brake or hold it, or
        None to drive it as usual. a: how fast the motor really turns, in % like the commands."""
        moving = abs(a) >= ROLL_STILL
        state, d = self.roll[p], self.roll_dir[p]
        back = goal != 0 and (goal > 0) != (d > 0)  # stick against the way it was rolling
        if state == "held":
            if back:
                self.value[p] = 0.0
                return ("s", 0)  # stays stopped until the stick comes back to the centre
            state = None
        if state == "brake" and not back:
            state = None
        if state != "brake" and goal != 0 and moving and (goal > 0) != (a > 0):
            state, d = "brake", 1 if a > 0 else -1
            self.value[p] = a
        self.roll_dir[p] = d
        if state == "brake":
            v = abs(self.value[p]) - 100.0 / BRAKE_S * dt * min(1.0, self.stick.get(p, 1.0))
            if v < ROLL_STILL:
                self.roll[p], self.value[p] = "held", 0.0
                return ("s", 0)
            self.roll[p], self.value[p] = "brake", v * d
            return ("s", int(round(v * d)))
        if goal == 0:
            self.roll[p], self.value[p], self.roll_dir[p] = "coast", a, (1 if a > 0 else -1 if a < 0 else 0)
            return ("f", int(round(a)))
        if state == "coast":
            self.value[p] = a  # throttle again while rolling: ramp from where the wheels are
        self.roll[p] = None
        self.roll_dir[p] = 1 if goal > 0 else -1
        return None

    def step(self, inp, dt, stop=False, actual=None):
        """Advances one tick. inp None means no input (motors off / page gone). actual: how fast
        each motor really turns, {port: % of top speed, in the port's own direction}, or None
        when that isn't known (free roll then stays off).
        Returns {port: ("s", pct) | ("f", pct) | ("p", deg, speed_pct) | None}; "f" lets the
        motor roll freely, with how fast it turns."""
        result = {}
        if inp is None or stop:
            self.trigger_ready = False
        elif read_axis("R2", inp) < TRIGGER_REST:
            self.trigger_ready = True
        targets = self.targets(inp) if inp is not None else {}
        for p, c in self.mapping["ports"].items():
            mode = c["mode"]
            if mode in ("off", "follow"):
                result[p] = None
                continue
            t = targets.get(p)
            if mode == "position":
                goal = t[1] if (t and not stop) else self.value[p]  # hold the angle when stopping
                full = c["range"]
            else:
                goal = t[1] if (t and not stop) else 0.0
                full = 100.0
            a = (actual or {}).get(p)
            # Stop, no input and the handbrake always brake: free roll never takes over from them
            rolls = (mode != "position" and c.get("coast") and a is not None
                     and inp is not None and not stop and not inp.get("hand"))
            if not rolls:
                self.roll[p], self.roll_dir[p] = None, 0
            r = self._roll(p, goal, float(a), dt) if rolls else None
            if r is not None:
                result[p] = r
                continue
            if stop or inp is None:
                if mode != "position":
                    self.value[p] = 0.0  # stopping is immediate
            else:
                smooth = c.get("smooth", 0)
                if smooth > 0 and dt > 0:
                    step = full / smooth * dt
                    cur = self.value[p]
                    self.value[p] = cur + max(-step, min(step, goal - cur))
                else:
                    self.value[p] = goal
            v = self.value[p]
            if mode == "position":
                result[p] = ("p", round(v), int(c["speed"]))
            elif inp is not None and inp.get("hand"):
                result[p] = ("s", 0)  # handbrake: only ever takes power away
            else:
                result[p] = ("s", int(round(max(-100, min(100, v)))))
        # followers get exactly what their leader got, after its smoothing: never out of step
        for p, c in self.mapping["ports"].items():
            r = result.get(c.get("leader")) if c["mode"] == "follow" else None
            if r is not None:
                sign = -1 if c.get("invert") else 1
                result[p] = (r[0], r[1] * sign) if r[0] in ("s", "f") else ("p", r[1] * sign, r[2])
        return result


def line(result):
    """{port: cmd} -> 'P A=s:40 B=p:30:60 C=- D=-' for the receiver."""
    parts = []
    for p in PORTS:
        r = result.get(p)
        if r is None:
            parts.append(f"{p}=-")
        elif r[0] == "s":
            parts.append(f"{p}=s:{r[1]}")
        elif r[0] == "f":
            parts.append(f"{p}=s:0:f")  # rolls freely; an older brick reads s:0 and brakes
        else:
            parts.append(f"{p}=p:{r[1]}:{r[2]}")
    return "P " + " ".join(parts)


# ---------- persistence ----------
HERE = os.path.dirname(os.path.abspath(__file__))
SAVED = os.path.join(HERE, "mapping.json")


def load():
    try:
        with open(SAVED, encoding="utf-8") as f:
            return validate(json.load(f))
    except (OSError, ValueError):
        return default()


def save(m):
    with open(SAVED, "w", encoding="utf-8") as f:
        json.dump(m, f, indent=2)
