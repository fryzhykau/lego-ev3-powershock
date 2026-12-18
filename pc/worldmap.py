"""A live map of what the robot has seen, built on the laptop while it drives.

Two parts:
- Where the robot is (odometry): from the wheel motors' angles, which the brick reports 4 times
  a second, the robot's size, and the steering motor's angle (car) or the difference between
  the left and right wheels (tank). A gyro sensor, if plugged in, gives the heading instead.
  This drifts: every slip of a wheel is an error that never goes away.
- What is around it (an occupancy grid): the infrared or ultrasonic sensor, facing forward,
  says how far away the nearest thing is. Cells along that line are probably free, the cell at
  the end is probably taken. Each cell keeps a running score (log-odds), so one bad reading
  doesn't draw a wall. The colour sensor, facing the floor, paints the floor's colour.
  The camera adds what it sees of the floor (pc/floor.py): free up to where something stands on
  it, in about 30 directions at once, trusted half as much as the infrared sensor.
- Where the camera sits on the robot: its height and tilt can be worked out by comparing where
  the camera sees the floor end with what the infrared sensor measures (fit_camera).

Units: centimetres and radians; x is forward from where the map started, y is to the left,
the heading turns anticlockwise. The robot's size is in millimetres, as LEGO parts are.
"""
import json
import math
import os
import threading
import time

import learn
import mapping as controls

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "worldmap.json")

CELL = 4.0  # cm per grid cell
SIZE = 201  # cells per side: 8 m x 8 m, centred where the map started
LO_FREE, LO_HIT, LO_MIN, LO_MAX = -0.4, 0.9, -4.0, 4.0
SHOW = 0.6  # cells scoring above this are drawn as obstacles
TRAIL_MAX = 3000

# The robot's size and where its sensors sit. Defaults fit a small EV3 car or tank.
ROBOT = {
    "wheel": 56.0,       # wheel diameter, mm
    "gear": 1.0,         # drive motor turns per wheel turn: 1 when the motor turns the wheel directly
    "track": 120.0,      # distance between the left and right wheels, mm (tank turning)
    "base": 140.0,       # distance between front and rear axles, mm (car turning)
    "steerRatio": 1.0,   # degrees the front wheels turn per degree of the steering motor
    "eyeAhead": 60.0,    # infrared sensor (or the only range sensor): mm ahead of the driven axle
    "usAhead": 60.0,     # ultrasonic sensor, when it sits somewhere else: mm ahead of the driven axle
    "eyeAngle": 0.0,     # ... and which way it faces: 0 = ahead, 90 = left, -90 = right
    "floorAhead": 40.0,  # colour sensor: mm ahead of the driven axle
    "gyroSign": 1,       # 1 if the gyro counts anticlockwise turns as positive, -1 if not
    "camAhead": 40.0,    # Raspberry Pi camera: mm ahead of the driven axle
    "camHeight": 150.0,  # ... mm above the floor
    "camTilt": 15.0,     # ... degrees it looks down (0 = level)
    "camFov": 62.0,      # ... degrees it sees across (62 for the Pi camera v2, 54 for v1)
    "weight": 0.0,       # the whole robot with batteries, grams; 0 = not weighed yet
}
LIMITS = {"wheel": (20, 200), "gear": (0.1, 10), "track": (40, 400), "base": (40, 400), "steerRatio": (0.05, 3.0),
          "eyeAhead": (-600, 600), "usAhead": (-600, 600), "eyeAngle": (-180, 180), "floorAhead": (-600, 600),
          "camAhead": (-600, 600), "camHeight": (30, 600), "camTilt": (-10, 60), "camFov": (30, 160),
          "weight": (0, 20000)}

FED_FRESH = 1.5   # s: status lines older than this are no longer "now"
IR_RANGE = 70.0   # cm at proximity 100; the EV3 IR sensor is roughly linear up to here
IR_NOTHING = 95   # proximity at or above this: nothing in range
US_RANGE = 150.0  # cm; ultrasonic readings beyond this are too wide to place well

# Things the camera recognises, placed on the map
SEE_SCORE = 0.5     # recognitions less sure than this aren't placed
SEE_FAR = 400.0     # cm; anything placed further away than this is too uncertain
SEE_KEEP = 50       # most things kept on the map
SEE_SHOW = 2        # seen this many times before it's shown, so one wrong guess isn't drawn
SEE_MISSES = 15     # in view this many times without being seen: it has gone (a person walked off)
IR_CONE = 12.0      # degrees either side of the IR sensor's line where its distance is used instead

