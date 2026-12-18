"""Learning how far the wheels really carry the robot, on each floor.

The wheel angles say how far it went only through the gearing and wheel size, and thick carpet,
a slippery floor or a wrong setting all make that wrong (on the real car the setting was out by
2.7 times). The ultrasonic sensor measures real centimetres: while the robot drives straight at
something that stands still, the distance ahead shrinks by exactly as much as it moves (even when
the wall is at an angle, since it moves along the sensor's line). So over a straight stretch, the
slope of distance against motor degrees is the real cm per motor degree.

A stretch counts only if it's long enough (RUN_CM) and its readings fall on a straight line
(R2_MIN), which rules out something moving in front, a turn, or a reading that jumped. Each floor
keeps its own value, averaged over its stretches, and saved in pc/learned.json (git-ignored).
"""
import json
import math
import os
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "learned.json")
KINDS = ("us",)        # sensors that measure real centimetres; the infrared's are only roughly linear
NEAR_CM, FAR_CM = 15.0, 140.0  # readings outside this aren't trusted for it
STRAIGHT_DEG = 1.5     # turning more than this in one status line ends a stretch
RUN_CM = 20.0          # a stretch must see the distance change at least this much ...
RUN_POINTS = 5         # ... over at least this many readings ...
R2_MIN = 0.95          # ... lying this close to a straight line
USE_RUNS, USE_CM = 3, 60.0  # a floor's value is used once it has this many stretches and this much distance
PLAUSIBLE = (0.2, 5.0)  # a stretch this far off the setting (as a ratio) is something else, not the floor


def fit(points):
    """Least-squares line through (x, y) points: (slope, r squared), or None."""
    n = len(points)
    if n < 2:
        return None
    mx = sum(x for x, _ in points) / n
    my = sum(y for _, y in points) / n
    sxx = sum((x - mx) ** 2 for x, _ in points)
    syy = sum((y - my) ** 2 for _, y in points)
    sxy = sum((x - mx) * (y - my) for x, y in points)
    if sxx <= 0 or syy <= 0:
        return None
    return sxy / sxx, sxy * sxy / (sxx * syy)


class WheelLearner:
    def __init__(self, config=CONFIG, kinds=KINDS, clock=time.time):
        self.config, self.kinds, self.clock = config, kinds, clock
        self.floors = self._load()
        self.run = None      # the stretch being gathered: {"kind", "dir", "deg", "points"}
        self.last = None     # the last stretch's verdict, for the page

    def _load(self):
        if self.config is None:
            return {}
        try:
            with open(self.config, encoding="utf-8") as f:
                d = json.load(f).get("floors", {})
            return {k: v for k, v in d.items() if isinstance(v, dict) and v.get("cmPerDeg", 0) > 0}
        except (OSError, ValueError, AttributeError):
            return {}

    def _save(self):
        if self.config is None:
            return
        try:
            with open(self.config, "w", encoding="utf-8") as f:
                json.dump({"floors": self.floors}, f, indent=2)
        except OSError:
            pass

    def step(self, floor, readings, deg, turned_deg, slipping, set_cpd):
        """One status line. readings: {kind: cm or None}; deg: drive motor degrees turned since the
        last line (forward positive); turned_deg: how far the robot turned meanwhile; set_cpd: the
        cm per degree the settings say. Returns a stretch's verdict when one ends, else None."""
        kind = next((k for k in self.kinds if readings.get(k) is not None
                     and NEAR_CM <= readings[k] <= FAR_CM), None)
        if deg == 0 and not slipping and abs(turned_deg) < STRAIGHT_DEG:
            return None  # standing still: the stretch goes on when it moves again
        ok = kind is not None and abs(turned_deg) < STRAIGHT_DEG and not slipping
        way = 1 if deg > 0 else -1
        out = None
        if self.run and (not ok or way != self.run["dir"] or kind != self.run["kind"]):
            out = self._finish(floor, set_cpd)
        if ok:
            if self.run is None:
                self.run = {"kind": kind, "dir": way, "deg": 0.0, "points": [(0.0, readings[kind])]}
            self.run["deg"] += deg
            self.run["points"].append((self.run["deg"], readings[kind]))
        return out

    def _finish(self, floor, set_cpd):
        run, self.run = self.run, None
        pts = run["points"]
        ds = [d for _, d in pts]
        seen = max(ds) - min(ds)
        if len(pts) < RUN_POINTS or seen < RUN_CM:
            return None  # too short to tell anything: not worth a verdict
        f = fit(pts)
        if f is None:
            return None
        slope, r2 = f
        cpd = -slope  # forward degrees bring what's ahead closer
        if r2 < R2_MIN:
            self.last = {"ok": False, "why": "the readings didn't fall on a line", "r2": round(r2, 3)}
            return self.last
        lo, hi = PLAUSIBLE
        if cpd <= 0 or not lo <= cpd / set_cpd <= hi:
            self.last = {"ok": False, "why": "it didn't add up (something moving?)", "cmPerDeg": round(cpd, 4)}
            return self.last
        fl = self.floors.setdefault(floor, {"cmPerDeg": cpd, "runs": 0, "cm": 0.0})
        total = fl["cm"] + seen
        fl["cmPerDeg"] = (fl["cmPerDeg"] * fl["cm"] + cpd * seen) / total  # longer stretches count for more
        fl["runs"] += 1
        fl["cm"] = round(total, 1)
        fl["at"] = round(self.clock())
        self._save()
        self.last = {"ok": True, "floor": floor, "cmPerDeg": round(cpd, 4), "cm": round(seen, 1)}
        return self.last

    def cm_per_deg(self, floor):
        """What this floor has taught it, once it's sure enough, else None."""
        fl = self.floors.get(floor)
        if fl and fl["runs"] >= USE_RUNS and fl["cm"] >= USE_CM:
            return fl["cmPerDeg"]
        return None

    def forget(self, floor=None):
        if floor is None:
            self.floors = {}
        else:
            self.floors.pop(floor, None)
        self.run = None
        self._save()

    def snapshot(self):
        return {"floors": json.loads(json.dumps(self.floors)), "last": self.last,
                "need": {"runs": USE_RUNS, "cm": USE_CM}}


def gear_for(cpd, wheel_mm):
    """The gearing setting (motor turns per wheel turn) that gives this many cm per motor degree."""
    return math.pi * wheel_mm / 10 / 360 / cpd