# The camera's free floor (pc/floor.py)
CAM_FAR = 200.0     # cm; free floor further than this isn't trusted
CAM_QUALITY = 0.7   # below this the floor in front is too patterned to trust the camera
CAM_LATENCY = 0.15  # s: a picture is about this old by the time it has been read and scanned
CAM_WEIGHT = 0.5    # how much the camera counts in the map, against the infrared sensor's 1
CAM_FRESH = 1.5     # s: an older camera view isn't shown or used
CAREFUL = ("person", "cat", "dog", "bird")  # things the brake gives more room to
CAREFUL_NEAR = 150.0  # cm
CLEAR_REACH = 80.0  # cm: how far to each side clearance() looks
BEHIND_REACH = 50.0  # cm: how far back behind() looks
SLIP_CM = 8.0        # every this much by the wheels, the map checks the robot really moved:
SLIP_DEG = 1.5       # ... the wheels' angles turning it 4° or more while the gyro saw less than this,
SLIP_TURN_DEG = 4.0
SLIP_SEEN_CM = 2.0   # ... or, going straight at something, the distance ahead changing less than this
TAIL_CM = 10.0       # how far the robot sticks out behind the driven axle, for marking what it backs into
FELT_KEEP = 100      # most felt marks kept
FELT_TENTATIVE_S = 30.0  # stuck with the wheels turned can be grip, not an obstacle: that mark fades after this
FELT_REACH = 60.0    # cm: how far ahead of the nose ahead_felt() looks
FIT_BIN = 5.0       # cm: one placement sample is kept per this much distance
FIT_KEEP = 20       # most placement samples kept


def cam_angles(r):
    """The camera's view across and up-down, in radians (its pictures are 4:3)."""
    fov = math.radians(r["camFov"])
    return fov, 2 * math.atan(math.tan(fov / 2) * 3 / 4)


def ground(y, r, tilt=None, height=None):
    """How far from the camera (cm, along the floor) row y of the picture (0 top, 1 bottom) meets
    the floor, or None if that row is at or above the horizon."""
    _, vfov = cam_angles(r)
    tilt = math.radians(r["camTilt"]) if tilt is None else tilt
    height = r["camHeight"] / 10 if height is None else height
    down = tilt + (min(y, 1.0) - 0.5) * vfov
    if down <= math.radians(2):
        return None
    return height / math.tan(down)


def fit_camera(samples, vfov, height=None):
    """The camera's tilt (and height, if not given) that best explain where it saw the floor end,
    given how far away the infrared sensor said the thing was.
    samples: [(cm from the camera along the floor, row 0..1)]. height in cm.
    Returns (tilt in radians, height in cm, rms error in radians)."""
    def tilt_for(h):
        ts = [math.atan(h / d) - (y - 0.5) * vfov for d, y in samples]
        t = sum(ts) / len(ts)
        return t, math.sqrt(sum((x - t) ** 2 for x in ts) / len(ts))
    if height is not None:
        t, err = tilt_for(height)
        return t, height, err
    best = None
    for k in range(12, 241):  # 3 to 60 cm, in quarter centimetres
        h = k / 4
        t, err = tilt_for(h)
        if best is None or err < best[2]:
            best = (t, h, err)
    return best


def robot_settings(d):
    """Checked robot settings: unknown keys dropped, numbers kept in range."""
    out = dict(ROBOT)
    d = d if isinstance(d, dict) else {}
    if "usAhead" not in d and "eyeAhead" in d:
        d = dict(d, usAhead=d["eyeAhead"])  # saved before the ultrasonic had its own place: it sat with the infrared
    for k, (lo, hi) in LIMITS.items():
        try:
            out[k] = max(lo, min(hi, float(d.get(k, out[k]))))
        except (TypeError, ValueError, AttributeError):
            pass
    try:
        out["gyroSign"] = -1 if int(d.get("gyroSign", 1)) < 0 else 1
    except (TypeError, ValueError, AttributeError):
        pass
    return out


def layout(mapping):
    """Which ports move the robot, from the controls mapping:
    {"type": "tank", "left": {port: sign}, "right": {port: sign}} or
    {"type": "car", "drive": {port: sign}, "steer": (port, sign) | None} or None."""
    ports = controls.effective((mapping or {}).get("ports") or {})  # followers count as what they follow
    sign = lambda c: -1 if c.get("invert") else 1  # noqa: E731
    left = {p: sign(c) for p, c in ports.items() if c.get("mode") == "drive" and c.get("side") == "left"}
    right = {p: sign(c) for p, c in ports.items() if c.get("mode") == "drive" and c.get("side") == "right"}
    if left and right:
        return {"type": "tank", "left": left, "right": right}
    throttle = ((mapping or {}).get("drive") or {}).get("throttle")
    speed = {p: c for p, c in ports.items() if c.get("mode") == "speed"}
    drive = {p: sign(c) for p, c in speed.items() if c.get("input") == throttle} or {p: sign(c) for p, c in speed.items()}
    if not drive:
        return None
    steer = next(((p, sign(c)) for p, c in sorted(ports.items()) if c.get("mode") == "position"), None)
    return {"type": "car", "drive": drive, "steer": steer}


def cm_per_deg(robot):
    """cm the robot moves per degree a drive motor turns. Gears between motor and wheel (a gearbox,
    a differential's ring) change how far one motor turn carries it, so they count as much as the wheel."""
    return math.pi * robot["wheel"] / 10 / 360 / robot["gear"]


def forward_speed(speeds, lay, robot):
    """cm/s forward (negative: backwards) from the drive motors' speeds in degrees a second."""
    if not lay:
        return 0.0
    per_deg = cm_per_deg(robot)
    groups = (lay["left"], lay["right"]) if lay["type"] == "tank" else (lay["drive"],)
    means = [sum(speeds.get(p, 0) * s for p, s in g.items()) / len(g) for g in groups if g]
    return sum(means) / len(means) * per_deg if means else 0.0


STILL_DEG = 1  # a driving motor that turned no more than this between two status lines stood still


def drive_ports(lay):
    """The ports whose motors move the robot: both sides of a tank, the driven wheels of a car."""
    if lay["type"] == "tank":
        return list(lay["left"]) + list(lay["right"])
    return list(lay["drive"])


class Odometry:
    """Dead reckoning from wheel motor angles."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.x = self.y = self.th = 0.0
        self.last = None
        self.gyro0 = None
        self.gyro_last = None  # the previous gyro reading, to tell how much it changed
        self.th0 = 0.0
        self.ds = 0.0  # cm driven in the last update, forward positive

    def relink(self):
        """The brick program restarted: its motor angles start again from 0."""
        self.last = None
        self.gyro0 = self.gyro_last = None

    def update(self, tachos, lay, robot, gyro=None):
        """tachos: {port: degrees}. Returns the distance moved (cm)."""
        self.ds = self.dth = self.dth_wheels = 0.0
        if self.last is None:
            self.last = dict(tachos)
            if gyro is not None:
                self.gyro0, self.th0, self.gyro_last = gyro, self.th, gyro
            return 0.0
        d = {p: tachos[p] - self.last.get(p, tachos[p]) for p in tachos}
        self.last = dict(tachos)
        if not lay:
            return 0.0
        per_deg = cm_per_deg(robot)
        mean = lambda ports: sum(d.get(p, 0) * s for p, s in ports.items()) / max(1, len(ports))  # noqa: E731
        if lay["type"] == "tank":
            dl, dr = mean(lay["left"]) * per_deg, mean(lay["right"]) * per_deg
            ds, dth = (dl + dr) / 2, (dr - dl) / (robot["track"] / 10)
        else:
            ds = mean(lay["drive"]) * per_deg
            dth = 0.0
            if lay["steer"] and lay["steer"][0] in tachos:
                port, s = lay["steer"]
                wheels = math.radians(max(-80.0, min(80.0, tachos[port] * s * robot["steerRatio"])))
                dth = -ds * math.tan(wheels) / (robot["base"] / 10)  # steering right turns clockwise
        self.dth_wheels = dth  # what the wheels say it turned, whatever the gyro says
        if gyro is not None:
            if self.gyro0 is None:
                self.gyro0, self.th0 = gyro, self.th
            elif self.gyro_last is not None and all(abs(d.get(p, 0)) <= STILL_DEG for p in drive_ports(lay)):
                # The wheels didn't turn, so the robot didn't either: what the gyro moved is drift.
                # (An EV3 gyro that was nudged while it set its zero keeps drifting, often a few degrees a minute.)
                self.gyro0 += gyro - self.gyro_last
            self.gyro_last = gyro
            new_th = self.th0 + math.radians((gyro - self.gyro0) * robot["gyroSign"])
            dth = new_th - self.th
        self.ds, self.dth = ds, dth
        mid = self.th + dth / 2
        self.x += ds * math.cos(mid)
        self.y += ds * math.sin(mid)
        self.th += dth
        return abs(ds)


class Grid:
    """Occupancy grid: a log-odds score per cell, plus floor colours."""

    def __init__(self, cell=CELL, size=SIZE):
        self.cell, self.size, self.half = cell, size, size // 2
        self.lo = [0.0] * (size * size)
        self.touched = set()  # cells with any score, so listing them stays quick
        self.floor = {}

    def index(self, x, y):
        i, j = int(round(x / self.cell)) + self.half, int(round(y / self.cell)) + self.half
        return (i, j) if 0 <= i < self.size and 0 <= j < self.size else None

    def _add(self, ij, v):
        k = ij[0] * self.size + ij[1]
        self.lo[k] = max(LO_MIN, min(LO_MAX, self.lo[k] + v))
        self.touched.add(k)

    def ray(self, x, y, th, dist, hit, start=0.0, weight=1.0):
        """A range reading from (x, y) facing th: free from start up to dist, and taken at dist if hit."""
        end = self.index(x + dist * math.cos(th), y + dist * math.sin(th)) if hit else None
        seen = set()
        steps = int(dist / (self.cell / 2))
        for n in range(int(start / (self.cell / 2)), steps):
            r = n * self.cell / 2
            ij = self.index(x + r * math.cos(th), y + r * math.sin(th))
            if ij is None or ij == end or ij in seen:
                continue
            seen.add(ij)
            self._add(ij, LO_FREE * weight)
        if end is not None:
            self._add(end, LO_HIT * weight)

    def paint(self, x, y, colour):
        ij = self.index(x, y)
        if ij is not None:
            self.floor[ij] = colour

    def cells(self):
        """[[i, j, score], ...] for cells that look taken; i, j relative to the start."""
        out = []
        for k in sorted(self.touched):
            v = self.lo[k]
            if v > SHOW:
                out.append([k // self.size - self.half, k % self.size - self.half, round(v, 1)])
        return out


class WorldMap:
    def __init__(self, config=CONFIG):
        self.lock = threading.Lock()
        self.config = config
        self.robot = self._load()
        self.fit = {}  # placement samples by distance: {bin: (infrared cm, row)}, kept when the map is cleared
        # what each floor taught it about the wheels (pc/learn.py), kept when the map is cleared;
        # Practice's pretend infrared is exact, so there it can learn from that too
        self.learner = (learn.WheelLearner(os.path.join(os.path.dirname(config), "learned.json"))
                        if config else learn.WheelLearner(None, kinds=("us", "ir")))
        self.floor, self.gear_used = "unknown", self.robot["gear"]
        self.reset()

    def _load(self):
        if self.config is None:
            return dict(ROBOT)
        try:
            with open(self.config, encoding="utf-8") as f:
                return robot_settings(json.load(f))
        except (OSError, ValueError):
            return dict(ROBOT)

    def set_robot(self, d):
        r = robot_settings(d if isinstance(d, dict) else {})
        with self.lock:
            self.robot = r
        if self.config is None:
            return r
        try:
            with open(self.config, "w", encoding="utf-8") as f:
                json.dump(r, f, indent=2)
        except OSError:
            pass
        return r

    def reset(self):
        with self.lock:
            self.odo = Odometry()
            self.grid = Grid()
            self.trail = [[0.0, 0.0]]
            self.sensors = {}
            self.eye = None  # last range reading: {"dist", "hit", "kind", "at", "speed"}
            self.fed_at = 0.0  # when the brick last sent a status line
            self.updates = 0
            self.lay = None
            self.speed = 0.0  # cm/s forward, from the speeds the brick measures at the wheels
            self.objects = []  # what the camera recognised: {"label", "x", "y", "n", "seen", "miss"}
            self.view = None  # the camera's latest free floor (surround)
            self.travel = 0.0  # cm the wheels have driven, either way, since the map started
            self.slip = None  # the stretch being checked for spinning wheels (SLIP_CM)
            self.slipping = False  # the last stretch's wheels turned but the robot didn't
            self.prev_readings = {}  # the range readings before the latest move, where a stretch starts from
            self.slip_dir = 0  # which way the last checked stretch went (0: it had stopped)
            # where it got stuck against something it couldn't see: (x, y, 1 ahead / -1 behind, until):
            # until is None for a sure mark, else when a tentative one fades
            self.felt = []

    def relink(self):
        with self.lock:
            self.odo.relink()
            self.eye = self.view = None
            self.fed_at = 0.0

    def feed(self, telemetry, mapping, now=None):
        """One status line from the brick (see ev3_brick.parse_telemetry)."""
        if not telemetry:
            return
        now = time.monotonic() if now is None else now
        self.fed_at = now
        lay = layout(mapping)
        motors = telemetry.get("motors") or {}
        sensors = telemetry.get("sensors") or {}
        floor = ((mapping or {}).get("auto") or {}).get("floor") or "unknown"
        with self.lock:
            r = self.robot
            cpd = self.learner.cm_per_deg(floor)
            if cpd:  # this floor has taught it how far the wheels really carry it
                r = dict(r, gear=learn.gear_for(cpd, r["wheel"]))
            self.floor, self.gear_used = floor, r["gear"]
            gyro = next((s["value"] for s in sensors.values() if s["kind"] == "gy"), None)
            o = self.odo
            x0, y0 = o.x, o.y
            self.odo.update({p: m["tacho"] for p, m in motors.items()}, lay, r, gyro)
            self.travel += abs(self.odo.ds)
            self.lay, self.sensors, self.updates = lay, sensors, self.updates + 1
            # the brick's own speed readings, not angle changes between lines: lines can arrive
            # bunched up after a WiFi hiccup, and that would look like a sudden burst of speed
            self.speed = forward_speed({p: m.get("speed", 0) for p, m in motors.items()}, lay, r)
            if not any(s["kind"] in ("ir", "us") for s in sensors.values()):
                quiet = [k for k in (telemetry.get("quiet") or {}).values() if k in ("ir", "us")]
                if not quiet:
                    self.eye = None  # no range sensor plugged in
                elif self.eye is None:
                    # there, but silent from the start: nothing to go by, so the brake counts it as blind
                    self.eye = {"dist": None, "hit": False, "kind": quiet[0], "at": float("-inf"),
                                "speed": round(self.speed, 1)}
                # else: the last reading stays and ages, so the brake soon stops trusting it
            if math.hypot(o.x - self.trail[-1][0], o.y - self.trail[-1][1]) >= 1.0:
                self.trail.append([round(o.x, 1), round(o.y, 1)])
                del self.trail[:-TRAIL_MAX]
            seen, readings = [], {}
            for s in sensors.values():
                if s["kind"] in ("ir", "us"):
                    if s["kind"] == "ir":
                        hit = s["value"] < IR_NOTHING
                        dist = max(0, s["value"]) * IR_RANGE / 100 if hit else IR_RANGE
                    else:
                        hit = 0 < s["value"] <= US_RANGE
                        dist = s["value"] if hit else US_RANGE
                    ahead = (r["eyeAhead"] if s["kind"] == "ir" else r["usAhead"]) / 10
                    ex, ey = o.x + ahead * math.cos(o.th), o.y + ahead * math.sin(o.th)
                    face = o.th + math.radians(r["eyeAngle"])
                    self.grid.ray(ex, ey, face, dist, hit)
                    seen.append((not hit, dist, s["kind"], ahead))
                    readings[s["kind"]] = dist if hit else None
                elif s["kind"] == "col" and s["value"] >= 0:
                    ahead = r["floorAhead"] / 10
                    self.grid.paint(o.x + ahead * math.cos(o.th), o.y + ahead * math.sin(o.th), s["value"])
            if seen:
                # infrared and ultrasonic both plugged in: the brake goes by whichever sees the nearer thing,
                # since each misses what the other sees (dark surfaces, soft or slanted ones). They may sit
                # apart, so each distance counts from the front-most of them: one further back sees further.
                front = max(a for *_, a in seen)
                miss, dist, kind = min((m, d - (front - a), k) for m, d, k, a in seen)
                self.eye = {"dist": round(max(0.0, dist), 1), "hit": not miss, "kind": kind, "at": now,
                            "speed": round(self.speed, 1), "ahead": round(front * 10, 1)}
            self._check_slip(r, readings, gyro is not None, x0, y0, now)
            self.prev_readings = readings
            if lay and abs(r["eyeAngle"]) < 10:
                self.learner.step(floor, readings, o.ds / cm_per_deg(r), math.degrees(o.dth), self.slipping,
                                  cm_per_deg(r))

    def _check_slip(self, r, readings, has_gyro, x0, y0, now):
        """Every SLIP_CM by the wheels: did the robot really move? With a gyro, the wheels' angles turning
        it while the gyro sees nothing means it didn't; going straight at something, so does a distance
        ahead that stays put. Then it's pushing against something it can't see (a thin table leg), or
        spinning its wheels: the map takes back the distance it counted and marks something there
        (a felt mark), ahead or behind, so self-driving keeps away from it. Stuck with the wheels
        turned may only be grip (on thick carpet, front wheels at full lock plough the pile and the
        driven ones spin), so that mark is tentative and fades; stuck with them straight, something is
        there, and the mark is sure. Lock held."""
        o = self.odo
        way = 1 if o.ds > 0 else -1 if o.ds < 0 else 0
        if not way:
            # standing still: the next stretch starts afresh, and an old verdict mustn't outlast it
            # (self-driving would take it for spinning wheels again once it drives on)
            self.slip, self.slip_dir, self.slipping = None, 0, False
            return
        w = self.slip
        if w is None or way != w["dir"]:
            # from where it was before this move: at speed one move can be the whole stretch
            w = self.slip = {"travel": self.travel - abs(o.ds), "x": x0, "y": y0, "wheels": 0.0, "turned": 0.0,
                             "eye": dict(self.prev_readings), "dir": way,
                             # just set off, or changed direction: the ultrasonic lags half a second behind,
                             # so on this first stretch only the gyro can tell
                             "settled": self.slip_dir == way}
        w["wheels"] += o.dth_wheels
        w["turned"] += o.dth
        if self.travel - w["travel"] < SLIP_CM:
            return
        self.slip, self.slip_dir = None, w["dir"]
        wheels, turned = abs(math.degrees(w["wheels"])), abs(math.degrees(w["turned"]))
        both = [k for k in ("us", "ir") if w["eye"].get(k) is not None and readings.get(k) is not None]
        seen_move = any(abs(readings[k] - w["eye"][k]) >= SLIP_SEEN_CM for k in both)
        # Just set off, or changed direction: the ultrasonic lags half a second, and the turned wheels
        # may not have bitten yet, so the first stretch isn't judged. And a distance ahead that changed
        # means it moved, whatever the gyro says: on thick carpet turned front wheels slide over the pile
        # (understeer), so the car goes on almost straight and the gyro sees little turning.
        slip = False
        if w["settled"] and not seen_move:
            slip = has_gyro and wheels >= SLIP_TURN_DEG and turned < SLIP_DEG
            if not slip and wheels < SLIP_DEG * 2 and turned < SLIP_DEG * 2:  # straight: the distance must change
                slip = bool(both)
        self.slipping = slip
        if slip and w["dir"]:
            o.x, o.y = w["x"], w["y"]  # it didn't really go anywhere
            self._feel(r, w["dir"], wheels < SLIP_TURN_DEG, now)

    def _feel(self, r, way, sure, now):
        """A felt mark: something across the robot's nose (way 1) or tail (-1). Only a sure one goes on
        the map's grid (which keeps it); a tentative one is kept in the list until it fades. Lock held."""
        o, g = self.odo, self.grid
        at = max(r["eyeAhead"], r["usAhead"]) / 10 + 2 if way > 0 else -TAIL_CM
        half = r["track"] / 20 + 2
        c, s = math.cos(o.th), math.sin(o.th)
        cx, cy = o.x + at * c, o.y + at * s
        w = -half
        while sure and w <= half:
            ij = g.index(cx - w * s, cy + w * c)
            if ij is not None:
                g._add(ij, LO_HIT * 2)
            w += g.cell / 2
        self.felt.append((round(cx, 1), round(cy, 1), way, None if sure else now + FELT_TENTATIVE_S))
        del self.felt[:-FELT_KEEP]

    def _felt_now(self, now):
        """The felt marks that haven't faded. Lock held."""
        now = time.monotonic() if now is None else now
        return [f for f in self.felt if f[3] is None or f[3] > now]

    def ahead_felt(self, reach=FELT_REACH, now=None):
        """How far ahead of the nose the nearest felt mark is (cm), within the robot's width, or None:
        the sensors can't see what it felt, so self-driving goes by this as well."""
        with self.lock:
            o, r = self.odo, self.robot
            front = max(r["eyeAhead"], r["usAhead"]) / 10
            half = r["track"] / 20 + 2
            c, s = math.cos(o.th), math.sin(o.th)
            best = None
            for fx, fy, *_ in self._felt_now(now):
                dx, dy = fx - o.x, fy - o.y
                along, across = dx * c + dy * s - front, -dx * s + dy * c
                # still pushing, the map counts on up to SLIP_CM past the mark before taking it back:
                # a mark that far "inside" the nose is at the nose
                if -SLIP_CM <= along <= reach and abs(across) <= half and (best is None or along < best):
                    best = max(0.0, along)
            return best

    def learned(self):
        with self.lock:
            return dict(self.learner.snapshot(), floor=self.floor, gear=round(self.gear_used, 3),
                        using=self.learner.cm_per_deg(self.floor) is not None)

    def forget_learned(self, floor=None):
        with self.lock:
            self.learner.forget(floor)

    def travelled(self):
        """cm the wheels have driven, either way, since the map started (for the turning circle)."""
        with self.lock:
            return self.travel

    def position(self):
        """Where the robot is on the map, in cm from where the map started: (x, y)."""
        with self.lock:
            return self.odo.x, self.odo.y

    def heading(self):
        """Which way the robot faces (radians, anticlockwise), and whether a gyro measures it."""
        with self.lock:
            return self.odo.th, any(s["kind"] == "gy" for s in self.sensors.values())

    def clearance(self, reach=CLEAR_REACH):
        """How clear the map says each side is, ahead-left and ahead-right of the robot, within
        `reach` cm: (left, right). Free cells count 1, cells where something was seen count -3,
        cells never seen 0. For choosing which way to turn."""
        with self.lock:
            o, g = self.odo, self.grid
            out = []
            for side in (1, -1):  # left is anticlockwise
                score, seen = 0, set()
                for deg in range(20, 95, 10):
                    a = o.th + side * math.radians(deg)
                    for r in range(8, int(reach), int(g.cell)):
                        ij = g.index(o.x + r * math.cos(a), o.y + r * math.sin(a))
                        if ij is None or ij in seen:
                            continue
                        seen.add(ij)
                        v = g.lo[ij[0] * g.size + ij[1]]
                        score += -3 if v > SHOW else 1 if v < -SHOW else 0
                out.append(score)
            return out[0], out[1]

    def behind(self, reach=BEHIND_REACH, now=None):
        """How far behind the driven axle the map shows something, in cm, within `reach`, or None.
        The sensors only look ahead, but whatever they saw before the robot turned is still on the
        map, so backing up needn't be completely blind. Looks along a strip as wide as the wheels
        (plus a little); cells never seen count as free, since there's nothing better to go by.
        Felt marks count too, tentative ones as long as they last."""
        with self.lock:
            o, g = self.odo, self.grid
            half = self.robot["track"] / 20 + 3
            c, s = math.cos(o.th), math.sin(o.th)
            best = None
            for fx, fy, *_ in self._felt_now(now):
                dx, dy = fx - o.x, fy - o.y
                back, across = -(dx * c + dy * s), -dx * s + dy * c
                if 0 <= back <= reach and abs(across) <= half and (best is None or back < best):
                    best = back
            step = g.cell / 2
            for n in range(int(g.cell / step), int(reach / step) + 1):  # from one cell back: not under the robot
                r = n * step
                if best is not None and r >= best:
                    break
                w = -half
                while w <= half:
                    ij = g.index(o.x - r * c - w * s, o.y - r * s + w * c)
                    if ij is not None and g.lo[ij[0] * g.size + ij[1]] > SHOW:
                        return r
                    w += step
            return best

    def eye_now(self):
        """The latest range reading for the brake, with the robot's measured speed, and the robot's settings."""
        with self.lock:
            return (dict(self.eye) if self.eye else None), dict(self.robot)

    def see(self, items, now=None):
        """Places what the camera recognised (vision.decode's items) on the map, around the robot.
        Which way: from where the box is across the picture. How far: from where its bottom edge
        meets the floor, given the camera's height and tilt; or the IR sensor's distance, if the
        thing is straight ahead and the sensor sees something there."""
        now = time.monotonic() if now is None else now
        with self.lock:
            r, o, eye = self.robot, self.odo, self.eye
            fov, _ = cam_angles(r)
            cx, cy = o.x + r["camAhead"] / 10 * math.cos(o.th), o.y + r["camAhead"] / 10 * math.sin(o.th)
            placed = []
            for t in items:
                if t.get("score", 0) < SEE_SCORE:
                    continue
                x0, y0, x1, y1 = t["box"]
                bearing = (0.5 - (x0 + x1) / 2) * fov  # left of centre is positive, like the map's turns
                dist = ground(y1, r)  # where its bottom edge meets the floor
                if dist is None:
                    continue  # at or above the horizon: it isn't standing on the floor
                ir_ok = eye and eye["hit"] and eye["kind"] == "ir" and now - eye["at"] < 0.5
                if ir_ok and abs(math.degrees(bearing) - r["eyeAngle"]) < IR_CONE:
                    dist = eye["dist"] + (eye.get("ahead", r["eyeAhead"]) - r["camAhead"]) / 10
                if not 5 <= dist <= SEE_FAR:
                    continue
                a = o.th + bearing
                placed.append((t["label"], cx + dist * math.cos(a), cy + dist * math.sin(a), dist))
            matched = set()
            for label, x, y, dist in placed:
                near = max(30.0, dist * 0.25)  # far things are placed less exactly
                best = None
                for k, ob in enumerate(self.objects):
                    d = math.hypot(ob["x"] - x, ob["y"] - y)
                    if ob["label"] == label and k not in matched and d < near and (best is None or d < best[1]):
                        best = (k, d)
                if best:
                    ob = self.objects[best[0]]
                    w = 1.0 / min(10, ob["n"] + 1)
                    ob["x"] += (x - ob["x"]) * w
                    ob["y"] += (y - ob["y"]) * w
                    ob["n"], ob["seen"], ob["miss"] = ob["n"] + 1, now, 0
                    matched.add(best[0])
                else:
                    self.objects.append({"label": label, "x": x, "y": y, "n": 1, "seen": now, "miss": 0})
                    matched.add(len(self.objects) - 1)
            # things that should be in view but weren't seen this time: after a while, they've gone
            keep = []
            for k, ob in enumerate(self.objects):
                if k not in matched:
                    dx, dy = ob["x"] - cx, ob["y"] - cy
                    off = (math.atan2(dy, dx) - o.th + math.pi) % (2 * math.pi) - math.pi
                    if abs(off) < fov * 0.4 and math.hypot(dx, dy) < 250:
                        ob["miss"] += 1
                if ob["miss"] < SEE_MISSES:
                    keep.append(ob)
            keep.sort(key=lambda ob: ob["seen"])
            self.objects = keep[-SEE_KEEP:]

    def surround(self, scan, now=None):
        """The camera's free floor (floor.Scanner.scan) into the map, around the robot: free up to
        where something stands in each direction. Also keeps the nearest thing in the robot's way,
        for the brake, and compares with the infrared sensor to learn where the camera sits."""
        now = time.monotonic() if now is None else now
        with self.lock:
            r, o = self.robot, self.odo
            fov, _ = cam_angles(r)
            cols = scan["cols"]
            n = len(cols)
            cx, cy = o.x + r["camAhead"] / 10 * math.cos(o.th), o.y + r["camAhead"] / 10 * math.sin(o.th)
            near = ground(1.0, r)  # the nearest floor in the picture: anything closer is out of view
            top = ground(0.0, r)
            far = CAM_FAR if top is None else min(CAM_FAR, top)
            dirs = []
            for i, e in enumerate(cols):
                b = (0.5 - (i + 0.5) / n) * fov  # left of centre is positive
                d = None if e is None else ground(e, r)
                hit = d is not None and d <= CAM_FAR
                dirs.append((b, d if hit else far, hit))
            good = scan["quality"] >= CAM_QUALITY and near is not None
            if good:
                for b, d, hit in dirs:
                    if d > near:
                        self.grid.ray(cx, cy, o.th + b, d, hit, start=near, weight=CAM_WEIGHT)
            # the nearest thing in the robot's way: straight ahead, within its width
            half = r["track"] / 20 + 3
            ahead = None
            for b, d, hit in dirs:
                if hit and abs(d * math.sin(b)) <= half:
                    f = d * math.cos(b)
                    ahead = f if ahead is None else min(ahead, f)
            self.view = {"at": now - CAM_LATENCY, "seen": now, "dirs": dirs, "near": near, "good": good,
                         "quality": scan["quality"], "ahead": ahead, "cam": (cx, cy, o.th)}
            self._sample(cols, fov, scan["quality"], now)

    def _sample(self, cols, fov, quality, now):
        """One placement sample, when the infrared sensor straight ahead and the camera both see
        the same thing, and the robot stands still (so the two readings are of the same moment)."""
        r, eye = self.robot, self.eye
        if not eye or not eye["hit"] or now - eye["at"] > 0.3 or abs(self.speed) > 2 or quality < CAM_QUALITY:
            return
        if abs(r["eyeAngle"]) > 10:
            return
        n = len(cols)
        line = [cols[i] for i in range(n) if abs(math.degrees((0.5 - (i + 0.5) / n) * fov) - r["eyeAngle"]) <= 6]
        if not line or any(e is None for e in line) or max(line) - min(line) > 0.06:
            return
        d = eye["dist"] + (eye.get("ahead", r["eyeAhead"]) - r["eyeAhead"]) / 10  # from the infrared's own place
        self.fit[int(d // FIT_BIN)] = (d, sorted(line)[len(line) // 2])
        while len(self.fit) > FIT_KEEP:
            self.fit.pop(next(iter(self.fit)))

    def placement(self):
        """Where the camera sits, as the camera and infrared sensor see it:
        {"samples", "ready", "tilt" (degrees), "height" (mm, or None if the samples can't tell), "error" (degrees)}."""
        with self.lock:
            r, fit = self.robot, list(self.fit.values())
        out = {"samples": len(fit), "ready": False}
        if len(fit) < 3:
            return out
        _, vfov = cam_angles(r)
        pts = [(d + (r["eyeAhead"] - r["camAhead"]) / 10, y) for d, y in fit]
        pts = [(d, y) for d, y in pts if d > 3]
        if len(pts) < 3:
            return out
        ds = [d for d, _ in pts]
        spread = max(ds) / min(ds) >= 1.6 and len(pts) >= 4  # near and far: enough to tell the height too
        tilt, height, err = fit_camera(pts, vfov, None if spread else r["camHeight"] / 10)
        out.update({"ready": True, "tilt": round(math.degrees(tilt), 1), "height": round(height * 10) if spread else None,
                    "error": round(math.degrees(err), 1), "from": [round(min(ds)), round(max(ds))]})
        return out

    def forget_placement(self):
        with self.lock:
            self.fit = {}

    def camera_now(self, now=None):
        """The camera's nearest thing in the robot's way, for the brake: {"dist" (cm from the camera,
        or None), "at", "good", "careful" (a person or pet close ahead, or None), "speed"}, or None
        when the camera isn't watching the floor."""
        now = time.monotonic() if now is None else now
        with self.lock:
            v = self.view
            careful = None
            if self.objects:
                r, o = self.robot, self.odo
                cx, cy = o.x + r["camAhead"] / 10 * math.cos(o.th), o.y + r["camAhead"] / 10 * math.sin(o.th)
                for ob in self.objects:
                    if ob["label"] in CAREFUL and ob["n"] >= SEE_SHOW and now - ob["seen"] < 2.0:
                        dx, dy = ob["x"] - cx, ob["y"] - cy
                        off = (math.atan2(dy, dx) - o.th + math.pi) % (2 * math.pi) - math.pi
                        if math.hypot(dx, dy) < CAREFUL_NEAR and abs(off) < math.radians(50):
                            careful = ob["label"]
                            break
            if not v:
                return None
            # an old view is still returned: the brake must know the camera stopped while it was watching
            return {"dist": None if v["ahead"] is None else round(v["ahead"], 1), "at": v["at"],
                    "good": v["good"], "careful": careful, "speed": round(self.speed, 1)}

    def end_view(self):
        """The camera stopped watching the floor on purpose (the page stopped asking)."""
        with self.lock:
            self.view = None

    def snapshot(self):
        place = self.placement()  # takes the lock itself
        now = time.monotonic()
        with self.lock:
            o = self.odo
            v = self.view if self.view and now - self.view["seen"] < CAM_FRESH else None
            view = None
            if v:
                cx, cy, th = v["cam"]
                near = v["near"] or 0.0
                pt = lambda b, d: [round(cx + d * math.cos(th + b), 1), round(cy + d * math.sin(th + b), 1)]  # noqa: E731
                view = {"good": v["good"], "quality": v["quality"], "ahead": None if v["ahead"] is None else round(v["ahead"], 1),
                        "pts": [pt(b, near) + pt(b, max(near, d)) + [1 if hit else 0] for b, d, hit in v["dirs"]]}
            # with no status from the brick, its last readings aren't shown as if they were current
            live = now - self.fed_at < FED_FRESH
            return {
                "pose": {"x": round(o.x, 1), "y": round(o.y, 1), "heading": round(math.degrees(o.th), 1)},
                "live": live,
                "speed": round(self.speed, 1) if live else 0.0,  # cm/s forward, from the wheels
                "trail": list(self.trail),
                "cells": self.grid.cells(),
                "floor": [[i - self.grid.half, j - self.grid.half, c] for (i, j), c in self.grid.floor.items()],
                "cell": self.grid.cell,
                "robot": dict(self.robot),
                "learned": dict(self.learner.snapshot(), floor=self.floor, gear=round(self.gear_used, 3),
                                using=self.learner.cm_per_deg(self.floor) is not None),
                "slipping": self.slipping,
                "felt": [[x, y, until is None] for x, y, _, until in self._felt_now(now)],
                "layout": self.lay["type"] if self.lay else None,
                "sensors": self.sensors if live else {},
                "eye": {k: v for k, v in self.eye.items() if k != "at"} if self.eye and live else None,
                "objects": [{"label": ob["label"], "x": round(ob["x"], 1), "y": round(ob["y"], 1),
                             "seen": round(now - ob["seen"], 1)} for ob in self.objects if ob["n"] >= SEE_SHOW],
                "view": view,
                "placement": place,
                "updates": self.updates,
            }
