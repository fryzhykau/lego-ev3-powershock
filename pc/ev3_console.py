"""PowerShock Console: a local web app for finding, connecting to and driving the EV3.

    python pc\\ev3_console.py            then open http://127.0.0.1:8765

Python standard library only. The browser reads the DualShock 4 through the
Gamepad API, so pygame isn't needed here. The server keeps one TCP connection
to DS4Receiver on the brick (port 5000) and streams per-port commands ("P ...") at 50 Hz.
"""

import concurrent.futures
import ipaddress
import json
import math
import os
import socket
import struct
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import camera  # noqa: E402
import vision  # noqa: E402
import floor  # noqa: E402
import calibrate  # noqa: E402
import copy  # noqa: E402
import ds4_hid  # noqa: E402
import ev3_brick  # noqa: E402
import mapping  # noqa: E402
import version  # noqa: E402
import worldmap  # noqa: E402
import brake  # noqa: E402
import autopilot  # noqa: E402
import recorder  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
UI_FILE = os.path.join(HERE, "console", "index.html")
CAM_FILE = os.path.join(HERE, "console", "camera.html")
HTTP_PORT = int(os.environ.get("POWERSHOCK_PORT", "8765"))
EV3_PORT = 5000
RATE_HZ = 50
INPUT_STALE_S = 0.3  # the page must keep renewing permission to move
FIT_SETTLE_S = 1.5   # the motors plugged in stay the same this long before the controls move to them
FIT_IDLE_S = 2.0     # ... and nobody has driven for this long: a job never moves while someone drives
# The brick sends status 4 times a second. On weak WiFi a second or two of silence is common and
# the link recovers by itself, so silence first pauses the motors and only a long one drops the link.
QUIET_S = 0.6   # no status for this long: the link is stalling; stop the motors and send nothing new
LOST_S = 3.0    # no status for this long: the link is gone; drop it (Motors off) and connect again
RETRY_S = 1.0   # between connection attempts; the first one after a drop goes at once
# The brick counts the steering's centre from where it pointed when the program started. A program that
# restarts takes longer than this to answer again (Java alone needs 10-30 s), so a link down this long
# may mean a restart, and the steering is centred again the next time Motors comes on.
RESTART_GAP_S = 15.0
LEJOS_PAN_IP = "10.0.1.1"
PORT_CHECK_EVERY_S = 60


def clamp100(v):
    return max(-100, min(100, int(v)))


SPIN_DPS_PER_VOLT = 100.0  # leJOS's top speed for a motor: 100°/s per volt of battery
SPIN_MIN_S, SPIN_MAX_S = 0.1, 1.0  # readings closer together are a burst; further apart, too old to trust
SPIN_FRESH_S = 0.6  # free roll trusts a measured speed this long, then drives as if it were off


def spin(since, last, t, now):
    """How fast each motor really turns, in % of top speed: {port: pct}. From how far its tacho moved
    between status lines, not the speed the brick reports, which comes from its speed control and
    may not follow a motor that rolls freely. since: {port: (tacho, at)}, updated here."""
    volts = (t.get("battery") or {}).get("volts") or 8.0
    top = max(1.0, volts * SPIN_DPS_PER_VOLT)
    out = {}
    for p, m in (t.get("motors") or {}).items():
        if not isinstance(m.get("tacho"), (int, float)):
            continue
        prev = since.get(p)
        if prev and now - prev[1] < SPIN_MIN_S:
            if p in last:
                out[p] = last[p]
            continue
        since[p] = (m["tacho"], now)
        if prev and now - prev[1] <= SPIN_MAX_S:
            out[p] = max(-150.0, min(150.0, (m["tacho"] - prev[0]) / (now - prev[1]) / top * 100))
    return out


class Link:
    """The TCP connection to the brick plus the 50 Hz sender thread."""

    def __init__(self, practice=False):
        self.lock = threading.Lock()
        self.sock = None
        self.host = None
        self.want = False  # user asked to be connected; reconnect if dropped
        self.error = None
        self.connected_at = None
        self.connect_ms = None
        self.local_ip = None
        self.send_lock = threading.Lock()  # driving lines and test lines must not interleave
        self.open_lock = threading.Lock()  # one connection attempt at a time
        self.stopping = False
        self.telemetry = None  # live battery + ports streamed back by the receiver
        self.telemetry_at = 0.0
        self.port_check = ev3_brick.PortCheck()  # a motor in a sensor port, or the other way round
        self.fit_seen, self.fit_since = None, 0.0  # motors plugged in, and since when
        self.kinds_fitted = None  # the set of motors whose kinds the controls were last fitted to
        self.fitted = None  # the last time the controls moved to fit the motors: {"at", "text"}
        self.on_fit = None  # saves a fitted mapping; only the console's own link does
        self.on_lost = None  # told when the link drops, so the brick's details are checked again at once
        self.brick_version = None  # from the receiver's "V <version>" line; None for versions before 0.7.0
        self.spin = {}       # how fast each motor really turns, % of top speed, from its tacho (free roll)
        self.spin_from = {}  # {port: (tacho, at)}: the reading that speed is measured from
        self.world = worldmap.WorldMap(None) if practice else worldmap.WorldMap()
        # Controls mapping: the page sends raw controller input; the mapping turns it into
        # per-port commands here, 50 times a second, with smoothing.
        self.mapper = mapping.Mapper(mapping.default() if practice else mapping.load())
        self.practice = practice
        self.brake = brake.Brake()  # slows and stops for obstacles, after the mapping
        self.inp = None
        self.inp_at = 0.0
        self.epoch = 0  # changes on Stop, re-arm and disconnect
        self.armed = False
        self.stop_why = None  # why the motors last went off, for the page: it may not have asked
        self.stop_auto = False  # they went off by themselves (a stall or a dropped link), not by anyone's choice
        self.out = {}
        self.sent = 0
        self.rate = 0.0
        self.holding = False   # the brick has gone quiet (QUIET_S): motors paused until it answers again
        self.holds = 0         # how often that happened on this connection
        self.drops = 0         # links dropped while wanted, since the console started
        self.lost_at = None    # when the link dropped while still wanted
        self.find_at = 0.0     # when the brick was last looked for at a new address
        self.moved = None      # {"from", "to"}: the brick came back at a new address
        self.cal = calibrate.Calibration(None) if practice else calibrate.Calibration()
        self.turn_job = None   # the turning-circle drive while it runs
        self.cal_port = None   # the steering port while its end stops are found: the controls leave it alone
        self.auto = autopilot.Autopilot()  # self-driving, while its button is held
        self.auto_info = {"state": "off", "note": "", "held": False}
        self.auto_test = None  # the page's Test drive while it runs: {"epoch", "until", "travel0", "turns", ...}
        self.auto_last = ""    # how the last Test drive went
        self.check = None      # the drive check (forward and back) while it runs, and the Motors-on it's for
        self.check_epoch = None
        self.check_res = None  # (epoch, result) of the last drive check
        self.rec = None        # drive recordings (recorder.Recorder): only the real brick's, set up by main()
        self.steer_found = None  # the Motors-on (epoch) in which the steering's end stops were last found
        self.steer_tried = None  # ... and in which that was last tried
        self.need_centre = True  # the steering's centre may be wherever it pointed when the program started
        self.down_since = None   # when the link last dropped, to tell a WiFi glitch from a restarted program
        threading.Thread(target=self._run, daemon=True).start()

    def _direct(self):
        """The controller drives the brick itself (powershock-bt.jar): this link only watches. Call with the lock held."""
        return bool(self.sock and (self.telemetry or {}).get("direct") and time.monotonic() - self.telemetry_at < 2.0)

    def arm(self, epoch):
        with self.lock:
            if self._direct():
                return {"ok": False, "error": "The controller drives the brick directly. Press Back to the laptop on the Controller page to drive from here."}
            if self.sock is None or self.stopping or self.armed or epoch != self.epoch:
                return {"ok": False, "error": "Motors could not be switched on. Check the link and try again."}
            self.epoch += 1
            self.armed = True
            self.stop_why = None
            self.stop_auto = False
            self.inp_at = time.monotonic()
            epoch = self.epoch
            # Centre the steering by itself only once it has been calibrated by hand: that run showed
            # the steering has end stops to feel for.
            centre = self.need_centre and bool(self.cal.data.get("steer")) and not self.cal_port and not self.turn_job
        self._rec_start(epoch)
        if centre:
            self.calibrate_steer(epoch, auto=True)
        return {"ok": True, "epoch": epoch}

    def _rec_start(self, epoch):
        """Motors on: a new drive recording, if they're kept. Call without our lock."""
        if not self.rec:
            return
        robot = dict(self.world.robot)  # the world's lock isn't needed for a copy of a dict it replaces whole
        with self.lock:
            if not self.armed or epoch != self.epoch:
                return
            m = copy.deepcopy(self.mapper.mapping)
            brick_version = self.brick_version
            cal = {k: copy.deepcopy(self.cal.data.get(k)) for k in ("steer", "turn")}
        auto = autopilot.settings(m.get("auto"))
        if auto["record"]:
            self.rec.start({"version": version.__version__, "brickVersion": brick_version, "floor": auto["floor"],
                            "controls": m, "robot": robot, "calibration": cal})

    def _rec_tick(self, t):
        """One status line from the brick, with what it was told and what the map and self-driving
        made of it. Call without our lock (it takes the world's, then ours)."""
        if not self.rec or not self.rec.name:
            return
        x, y = self.world.position()
        th, _ = self.world.heading()
        eye, _ = self.world.eye_now()
        with self.lock:
            inp, out = self.inp or {}, dict(self.out)
            line = {"kind": "tick",
                    "in": {k: inp.get(k) for k in ("lx", "ly", "rx", "ry", "l2", "r2", "hand", "auto")},
                    "out": out, "motors": t.get("motors"), "sensors": t.get("sensors"), "quiet": t.get("quiet"),
                    "battery": t.get("battery"), "wifi": t.get("wifi"), "holding": self.holding,
                    "map": {"x": round(x, 1), "y": round(y, 1), "th": round(math.degrees(th), 1),
                            "speed": round(self.world.speed, 1), "travel": round(self.world.travel, 1),
                            "slipping": self.world.slipping, "gear": round(self.world.gear_used, 3)},
                    "eye": eye and {k: eye.get(k) for k in ("dist", "hit", "kind")},
                    "brake": dict(self.brake.state),
                    "auto": {"state": self.auto_info.get("state"), "note": self.auto_info.get("note"),
                             "test": self.auto_test["kind"] if self.auto_test else None}}
        self.rec.line(line)

    def set_input(self, inp, epoch):
        with self.lock:
            if not self.armed or epoch != self.epoch:
                return False
            self.inp, self.inp_at = inp, time.monotonic()
            return True

    def _disarm(self):
        """Invalidate motion and cancel calibration while holding the state lock."""
        self.epoch += 1
        self.armed = False
        self.inp = None
        self.mapper.step(None, 0, stop=True)
        self.out = dict.fromkeys(mapping.PORTS)
        self.cal.abort.set()
        if self.auto_test:
            self._end_test("Test stopped: the motors went off.")
        if self.rec:
            self.rec.stop(self.stop_why or "Motors off")
        if self.turn_job:
            self.turn_job = None
            self.cal.set_job(what="turn", state="stopped", note="Stopped.")

    def _lost(self, err):
        """The link dropped (call with the lock held): forget the input, so nothing drives on reconnect."""
        if self.sock is not None and self.want:
            self.drops += 1
        if self.sock is not None:
            self.down_since = time.monotonic()
        if self.armed:
            self.stop_why = "the link to the brick dropped" if self.want else "the console disconnected from the brick"
            self.stop_auto = bool(self.want)
        self.sock, self.error = None, err
        self.holding = False
        self._disarm()
        self.stopping = False
        if self.on_lost:
            self.on_lost()

    def stop(self, epoch=None, why="Stop pressed", auto=False):
        """auto: nobody chose this stop (the page went quiet), so the page may switch the motors back on."""
        with self.lock:
            if epoch is not None and (not self.armed or epoch != self.epoch):
                return None
            if self.armed:
                self.stop_why, self.stop_auto = why, auto
            self._disarm()
            self.stopping = True
            s, epoch = self.sock, self.epoch
        # Replace even a pending position command before asking the brick to stop its tests.
        if s:
            self._send(s, epoch, mapping.line(dict.fromkeys(mapping.PORTS)) + "\nM * stop 0 50")
        with self.lock:
            if epoch == self.epoch:
                self.stopping = False
        return epoch

    def set_mapping(self, m):
        with self.lock:
            self.mapper.set_mapping(m)

    def save_mapping(self, m):
        if not self.practice:
            mapping.save(m)
        self.set_mapping(m)

    def connect(self, host):
        self.disconnect()
        with self.lock:
            self.host, self.want, self.error = host, True, None
        return self._open()

    def _open(self, blocking=True):
        if not self.open_lock.acquire(blocking):
            return False  # another attempt is under way
        try:
            return self._open_locked()
        finally:
            self.open_lock.release()

    def _open_locked(self):
        with self.lock:
            host, want, have = self.host, self.want, self.sock
        if have is not None or not want:
            return have is not None
        t0 = time.monotonic()
        try:
            s = socket.create_connection((host, EV3_PORT), timeout=3)
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            # a small send buffer: if WiFi stalls, old commands don't pile up and arrive in a burst later
            s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 2048)
            s.settimeout(1)
        except OSError as e:
            with self.lock:
                self.error = f"{host}:{EV3_PORT} not reachable: {e.strerror or e}"
            return False
        with self.lock:
            if self.sock is not None or not self.want or self.host != host:
                s.close()  # someone else connected (or the user changed their mind) meanwhile
                return self.sock is not None
            self.sock = s
            if self.down_since is not None and time.monotonic() - self.down_since >= RESTART_GAP_S:
                self.need_centre = True
            self.holding, self.holds = False, 0
            self.brick_version = None
            self.telemetry = None
            self.world.relink()  # motor angles restart from 0 with a new connection
            self.telemetry_at = time.monotonic()  # grace period for the first status line
            self.connected_at = time.time()
            self.connect_ms = round((time.monotonic() - t0) * 1000, 1)
            self.local_ip = s.getsockname()[0]
            self.error = None
        threading.Thread(target=self._read, args=(s,), daemon=True).start()
        return True

    # ---------- car calibration (pc/calibrate.py) ----------
    def tacho(self, port):
        with self.lock:
            t = self.telemetry if self.sock and time.monotonic() - self.telemetry_at < 1.5 else None
        m = ((t or {}).get("motors") or {}).get(port)
        return m["tacho"] if m else None

    def reading(self, port):
        """The motor's latest angle and when it arrived (time.monotonic()), or None."""
        with self.lock:
            t, at = (self.telemetry, self.telemetry_at) if self.sock else (None, 0.0)
        m = ((t or {}).get("motors") or {}).get(port)
        return (m["tacho"], at) if m else None

    def calibrate_steer(self, epoch, auto=False):
        """Feels for the steering's end stops, sets centre, and fits the steering range inside them.
        auto: Motors on came on with the centre unknown (the brick program started since it was set),
        or self-driving is about to start."""
        with self.lock:
            return self._calibrate_steer(epoch, auto)

    def _calibrate_steer(self, epoch, auto):
        """Lock held."""
        if not self.armed or epoch != self.epoch:
            return {"ok": False, "error": "Turn motors on first."}
        if self.cal_port or self.turn_job:
            return {"ok": False, "error": "A calibration is already running."}
        ports = self.mapper.mapping["ports"]
        port = next((p for p in mapping.PORTS if ports[p]["mode"] == "position"), None)
        if port is None:
            return {"ok": False, "error": "No steering: set a port to Steering (angle) on the Driving page first."}
        self.cal_port = port
        self.steer_tried = epoch
        self.cal.abort.clear()
        self.cal.set_job(what="steer", state="running", auto=auto,
                         note="Centring the steering: the car drives once it's done…" if auto else "Starting…")

        def work():
            try:
                r = self.cal.find_steer(port, lambda line: self.send_line(line, epoch), lambda: self.reading(port),
                                        auto=auto)
                with self.lock:
                    if self.cal.abort.is_set():
                        raise RuntimeError("Stopped.")
                    m2 = copy.deepcopy(self.mapper.mapping)
                    self.need_centre = False
                    self.steer_found = epoch
                if m2["ports"][port]["mode"] == "position":
                    m2["ports"][port]["range"] = r["range"]
                    m2["name"] = "custom"
                    m2 = mapping.validate(m2)
                    self.save_mapping(m2)
                if self.rec:
                    self.rec.event("steering", ok=True, **r)
                self.cal.set_job(what="steer", state="done", auto=auto,
                                 note=f"The steering turns {r['eachWay']}° each way. Centre is set"
                                      + (f" (within {abs(r['off']):.0f}°: it wouldn't turn closer)"
                                         if abs(r.get("off", 0)) > calibrate.CENTRE_DEG else "")
                                      + f", and the steering now turns up to {r['range']}°, {calibrate.MARGIN}° short of the stops.")
            except (RuntimeError, OSError) as e:
                if self.rec:
                    self.rec.event("steering", ok=False, note=str(e))
                self.cal.set_job(what="steer", state="stopped" if self.cal.abort.is_set() else "failed", auto=auto,
                                 note=str(e))
            finally:
                with self.lock:
                    self.cal_port = None
        threading.Thread(target=work, name="calibrate-steer", daemon=True).start()
        return {"ok": True}

    def _steer_first(self, lay, now):
        """Self-driving starts by finding the steering's end stops and centring it, once each time
        Motors comes on, so it knows where straight is and how far it can turn. Lock held. Returns
        None when the car may drive, else (state, note) to show while it can't."""
        if self.cal_port:  # whoever started it, the car doesn't drive while the steering searches
            return "centring", "Finding the steering's end stops and centring it first."
        if not lay or lay["type"] != "car" or not lay["steer"] or self.steer_found == self.epoch:
            return None
        if self.steer_tried == self.epoch:
            job = self.cal.job or {}
            return "unable", (f"The steering wasn't centred: {job.get('note') or 'it stopped'} "
                              "Turn Motors off and on to try again, or check the steering.")
        r = self._calibrate_steer(self.epoch, True)
        if not r["ok"]:
            self.steer_tried = self.epoch
            self.cal.set_job(what="steer", state="failed", auto=True, note=r["error"])
            return "unable", r["error"]
        return "centring", "Finding the steering's end stops and centring it first."

    def turn(self, action, side=None, epoch=None):
        """The turning circle: start (side left or right), keep (the page is still there), done, cancel."""
        now = time.monotonic()
        with self.lock:
            m, connected = self.mapper.mapping, self.sock is not None
            armed = self.armed and epoch == self.epoch and self.inp is not None and now - self.inp_at < INPUT_STALE_S
        lay = worldmap.layout(m)
        if action == "start":
            if side not in ("left", "right"):
                return {"ok": False, "error": "Left or right?"}
            if not connected:
                return {"ok": False, "error": "Connect to the brick first."}
            if not lay or lay["type"] != "car" or not lay["steer"]:
                return {"ok": False, "error": "This needs a car: drive motors and a steering motor, set on the Driving page."}
            if not armed:
                return {"ok": False, "error": "Switch Motors on first: the car will drive a slow circle."}
            sp, ssign = lay["steer"]
            c = m["ports"][sp] if m["ports"][sp]["mode"] == "position" else m["ports"][m["ports"][sp]["leader"]]
            lock = c["range"]
            travel = self.world.travelled()
            with self.lock:
                if not self.armed or epoch != self.epoch:
                    return {"ok": False, "error": "Turn motors on first."}
                if self.cal_port or self.turn_job:
                    return {"ok": False, "error": "A calibration is already running."}
                self.turn_job = {"side": side, "start": now, "keep": now, "travel0": travel,
                                 "steer": (sp, int(round((1 if side == "right" else -1) * lock * ssign)), int(c["speed"])),
                                 "drive": {p: int(calibrate.TURN_SPEED * sg) for p, sg in lay["drive"].items()},
                                 "lock": lock}
                self.cal.set_job(what="turn", state="running", side=side,
                                 note="Driving a slow circle at full lock. Press Back where it started when it gets there.")
            return {"ok": True}
        if action == "keep":
            with self.lock:
                running = bool(self.turn_job and self.armed and epoch == self.epoch)
                if running:
                    self.turn_job["keep"] = now
            return {"ok": True, "running": running}
        if action == "done":
            with self.lock:
                tj = self.turn_job
                if not tj or not self.armed or epoch != self.epoch:
                    return {"ok": False, "error": "The circle isn't running."}
                self.turn_job = None
            travelled = self.world.travelled() - tj["travel0"]
            try:
                r = self.cal.turn_result(tj["side"], travelled, tj["lock"], self.world.robot["base"] / 10)
            except RuntimeError as e:
                self.cal.set_job(what="turn", state="failed", side=tj["side"], note=str(e))
                return {"ok": False, "error": str(e)}
            ratio = self.cal.steer_ratio()
            if ratio:
                self.world.set_robot(dict(self.world.robot, steerRatio=ratio))  # the map turns as the car really does
            self.cal.set_job(what="turn", state="done", side=tj["side"],
                             note=f"Turning {tj['side']}: a circle {r['across']:.0f} cm across, the front wheels at {r['wheel']:.0f}°. "
                                  f"The map's steering ratio is now {ratio}.")
            return {"ok": True, "result": r}
        return {"ok": False, "error": "unknown action"}

    def _find(self):
        with self.lock:
            host = self.host
        if not host or not moves(host):
            return
        found = [h for h in find_receivers(local_subnets()) if h != host]
        if len(found) != 1:
            return  # none, or more than one brick: don't guess
        with self.lock:
            if self.sock is None and self.want and self.host == host:
                self.host, self.moved = found[0], {"from": host, "to": found[0]}
        self._open(blocking=False)

    def _read(self, s):
        """Reads what the brick sends back: "V <version>" once, then "T <battery> <ports>" 4 per second."""
        buf = b""
        while True:
            with self.lock:
                if self.sock is not s:
                    return
            try:
                data = s.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if not data:
                break
            buf += data
            *lines, buf = buf.split(b"\n")
            for line in lines:
                text = line.decode("ascii", "replace")
                if text.startswith("V "):
                    v = text[2:].strip()[:32]
                    with self.lock:
                        if self.sock is s:
                            self.brick_version = v
                    continue
                t = ev3_brick.parse_telemetry(text)
                if t:
                    with self.lock:
                        if self.sock is not s:
                            return
                        t["wrong"] = self.port_check.update(t["ports"], time.monotonic())
                        self.telemetry, self.telemetry_at = t, time.monotonic()
                        self.spin = spin(self.spin_from, self.spin, t, self.telemetry_at)
                        m = self.mapper.mapping
                    self.world.feed(t, m)
                    self._rec_tick(t)
                    self._fit(t, time.monotonic())
        with self.lock:
            if self.sock is not s:
                return
            self._lost("the brick disconnected")
        _abort(s)

    def _fit(self, t, now):
        """Moves the controls onto the motors that are plugged in, when they don't fit (mapping.fit)."""
        motors = {p: "medium" if "Medium" in d.get("label", "") else "large"
                  for p, d in t["ports"].items() if not p.startswith("S") and d.get("kind") == "motor"}
        with self.lock:
            if motors != self.fit_seen:
                self.fit_seen, self.fit_since = motors, now
                return
            if now - self.fit_since < FIT_SETTLE_S or (self.inp is not None and now - self.inp_at < FIT_IDLE_S):
                return
            if (self.telemetry or {}).get("direct"):
                return  # the brick drives with the controls it was given: changing ours wouldn't reach it
            # The kind of each motor counts once per newly plugged-in set (a rebuilt robot: the medium
            # motor steers, the large ones drive); after that, a choice made by hand is left alone.
            kinds, self.kinds_fitted = motors != self.kinds_fitted, motors
            m = mapping.fit(self.mapper.mapping, motors, kinds=kinds)
            if m is None:
                return
            self.mapper.set_mapping(m)
            self.fitted = {"at": time.time(), "text": mapping.describe(m)}
            save = self.on_fit
        if save:
            try:
                save(m)
            except OSError:
                pass

    def disconnect(self):
        with self.lock:
            self.want = False
            s = self.sock
            self._lost(None)
        if s:
            _abort(s)  # discard queued drive commands and let the brick's link-loss stop take over

    def send_line(self, line, epoch):
        """Send a motor test or calibration command for the current arm session."""
        with self.lock:
            if not self.armed or epoch != self.epoch:
                return False
            s = self.sock
        return self._send(s, epoch, line)

    def _send(self, s, epoch, line):
        """Check again after taking the send lock: Stop may have invalidated the queued line."""
        try:
            with self.send_lock:
                with self.lock:
                    if self.sock is not s or epoch != self.epoch:
                        return False
                s.sendall((line + "\n").encode("ascii"))
            return True
        except OSError as e:
            with self.lock:
                if self.sock is s:
                    self._lost(f"connection lost: {e.strerror or e}")
            _abort(s)
            return False

    def status(self):
        with self.lock:
            return {
                "connected": self.sock is not None,
                "host": self.host,
                "want": self.want,
                "error": self.error,
                "connectMs": self.connect_ms,
                "localIp": self.local_ip if self.sock else None,
                "brickVersion": self.brick_version if self.sock else None,
                "moved": self.moved,
                "epoch": self.epoch,
                "armed": self.armed,
                "stopWhy": self.stop_why,
                "stopAuto": self.stop_auto,
                "practice": self.practice,
                "telemetry": self.telemetry if self.sock and time.monotonic() - self.telemetry_at < 2.0 else None,
                # per port: ["s", pct] or ["p", deg, speed] or null
                "sending": {p: (list(v) if v else None) for p, v in self.out.items()},
                "mapping": self.mapper.mapping,
                "fitted": self.fitted,
                "brake": dict(self.brake.state, on=self.mapper.mapping.get("brake", {}).get("on", True),
                              decisions=self.brake.decisions(time.monotonic())),
                "rate": round(self.rate),
                "sent": self.sent,
                "holding": self.holding and self.sock is not None,
                "direct": (self.telemetry or {}).get("direct") if self._direct() else None,
                "directErr": (self.telemetry or {}).get("directErr") if self._direct() else None,
                "holds": self.holds,
                "drops": self.drops,
                "recording": self.rec.status() if self.rec else None,
                "auto": dict(self.auto_info, last=self.auto_last,
                             check=self.check_res[1]["note"] if self.check_res and self.check_res[0] == self.epoch else None,
                             test=round(max(0.0, self.auto_test["until"] - time.monotonic()), 1) if self.auto_test else None,
                             testKind=self.auto_test["kind"] if self.auto_test else None),
            }

    def test_drive(self, epoch, action="start", kind="roam"):
        """The page's tests: self-driving without holding its button, slower than usual, stopping by
        itself (autopilot.TESTS). Test 1 ("home") drives at least HOME_OUT_CM, then back to where it
        started; Test 2 ("roam") roams. Like the button, they only drive while Motors is on and the
        page keeps sending (so with the page in front); Stop or a pushed stick ends them."""
        eye, robot = self.world.eye_now()  # the world's lock, before ours
        travel = self.world.travelled()
        _, gyro = self.world.heading()
        with self.lock:
            if action == "end":
                if self.auto_test:
                    self._end_test("Test stopped.")
                return {"ok": True}
            if self._direct():
                return {"ok": False, "error": "The controller drives the brick directly. Press Back to the laptop on the Controller page first."}
            if not self.armed or epoch != self.epoch:
                return {"ok": False, "error": "Turn Motors on first."}
            if self.turn_job:  # a steering search is fine: the test waits for it
                return {"ok": False, "error": "Wait for the turning circle to finish."}
            m = self.mapper.mapping
            why = autopilot.ready(m, worldmap.layout(m), eye["kind"] if eye else None,
                                  brake.facing(robot.get("eyeAngle", 0)))
            if why:
                return {"ok": False, "error": why}
            lay = worldmap.layout(m)
            if kind == "home" and not (gyro or lay["type"] == "tank" or self.cal.steer_ratio() is not None):
                return {"ok": False, "error": "To find its way back, Test 1 needs to know which way the car faces: "
                                              "plug in the gyro, or measure the turning circle under Car calibration."}
            if kind in autopilot.MANOEUVRES and not gyro:
                return {"ok": False, "error": f"Test {3 if kind == 'circle' else 4} counts its turning with the gyro: "
                                              "plug one in (port 1 or 2) first."}
            lock = None
            if lay["type"] == "car" and lay["steer"]:
                c = m["ports"][lay["steer"][0]]
                lock = (c if c["mode"] == "position" else m["ports"][c["leader"]])["range"]
            seconds = autopilot.TESTS[kind]
            self.auto.reset()
            self.auto_test = {"epoch": epoch, "until": time.monotonic() + seconds, "seconds": seconds, "kind": kind, "lock": lock,
                              "travel0": travel, "turns": 0, "backs": 0, "boxed": 0, "prev": None}
            self.auto_last = ""
            if self.rec:
                self.rec.event("test-start", test=kind)
        return {"ok": True, "seconds": seconds}

    def _end_test(self, why):
        """Lock held."""
        self.auto_last = autopilot.test_summary(why, self.auto_test)
        if self.rec:
            self.rec.event("test-end", test=self.auto_test["kind"], summary=self.auto_last)
        self.auto_test = None
        self.auto.reset()

    def _auto_see(self, eye, robot, now):
        """What the autopilot goes by, from the map. Takes the world's lock: call without ours."""
        th, gyro = self.world.heading()
        left, right = self.world.clearance()
        behind = self.world.behind()
        x, y = self.world.position()
        felt = self.world.ahead_felt()
        tank = (self.world.lay or {}).get("type") == "tank"
        # a car's heading comes from its steering angle, which is only right once the turning circle is measured
        trust = gyro or tank or self.cal.steer_ratio() is not None
        return {"dist": eye["dist"] if eye else None, "hit": bool(eye and eye["hit"]),
                "fresh": bool(eye) and now - eye["at"] <= brake.STALE, "heading": th if trust else None,
                "travel": self.world.travelled(), "speed": self.world.speed, "tank": tank,
                "clear_left": left, "clear_right": right, "behind": behind,
                "at": eye["at"] if eye else float("-inf"), "gyro": gyro, "x": x, "y": y,
                "felt": felt, "slipping": self.world.slipping}

    def _drive_check(self, inp, m, see, now, test):
        """After the steering, before self-driving: a little forward and back, to check with the range
        sensor that forward is forward (autopilot.DriveCheck), once each time Motors comes on. Lock held.
        Returns the input to use while it runs or after it failed, or None once the car may drive."""
        cr = self.check_res
        if cr and cr[0] == self.epoch:
            if cr[1]["ok"]:
                return None
            self.auto.reset()
            if test:
                self._end_test(f"Test stopped: {cr[1]['note']}")
            self.auto_info = {"state": "unable", "note": cr[1]["note"] + " Then turn Motors off and on to check again.",
                              "held": True}
            return inp
        if self.check is None or self.check_epoch != self.epoch:
            self.check, self.check_epoch = autopilot.DriveCheck(), self.epoch
        thr, steer, res = self.check.step(now, see)
        if res is None:
            self.auto.reset()
            if test:
                test["until"] = now + test["seconds"]  # the 10 s start once the checks are done
            self.auto_info = {"state": "checking", "note": self.check.note, "held": True}
            return autopilot.as_input(inp, m, thr, steer)
        self.check = None
        self.check_res = (self.epoch, res)
        if self.rec:
            self.rec.event("drive-check", **res)
        if test and res["ok"]:
            test["travel0"], test["check"] = see["travel"], res["note"]  # count the drive from here
        return None if res["ok"] else self._drive_check(inp, m, see, now, test)

    def _manoeuvre(self, inp, m, see, now, test, lay):
        """Tests 3 and 4: a set manoeuvre (autopilot.Circle, autopilot.UTurn) in place of roaming. Lock held."""
        man = test.get("man")
        if man is None:
            left, right = see.get("clear_left") or 0, see.get("clear_right") or 0
            man = test["man"] = autopilot.Circle() if test["kind"] == "circle" else autopilot.UTurn(-1 if left > right else 1)
        thr, steer, res = man.step(now, see, brake.settings(m.get("brake")))
        if res is None:
            self.auto.reset()
            self.auto_info = {"state": man.state, "note": man.note, "held": True}
            return autopilot.as_input(inp, m, thr, steer)
        note = res["note"]
        circles = res.get("circles") or {}
        if test["kind"] == "circle" and circles and test["lock"] and lay and lay["type"] == "car":
            base = self.world.robot["base"] / 10
            said = []
            for side, cm in circles.items():
                across = cm / math.pi
                said.append(f"to the {side} {across:.0f} cm across, the front wheels at "
                            f"{calibrate.wheel_angle(across, base):.0f}°")
            note += " Turning circles: " + "; ".join(said) + ". The steering ratio is set from them."
            threading.Thread(target=self._keep_circles, args=(circles, test["lock"], base), daemon=True).start()
        if self.rec:
            self.rec.event("manoeuvre", test=test["kind"], **{k: v for k, v in res.items() if k != "note"})
        self._end_test(note)
        self.auto_info = {"state": "ready", "note": "", "held": False}
        return inp

    def _keep_circles(self, circles, lock, base):
        """Saves Test 3's turning circles, and the steering ratio they give, for the map. Its own
        thread: the calibration file is written, and the world's lock is taken (never inside ours)."""
        for side, cm in circles.items():
            try:
                self.cal.turn_result(side, cm, lock, base)
            except RuntimeError:
                pass
        ratio = self.cal.steer_ratio()
        if ratio:
            self.world.set_robot(dict(self.world.robot, steerRatio=ratio))

    def _homing(self, test, see):
        """Test 1: out at least HOME_OUT_CM from where the driving began, then back there, steering
        by the map. Lock held. Returns what the autopilot should go by, or None once it's back."""
        x, y = see["x"], see["y"]
        if "start" not in test:  # the checks are done: it drives from here, so here is home
            test["start"], test["phase"], test["travel0"] = (x, y), "out", see["travel"]
        sx, sy = test["start"]
        away = math.hypot(sx - x, sy - y)
        test["away"] = away
        if test["phase"] == "out":
            if see["travel"] - test["travel0"] < autopilot.HOME_OUT_CM:
                return see
            test["phase"], test["closest"] = "home", away
            test["out"] = see["travel"] - test["travel0"]
        test["closest"] = min(test["closest"], away)
        if away <= autopilot.HOME_ARRIVE_CM or (test["closest"] < autopilot.HOME_NEAR_CM
                                                 and away > test["closest"] + autopilot.HOME_PASSED_CM):
            near = min(away, test["closest"])
            early = " (it couldn't get 5 m out in time, so it came back early)" if test.get("early") else ""
            self._end_test(f"Test 1 finished: after {test['out'] / 100:.1f} m out{early}, it came back to {near:.0f} cm "
                           "from where it started, by the map. Measure where it really is to see how far the map is off.")
            return None
        if see.get("heading") is None:
            return see  # it can't tell which way the start is: roam on until the time is up
        err = math.atan2(sy - y, sx - x) - see["heading"]
        err = math.atan2(math.sin(err), math.cos(err))
        return dict(see, goal=(err, away))

    def _autopilot(self, inp, see, m, lay, eye, robot, now):
        """Self-driving (pc/autopilot.py): while the page says its button is held, the autopilot's
        throttle and steering stand in for the sticks, before the mapping and the brake. Lock held."""
        conf = autopilot.settings(m.get("auto"))
        test = self.auto_test
        if test:
            if not self.armed or test["epoch"] != self.epoch or inp is None or inp.get("stop"):
                self._end_test("Test stopped: the page stopped sending. Keep it in front while the test runs.")
            elif now >= test["until"] and test["kind"] == "home" and test.get("phase") == "out":
                # it can't get 5 m out in time (no room?): head back to where it set off all the same
                test["phase"], test["closest"], test["early"] = "home", test.get("away", 0.0), True
                test["out"] = test.get("travel", test["travel0"]) - test["travel0"]
                test["until"] = now + autopilot.HOME_EXTRA_S
            elif now >= test["until"]:
                self._end_test("Test 2 finished." if test["kind"] == "roam" else
                               f"Test 1 ran out of time {test.get('away', 0) / 100:.1f} m from where it started"
                               + (", on its way back." if test.get("phase") == "home" else ", still on its way out."))
            elif autopilot.taking_over(inp):
                self._end_test("Test stopped: you took over.")
            elif see is not None:
                test["travel"] = see["travel"]
        test = self.auto_test
        if test:  # chosen with the button, Off or not; slower than usual
            conf = dict(conf, mode="sensors", speed=min(conf["speed"], autopilot.TEST_SPEED))
        held = bool(inp and inp.get("auto")) or test is not None
        if not held or conf["mode"] == "off" or self.turn_job or self._direct():
            self.check = None  # let go mid-check: it starts again from the beginning
            if self.auto.since is not None:
                self.auto.reset()
            self.auto_info = {"state": "off" if conf["mode"] == "off" else "ready", "note": "", "held": held}
            return inp
        why = autopilot.ready(m, lay, eye["kind"] if eye else None, brake.facing(robot.get("eyeAngle", 0)))
        if why or see is None:
            self.auto.reset()
            self.auto_info = {"state": "unable" if why else "ready", "note": why or "", "held": True}
            return inp
        if autopilot.taking_over(inp):
            self.auto.reset()
            self.check = None
            self.auto_info = {"state": "you", "note": "You're driving. Let go of the sticks to hand back.", "held": True}
            return inp
        wait = self._steer_first(lay, now)
        if wait:
            self.auto.reset()
            if test and wait[0] == "unable":
                self._end_test(f"Test stopped: {wait[1]}")
            elif test:
                test["until"] = now + test["seconds"]  # the 10 s start once the steering is centred
            self.auto_info = {"state": wait[0], "note": wait[1], "held": True}
            return inp
        checking = self._drive_check(inp, m, see, now, test)
        if checking is not None:
            return checking
        test = self.auto_test  # a failed check ends the test
        if test and test["kind"] in autopilot.MANOEUVRES:
            return self._manoeuvre(inp, m, see, now, test, lay)
        if test and test["kind"] == "home":
            see = self._homing(test, see)
            if see is None:  # back: the test is over
                self.auto_info = {"state": "ready", "note": "", "held": False}
                return inp
        thr, steer = self.auto.step(now, see, conf, brake.settings(m.get("brake")))
        self.auto_info = {"state": self.auto.state, "note": self.auto.note, "held": True}
        if test and self.auto.state != test["prev"]:
            test["prev"] = self.auto.state
            for state, k in (("turn", "turns"), ("back", "backs"), ("boxed", "boxed")):
                test[k] += self.auto.state == state
        return autopilot.as_input(inp, m, thr, steer)

    def _run(self):
        period = 1.0 / RATE_HZ
        window_start, window_count = time.monotonic(), 0
        last_retry = 0.0
        last_t = time.monotonic()
        while True:
            t0 = time.monotonic()
            dt, last_t = t0 - last_t, t0
            eye, robot = self.world.eye_now()  # its own lock, taken before ours
            view = self.world.camera_now(t0)
            want_see = (self.inp or {}).get("auto") or self.auto_test
            see = self._auto_see(eye, robot, t0) if want_see else None  # the world's lock too
            with self.lock:
                s, want, epoch = self.sock, self.want, self.epoch
                expired = self.armed and t0 - self.inp_at >= INPUT_STALE_S
                inp = None if expired else self.inp
                m = self.mapper.mapping
                lay = worldmap.layout(m)
                inp = self._autopilot(inp, see, m, lay, eye, robot, t0)
                actual = self.spin if s is not None and t0 - self.telemetry_at < SPIN_FRESH_S else None
                res = self.mapper.step(inp, dt, stop=bool(inp and inp.get("stop")), actual=actual)
                if inp is None:
                    res = dict.fromkeys(mapping.PORTS)
                if self.cal_port:
                    # the steering calibration owns the steering, and with the wheels' angle unknown the car waits
                    res = dict.fromkeys(mapping.PORTS)
                tj = self.turn_job
                if tj:
                    # measuring the turning circle: full lock, slow, only while the page keeps asking
                    # and Motors is on; Stop or anything else ends it. The brake still applies below.
                    if inp is None or inp.get("stop") or t0 - tj["keep"] > calibrate.KEEP:
                        self.turn_job = None
                        self.cal.set_job(what="turn", state="stopped", side=tj["side"],
                                         note="Stopped before the circle was finished. Start again when ready.")
                    else:
                        res = dict(res)
                        p, deg, spd = tj["steer"]
                        res[p] = ("p", deg, spd)
                        moving = t0 - tj["start"] >= calibrate.TURN_STEER_FIRST  # wheels at full lock first
                        for q, v in tj["drive"].items():
                            res[q] = ("s", v if moving else 0)
                res = self.brake.apply(res, lay, eye, m.get("brake") or brake.settings({}), robot, t0, view)
                # The brick has gone quiet: what we send now would only queue up and arrive late, in a
                # burst. Send one stop line (it lands after anything still queued) and then nothing,
                # until the brick answers again. Motors stays on: driving goes on from the controls as
                # they are then, just as after a short stall the brick's own watchdog rides out.
                quiet = s is not None and t0 - self.telemetry_at > QUIET_S
                if quiet:
                    res = dict.fromkeys(mapping.PORTS)
                direct = self._direct()  # the brick only reports: nothing to send
                hold_starts = quiet and not self.holding
                if hold_starts:
                    self.holds += 1
                self.holding = quiet
                self.out = res
                volts = ((self.telemetry or {}).get("battery") or {}).get("volts") if s and t0 - self.telemetry_at < 1.5 else None
                power, straight = self.brake.state.get("given"), _straight(res, lay, m) and not tj
            # top speed against the battery, learned from driving straight at full power
            self.cal.observe(power, straight, self.world.speed, volts, t0)
            if expired:
                self.stop(epoch, "no driving input from the page for 0.3 s: it was busy, in the background, or closed", auto=True)
            elif s:
                last_retry = 0.0  # if this link drops, try again at once
                if not direct and (not quiet or hold_starts) and self._send(s, epoch, mapping.line(res)):
                    window_count += 1
                    with self.lock:
                        self.sent += 1
            elif want and t0 - last_retry > RETRY_S:
                last_retry = t0
                # off this thread: a connection attempt can take seconds, and this loop drives the motors
                threading.Thread(target=self._open, args=(False,), name="connect", daemon=True).start()
            # Lost for a while: the brick may have moved to another WiFi network, and been given
            # a new address there. Look for it on this laptop's networks now and then.
            if s or not want:
                self.lost_at = None
            elif self.lost_at is None:
                self.lost_at = t0
            elif not self.practice and t0 - self.lost_at > FIND_AFTER and t0 - self.find_at > FIND_EVERY:
                self.find_at = t0
                threading.Thread(target=self._find, daemon=True).start()
            # Long silence means the link is dead even if Windows still accepts our writes: drop it
            # hard (discarding queued commands) and retry.
            if s:
                with self.lock:
                    silent = self.sock is s and t0 - self.telemetry_at > LOST_S
                    if silent:
                        self._lost("the brick stopped answering")
                if silent:
                    _abort(s)
            if t0 - window_start >= 1.0:
                with self.lock:
                    self.rate = window_count / (t0 - window_start)
                window_start, window_count = t0, 0
            time.sleep(max(0.0, period - (time.monotonic() - t0)))


def _straight(res, lay, m):
    """Whether these commands drive the robot straight: the steering near centre (car), or both
    sides at the same speed (tank)."""
    if not lay:
        return False
    if lay["type"] == "car":
        if not lay["steer"]:
            return True
        p = lay["steer"][0]
        r, c = res.get(p), m["ports"].get(p) or {}
        rng = c.get("range") or (m["ports"].get(c.get("leader")) or {}).get("range") or 45
        return not r or r[0] != "p" or abs(r[1]) <= calibrate.TOP_STRAIGHT * rng
    side = lambda ports: [res[p][1] * s for p, s in ports.items() if res.get(p) and res[p][0] == "s"]  # noqa: E731
    left, right = side(lay["left"]), side(lay["right"])
    return bool(left and right) and abs(sum(left) / len(left) - sum(right) / len(right)) <= 10


def _abort(s):
    """Closes a socket at once, throwing away anything still queued to send (TCP reset)."""
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("HH" if sys.platform == "win32" else "ii", 1, 0))
    except OSError:
        pass
    s.close()


def _box(x0, y0, x1, y1):
    return [((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))]


# The practice robot's room, in cm. It starts at (0, 0) facing +x, with a box just ahead.
PRACTICE_ROLL_S = 1.0  # s: how quickly a freely rolling practice motor slows down (to about a third)
PRACTICE_ROOM = _box(-60, -90, 220, 90) + _box(70, -10, 100, 30) + _box(140, -75, 175, -45)


def _range(x, y, th, segments, limit):
    """Distance from (x, y) along heading th to the nearest segment, or None beyond limit."""
    dx, dy = math.cos(th), math.sin(th)
    best = None
    for (ax, ay), (bx, by) in segments:
        ex, ey = bx - ax, by - ay
        den = dx * ey - dy * ex
        if abs(den) < 1e-9:
            continue
        t = ((ax - x) * ey - (ay - y) * ex) / den   # along the ray
        u = ((ax - x) * dy - (ay - y) * dx) / den   # along the segment
        if t >= 0 and 0 <= u <= 1 and (best is None or t < best):
            best = t
    return best if best is not None and best <= limit else None


def practice_sensors(x, y, th):
    """What the practice robot's IR sensor (proximity 0..100) and colour sensor (ID) read."""
    r = worldmap.ROBOT
    ex, ey = x + r["eyeAhead"] / 10 * math.cos(th), y + r["eyeAhead"] / 10 * math.sin(th)
    d = _range(ex, ey, th, PRACTICE_ROOM, worldmap.IR_RANGE)
    ir = 100 if d is None else max(0, min(99, round(d / worldmap.IR_RANGE * 100)))
    fx, fy = x + r["floorAhead"] / 10 * math.cos(th), y + r["floorAhead"] / 10 * math.sin(th)
    col = 2 if 120 <= fx <= 126 else 0 if (150 <= fx <= 205 and 30 <= fy <= 80) else 6  # blue tape, red mat, white floor
    return ir, col


# The practice robot's steering motor (D) meets end stops this far each way, and starts this far off centre
PRACTICE_STOP, PRACTICE_OFF_CENTRE = 55.0, 12.0

# What the practice robot's camera sees: a light floor, blue walls and brown boxes
PRACTICE_FLOOR, PRACTICE_WALL, PRACTICE_BOX = (196, 190, 178), (112, 140, 186), (168, 104, 58)


def practice_view(x, y, th, w=floor.W, h=floor.H):
    """The practice room as the practice robot's camera would see it (default robot size), as a
    small picture for the free-floor scan. Walls and boxes stand on the floor and reach above the
    camera."""
    r = worldmap.ROBOT
    fov, _ = worldmap.cam_angles(r)
    cx, cy = x + r["camAhead"] / 10 * math.cos(th), y + r["camAhead"] / 10 * math.sin(th)
    cols = []
    for i in range(w):
        a = th + (0.5 - (i + 0.5) / w) * fov
        d = _range(cx, cy, a, PRACTICE_ROOM, 2000)
        if d is None:
            cols.append((None, PRACTICE_WALL))
            continue
        hx, hy = cx + d * math.cos(a), cy + d * math.sin(a)
        wall = min(abs(hx + 60), abs(hx - 220), abs(hy + 90), abs(hy - 90)) < 0.5
        cols.append((d, PRACTICE_WALL if wall else PRACTICE_BOX))
    px = []
    for row in range(h):
        g = worldmap.ground((row + 0.5) / h, r)
        for i, (d, colour) in enumerate(cols):
            c = PRACTICE_FLOOR if g is not None and (d is None or g < d) else colour
            n = (i * 7 + row * 13) % 9 - 4  # a little noise, like a real picture
            px.append((c[0] + n, c[1] + n, c[2] + n))
    return floor.Picture(w, h, px)


class FakeEV3:
    """A stand-in for DS4Receiver on 127.0.0.1:5000, for testing without the brick."""

    def __init__(self):
        self.lock = threading.Lock()
        self.pose = None  # where the practice robot really is: (x, y, heading), for its camera
        self.srv = None
        self.motors = (0, 0, 0)
        self.last_at = 0.0
        self.lines = 0
        self.clients = 0
        self.mute_until = 0.0  # sends no status until then (time.monotonic), like a brick on weak WiFi
        self.driver = None     # the connection that drives

    def start(self):
        if self.srv:
            return None
        try:
            srv = socket.socket()
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("127.0.0.1", EV3_PORT))
            srv.listen(2)
        except OSError as e:
            return f"can't start fake EV3 on port {EV3_PORT}: {e.strerror or e}"
        self.srv = srv
        threading.Thread(target=self._accept, args=(srv,), daemon=True).start()
        return None

    def stop(self):
        srv, self.srv = self.srv, None
        if srv:
            srv.close()

    def _accept(self, srv):
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _take_over(self, conn):
        """The newest connection that sends a command drives, as on the real receiver: the old one is closed."""
        with self.lock:
            old, self.driver = self.driver, conn
        if old is not None and old is not conn:
            _abort(old)

    def _client(self, conn):
        """Simulates the receiver: a robot with a medium motor on A, large motors on B and C, a
        medium steering motor on D that meets end stops at 55° each way (PRACTICE_STOP), a touch sensor on 1, a colour sensor on 3 facing the floor and an infrared sensor on 4
        facing ahead, in a small room (PRACTICE_ROOM). Understands mapping lines (P), tests (M)
        and the old format."""
        with self.lock:
            self.clients += 1
        buf = b""
        conn.settimeout(0.05)
        try:
            conn.sendall(f"V {version.__version__}\n".encode())  # like the real receiver
        except OSError:
            return
        last_t = time.monotonic()
        last_status = 0.0
        tacho = {"A": 0.0, "B": 0.0, "C": 0.0, "D": 0.0}
        speeds = {"A": 0.0, "B": 0.0, "C": 0.0, "D": 0.0}
        max_dps = {"A": 1300.0, "B": 900.0, "C": 900.0, "D": 1300.0}  # roughly medium / large motor top speed
        # D's steering: where its end stops are, from where the motor's count started (a little off centre)
        stop_lo, stop_hi = -PRACTICE_STOP - PRACTICE_OFF_CENTRE, PRACTICE_STOP - PRACTICE_OFF_CENTRE
        stalled = {k: False for k in tacho}
        tests = {}  # port -> {"pct", "until"} for held runs, or {"pct", "left"} for exact turns
        pcmd, pcmd_at = {}, 0.0  # latest mapping line
        truth = worldmap.Odometry()  # the pretend robot's real position, for its sensors
        mine = False  # this connection drives: it has sent a command
        try:
            while self.srv:
                now = time.monotonic()
                dt, last_t = now - last_t, now
                with self.lock:
                    legacy = self.motors if now - self.last_at < 0.5 else None
                mapped = now - pcmd_at < 0.5
                for k in tacho:
                    t = tests.get(k)
                    if t and "until" in t and now > t["until"]:
                        tests.pop(k)
                        t = None
                    if t:
                        v = t["pct"] / 100 * max_dps[k]
                        if "left" in t:
                            step = min(abs(v * dt), abs(t["left"]))
                            v = (step / dt if dt else 0) * (1 if t["left"] > 0 else -1)
                            t["left"] -= v * dt
                            if abs(t["left"]) < 0.5:
                                tests.pop(k)
                    elif mapped and pcmd.get(k):
                        c = pcmd[k]
                        if c[0] == "s":
                            v = c[1] / 100 * max_dps[k]
                        elif c[0] == "f":  # rolls on, slowing down by itself
                            v = speeds.get(k, 0.0) * math.exp(-dt / PRACTICE_ROLL_S)
                        else:  # turn to an angle and hold it
                            err = c[1] - tacho[k]
                            top = c[2] / 100 * max_dps[k]
                            v = max(-top, min(top, err / dt if dt else 0))
                    elif legacy and not mapped:
                        v = {"B": legacy[0], "C": legacy[1], "A": legacy[2]}.get(k, 0) / 100 * max_dps[k]
                    else:
                        v = 0.0
                    stalled[k] = False
                    if k == "D" and not stop_lo <= tacho[k] + v * dt <= stop_hi:
                        v, stalled[k] = 0.0, v != 0  # pushing against the end stop
                        tacho[k] = max(stop_lo, min(stop_hi, tacho[k]))
                    speeds[k] = v
                    tacho[k] += v * dt
                # where the pretend robot really is in the practice room, using the default robot size
                if any(c[0] == "p" for c in pcmd.values()):
                    steer = next(k for k, c in sorted(pcmd.items()) if c[0] == "p")
                    lay = {"type": "car", "drive": {k: 1 for k, c in pcmd.items() if c[0] in ("s", "f")}, "steer": (steer, 1)}
                else:
                    lay = {"type": "tank", "left": {"B": 1}, "right": {"C": 1}}
                # the wheels point where the steering really is: halfway between its end stops is straight
                truth.update(dict(tacho, D=tacho["D"] - (stop_lo + stop_hi) / 2), lay, worldmap.ROBOT)
                with self.lock:
                    self.pose = (truth.x, truth.y, truth.th)
                if now - last_status >= 0.25 and now >= self.mute_until and self.driver is conn:
                    # Same status line the real receiver sends.
                    last_status = now
                    load = sum(abs(speeds[k]) / max_dps[k] for k in speeds) / 3
                    volts = 8.35 - 0.4 * load
                    motors = " ".join(f"m{k}={int(tacho[k])}:{int(speeds[k])}:{int(stalled[k])}:-" for k in ("A", "B", "C", "D"))
                    wifi = -48 - int(abs(truth.x) / 10)  # weaker the further it drives, like a real one
                    ir, col = practice_sensors(truth.x, truth.y, truth.th)
                    gyro = round(math.degrees(truth.th))  # anticlockwise positive, whole degrees, like the EV3 gyro
                    conn.sendall((f"T {volts:.2f} {0.15 + 0.6 * load:.3f} {0.55 * load:.3f} "
                                  "A=125:8h B=125:7h C=125:7h D=125:8h 1=121:16 2=126:126 3=122:29h 4=122:33h "
                                  f"{motors} s1=gy:{gyro} s3=col:{col} s4=ir:{ir} w={wifi}\n").encode())
                    with self.lock:
                        self.motors_now = {k: round(speeds[k] / max_dps[k] * 100) for k in speeds}
                try:
                    data = conn.recv(4096)
                except socket.timeout:
                    continue
                if not data:
                    break
                buf += data
                *lines, buf = buf.split(b"\n")
                for line in lines:
                    p = line.decode("ascii", "replace").split()
                    if not mine and ((len(p) >= 3 and p[0] == "M") or (len(p) >= 2 and p[0] == "P")
                                     or (len(p) == 3 and all(x.lstrip("-").isdigit() for x in p))):
                        self._take_over(conn)
                        mine = True
                    if len(p) >= 3 and p[0] == "M":
                        port, action = p[1], p[2]
                        val = int(p[3]) if len(p) > 3 else 0
                        spd = int(p[4]) if len(p) > 4 else 50
                        if port == "*" or action == "stop":
                            for k in ([port] if port in tacho else list(tacho)):
                                tests.pop(k, None)
                        elif port in tacho and action == "zero":
                            if port == "D":  # the end stops stay where they are; only the count starts again
                                stop_lo, stop_hi = stop_lo - tacho[port], stop_hi - tacho[port]
                            tacho[port] = 0.0
                        elif port in tacho and action == "run":
                            tests[port] = {"pct": clamp100(val), "until": now + 0.4}
                        elif port in tacho and action == "rotate":
                            tests[port] = {"pct": abs(clamp100(spd)), "left": float(val)}
                        continue
                    if p and p[0] == "P":
                        pcmd = {}
                        for item in p[1:]:
                            k, _, v = item.partition("=")
                            parts = v.split(":")
                            try:
                                if parts[0] == "s" and parts[2:3] == ["f"]:
                                    pcmd[k] = ("f",)
                                elif parts[0] == "s":
                                    pcmd[k] = ("s", int(parts[1]))
                                elif parts[0] == "p":
                                    pcmd[k] = ("p", int(parts[1]), int(parts[2]))
                            except (IndexError, ValueError):
                                pass
                        pcmd_at = now
                        with self.lock:
                            self.last_at = now
                            self.lines += 1
                        continue
                    if len(p) == 3:
                        try:
                            vals = tuple(clamp100(int(x)) for x in p)
                        except ValueError:
                            continue
                        with self.lock:
                            self.motors, self.last_at = vals, now
                            self.lines += 1
        except OSError:
            pass
        finally:
            conn.close()
            with self.lock:
                self.clients -= 1
                if self.driver is conn:
                    self.driver = None
                    self.pose = None

    def picture(self):
        """What the practice robot's camera sees, while Practice runs and the console is linked to it."""
        with self.lock:
            pose = self.pose if self.srv else None
        return practice_view(*pose) if pose else None

    def status(self):
        with self.lock:
            fresh = time.monotonic() - self.last_at < 0.5  # same watchdog as the brick
            return {
                "running": self.srv is not None,
                "motors": list(self.motors if fresh else (0, 0, 0)),
                "watchdog": not fresh,
                "lines": self.lines,
                "clients": self.clients,
            }


def probe(host, timeout=0.6):
    """Checks SSH (22) and the DS4Receiver port (5000) on one host."""
    out = {"host": host, "ssh": False, "dropbear": False, "receiver": False, "banner": None}
    try:
        with socket.create_connection((host, 22), timeout=timeout) as s:
            out["ssh"] = True
            s.settimeout(timeout)
            try:
                banner = s.recv(64).split(b"\r\n")[0].decode("ascii", "replace").strip()
                out["banner"] = banner
                out["dropbear"] = "dropbear" in banner.lower()
            except OSError:
                pass
    except OSError:
        pass
    try:
        with socket.create_connection((host, EV3_PORT), timeout=timeout):
            out["receiver"] = True
    except OSError:
        pass
    return out


BT_QUERY = r"""
$ErrorActionPreference = 'SilentlyContinue'
$a = Get-NetAdapter -IncludeHidden | Where-Object { $_.InterfaceDescription -match 'Bluetooth.*(Personal Area|PAN)' } | Select-Object -First 1
$ips = @()
if ($a) { $ips = @(Get-NetIPAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4 | ForEach-Object IPAddress) }
$radio = Get-PnpDevice -Class Bluetooth -Status OK | Where-Object { $_.FriendlyName -match 'Bluetooth' -and $_.InstanceId -notmatch '^BTHENUM|^BTHLE' } | Select-Object -First 1
$ev3 = @(Get-PnpDevice -Class Bluetooth | Where-Object { $_.FriendlyName -match '^EV3' -and $_.InstanceId -match 'DEV_([0-9A-F]{12})' } | ForEach-Object {
    $m = [regex]::Match($_.InstanceId, 'DEV_([0-9A-F]{12})').Groups[1].Value
    @{ name = $_.FriendlyName; mac = ($m -replace '(..)(?!$)', '$1:'); present = ($_.Status -eq 'OK') } })
# Sony game controllers Windows has connected right now (Bluetooth HID ids contain the 1124 service)
$pads = @(Get-PnpDevice -PresentOnly -Class HIDClass | Where-Object { $_.InstanceId -match 'VID&0002054C|VID_054C' -and $_.FriendlyName -match 'game controller' } | ForEach-Object {
    $id = [regex]::Match($_.InstanceId, 'PID[&_]([0-9A-F]{4})').Groups[1].Value
    @{ pid = $id; via = $(if ($_.InstanceId -match '00001124') { 'Bluetooth' } else { 'USB' }) } })
$padPaired = [bool](Get-PnpDevice -Class Bluetooth | Where-Object { $_.FriendlyName -eq 'Wireless Controller' })
@{ radio = [bool]$radio; adapter = [bool]$a; linkUp = ($a -and $a.Status -eq 'Up'); ips = $ips; bricks = $ev3; pads = $pads; padPaired = $padPaired } | ConvertTo-Json -Compress -Depth 4
"""


DS4_LOCK = threading.Lock()  # one controller read at a time


class Bluetooth:
    """Windows' view of the brick over Bluetooth: paired? network link (PAN) up? brick answering?"""

    def __init__(self):
        self.lock = threading.Lock()
        self.cache = None
        self.at = 0.0
        self.busy = False

    def status(self, max_age=3.0):
        """Returns the last result at once; refreshes in the background (the query takes a few seconds)."""
        with self.lock:
            stale = not self.cache or time.monotonic() - self.at > max_age
            if stale and not self.busy:
                self.busy = True
                threading.Thread(target=self._refresh, daemon=True).start()
            return self.cache or {"loading": True}

    def _refresh(self):
        try:
            data = self._query()
        finally:
            with self.lock:
                self.busy = False
        with self.lock:
            self.cache, self.at = data, time.monotonic()

    def local_ips(self):
        with self.lock:
            return set((self.cache or {}).get("ips") or [])

    @staticmethod
    def _query():
        try:
            p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", BT_QUERY],
                               capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            d = json.loads(p.stdout.strip() or "{}")
        except (subprocess.TimeoutExpired, ValueError, OSError) as e:
            return {"error": f"couldn't read Bluetooth status: {e}"}
        if isinstance(d.get("ips"), str):
            d["ips"] = [d["ips"]]
        if isinstance(d.get("bricks"), dict):
            d["bricks"] = [d["bricks"]]
        if isinstance(d.get("pads"), dict):
            d["pads"] = [d["pads"]]
        d["brickAnswers"] = False
        if d.get("linkUp"):
            try:
                with socket.create_connection((LEJOS_PAN_IP, 22), timeout=0.8):
                    d["brickAnswers"] = True
            except OSError:
                pass
        d["brickIp"] = LEJOS_PAN_IP
        return d

    @staticmethod
    def open_windows_panel():
        # Classic "Devices and Printers": right-click EV3 > Connect using > Access point.
        # (The old "Bluetooth Devices" shell folder is empty on Windows 11.)
        subprocess.Popen(["explorer.exe", "shell:::{A8A91A66-3A7D-4424-8D24-04E180695C7A}"])


class BrickInfo:
    """Cached brick details (SSH + leJOS menu) and port scan, refreshed in the background."""

    def __init__(self):
        self.lock = threading.Lock()
        self.host = None
        self.details = None
        self.details_at = 0.0
        self.details_busy = False
        self.ports = None
        self.ports_at = None
        self.ports_busy = False
        self.ports_error = None

    def get(self, host, max_age=12.0):
        with self.lock:
            if not host:
                # The page doesn't know the address yet (just loaded): show what we have.
                host = self.host
            elif host != self.host:
                self.host, self.details, self.ports, self.ports_at, self.ports_error = host, None, None, None, None
            if host and not self.details_busy and time.monotonic() - self.details_at > max_age:
                self.details_busy = True
                threading.Thread(target=self._refresh, args=(host,), daemon=True).start()
            return {"host": host, "details": self.details, "busy": self.details_busy,
                    "ports": self.ports, "portsAt": self.ports_at, "portsBusy": self.ports_busy,
                    "portsError": self.ports_error}

    def refresh_soon(self):
        with self.lock:
            self.details_at = 0.0

    def _refresh(self, host):
        try:
            d = ev3_brick.details(host)
        except Exception as e:  # noqa: BLE001 - report anything to the page
            d = {"ok": False, "error": str(e)}
        with self.lock:
            if host == self.host:
                self.details, self.details_at = d, time.monotonic()
                if not d.get("ok"):
                    # it stopped answering: what was plugged in may change before it's back
                    self.ports, self.ports_at = None, None
            self.details_busy = False
            # Live port readings come from the receiver while it runs. Otherwise check the
            # ports ourselves about once a minute (each check starts Java on the brick: ~30 s).
            stale = self.ports_at is None or time.time() - self.ports_at > PORT_CHECK_EVERY_S
            want_probe = d.get("ok") and not d.get("receiverListening") and stale and not self.ports_busy
        if want_probe:
            self.scan_ports(host)

    def scan_ports(self, host):
        with self.lock:
            if self.ports_busy:
                return
            self.ports_busy, self.ports_error = True, None
        threading.Thread(target=self._ports, args=(host,), daemon=True).start()

    def _ports(self, host):
        try:
            p, err = ev3_brick.ports(host), None
        except Exception as e:  # noqa: BLE001
            p, err = None, str(e)
        with self.lock:
            if host == self.host:
                if p is not None:
                    self.ports, self.ports_at = p, time.time()
                self.ports_error = err
            self.ports_busy = False


def link_kind(local_ip, bt_ips):
    if not local_ip:
        return None
    if local_ip.startswith("127."):
        return "practice"
    if local_ip in bt_ips:
        return "Bluetooth"
    if local_ip.startswith("10.0.1."):
        return "USB or Bluetooth"
    return "WiFi"


def local_subnets():
    nets = set()
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            addr = ipaddress.ip_address(ip)
            if addr.is_private and not addr.is_loopback and not addr.is_link_local:
                nets.add(ipaddress.ip_network(f"{ip}/24", strict=False))
    except OSError:
        pass
    return sorted(nets, key=str)


FIND_AFTER = 8.0    # s the link must be lost before looking for the brick at a new address
FIND_EVERY = 20.0   # s between looks


def moves(host):
    """Whether the brick at this address could turn up at another one: a WiFi address can
    change with the network; the Bluetooth link's and Practice's can't."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False  # a name: it follows the brick by itself
    return ip.is_private and not ip.is_loopback and host != LEJOS_PAN_IP


def is_receiver(host, timeout=0.8):
    """A PowerShock brick program answers on port 5000 with its "V <version>" line at once."""
    try:
        with socket.create_connection((host, EV3_PORT), timeout=timeout) as s:
            s.settimeout(timeout)
            return s.recv(32).startswith(b"V ")
    except OSError:
        return False


def find_receivers(nets):
    """Addresses on these networks where a PowerShock brick program is running."""
    hosts = [str(h) for n in nets for h in n.hosts()]
    with concurrent.futures.ThreadPoolExecutor(max_workers=128) as ex:
        return [h for h, ok in zip(hosts, ex.map(lambda h: is_receiver(h, 0.35), hosts)) if ok]


def scan():
    """Looks for SSH servers on this laptop's /24 networks; leJOS runs dropbear."""
    nets = local_subnets()
    hosts = [LEJOS_PAN_IP] + [str(h) for n in nets for h in n.hosts()]
    found = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=128) as ex:
        for r in ex.map(lambda h: probe(h, 0.35), dict.fromkeys(hosts)):
            if r["ssh"] or r["receiver"]:
                found.append(r)
    found.sort(key=lambda r: (not r["dropbear"], not r["receiver"], ipaddress.ip_address(r["host"])))
    return {"networks": [str(n) for n in nets], "found": found}


def build_upload(lejos_home, host):
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
           os.path.join(ROOT, "build.ps1")]
    if lejos_home:
        cmd += ["-LejosHome", lejos_home]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=300, cwd=ROOT,
                           stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return {"ok": False, "log": "build timed out after 5 minutes"}
    log = (p.stdout + p.stderr).strip()
    if p.returncode != 0 or not host:
        return {"ok": p.returncode == 0, "log": log}
    try:
        sent = ev3_brick.upload(host)
    except ev3_brick.BrickError as e:
        return {"ok": False, "log": log + f"\nupload failed: {e}"}
    brick.refresh_soon()
    return {"ok": True, "log": log + "\n" + "\n".join(f"uploaded {j} to {host}" for j in sent)}


link = Link()
link.on_fit = mapping.save
fake = FakeEV3()
practice_link = Link(practice=True)
mode_lock = threading.Lock()
bt = Bluetooth()
brick = BrickInfo()
link.on_lost = brick.refresh_soon
cam = camera.Camera()
# object recognition and the free-floor scan, optional (pc/vision.py, pc/floor.py): what's found goes on the map
see = vision.Vision(cam, on_result=link.world.see,
                    on_floor=lambda scan: link.world.surround(scan) if scan else link.world.end_view())
practice_see = vision.Vision(cam, practice=fake.picture,
                             on_floor=lambda scan: practice_link.world.surround(scan) if scan else practice_link.world.end_view())


def active_link():
    with mode_lock:
        return practice_link if fake.srv else link


def set_practice(on):
    with mode_lock:
        if on and not fake.srv:
            err = fake.start()
            if err:
                return {"ok": False, "error": err}
            link.disconnect()
            practice_link.world.reset()
            if not practice_link.connect("127.0.0.1"):
                practice_link.disconnect()
                fake.stop()
                return {"ok": False, "error": "The practice brick could not connect."}
        elif not on and fake.srv:
            practice_link.disconnect()
            fake.stop()
        return {"ok": True}


class Handler(BaseHTTPRequestHandler):
    server_version = "PowerShock/" + version.__version__

    def log_message(self, fmt, *args):
        pass  # quiet; the page polls often

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _camera_stream(self):
        """Relays the Pi's live video; the page shows it in an <img>."""
        started = []

        def start(ctype):
            started.append(True)
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()

        try:
            cam.relay(self.wfile, start)
        except camera.CameraError as e:
            if not started:
                self._json({"error": str(e)}, 502)
        self.close_connection = True

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return {}
        if not 0 < n <= 65536:
            return {}
        try:
            return json.loads(self.rfile.read(n))
        except ValueError:
            return {}

    def _local_only(self):
        """Refuse other machines, other websites and DNS-rebinding tricks.
        - the connection must come from this laptop
        - the Host header must be this console (a rebound attacker.com name fails here)
        - a browser Origin, if sent, must be this console exactly
        - /api/* also needs our X-PowerShock header (set by the page; other sites can't add
          it without a CORS preflight we never answer) or a same-origin fetch, so an <img> or
          link on another site can't trigger anything."""
        here = {f"127.0.0.1:{HTTP_PORT}", f"localhost:{HTTP_PORT}"}
        if self.client_address[0] not in ("127.0.0.1", "::1") or self.headers.get("Host", "") not in here:
            self._json({"error": "local only"}, 403)
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin not in {"http://" + h for h in here}:
            self._json({"error": "bad origin"}, 403)
            return False
        if self.path.startswith("/api/") and self.headers.get("X-PowerShock") != "1" \
                and self.headers.get("Sec-Fetch-Site") != "same-origin":
            self._json({"error": "missing X-PowerShock header"}, 403)
            return False
        return True

    def do_GET(self):
        if not self._local_only():
            return
        drive = active_link()
        if self.path in ("/", "/index.html", "/camera"):
            # /camera: just the robot's camera, in a window of its own (for a second monitor)
            with open(UI_FILE if self.path != "/camera" else CAM_FILE, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path.split("?")[0].endswith(".js") and not self.path.startswith("/api/"):
            # Scripts next to the page (the 3D controller) and vendored libraries (three.js).
            base = os.path.realpath(os.path.dirname(UI_FILE))
            path = os.path.realpath(os.path.join(base, self.path.split("?")[0].lstrip("/")))
            if not path.startswith(base + os.sep) or not os.path.isfile(path):
                return self._json({"error": "not found"}, 404)
            with open(path, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/api/status":
            ls = drive.status()
            ls["via"] = link_kind(ls.get("localIp"), bt.local_ips())
            self._json({"link": ls, "fake": dict(fake.status(), running=drive.practice), "app": {"version": version.__version__}})
        elif self.path == "/api/mapping":
            with drive.lock:
                current = drive.mapper.mapping
            self._json({"mapping": current, "presets": mapping.PRESETS, "practice": drive.practice})
        elif self.path == "/api/bluetooth":
            self._json(bt.status())
        elif self.path == "/api/map":
            self._json(dict(drive.world.snapshot(), practice=drive.practice))
        elif self.path == "/api/camera":
            self._json(cam.status())
        elif self.path == "/api/vision":
            self._json(see.status())
        elif self.path == "/api/calibration":
            with drive.lock:
                t = drive.telemetry if drive.sock else None
            self._json(dict(drive.cal.snapshot(((t or {}).get("battery") or {}).get("volts")), practice=drive.practice))
        elif self.path.split("?")[0] == "/api/camera/stream":
            self._camera_stream()
        elif self.path.split("?")[0] == "/api/camera/snapshot":
            try:
                jpeg = cam.snapshot()
            except camera.CameraError as e:
                return self._json({"error": str(e)}, 502)
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(jpeg)))
            self.end_headers()
            self.wfile.write(jpeg)
        elif self.path == "/api/ds4":
            # battery, model and firmware straight from Windows; no browser device picker needed
            with DS4_LOCK:
                self._json(ds4_hid.read())
        elif self.path.startswith("/api/brick"):
            from urllib.parse import parse_qs, urlparse
            host = (parse_qs(urlparse(self.path).query).get("host") or [""])[0].strip()
            self._json(brick.get(host or None))
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        if not self._local_only():
            return
        b = self._body()
        if not isinstance(b, dict):
            return self._json({"ok": False, "error": "Expected an object."}, 400)
        drive = active_link()
        if self.path in ("/api/arm", "/api/input", "/api/mapping", "/api/test", "/api/auto/test", "/api/disconnect", "/api/vision",
                         "/api/map/reset", "/api/map/placement/forget", "/api/map/robot", "/api/map/learned/forget") or self.path.startswith("/api/calibration/"):
            if b.get("practice") is not drive.practice:
                return self._json({"ok": False, "rearm": True, "error": "The driving profile changed. Try again."})
        epoch = b.get("epoch")
        epoch = epoch if type(epoch) is int else None
        if self.path == "/api/arm":
            self._json(drive.arm(epoch))
        elif self.path == "/api/input":
            # Raw controller (or keyboard) state from the page; the mapping does the rest.
            try:
                inp = {k: float(b.get(k, 0)) for k in ("lx", "ly", "rx", "ry", "l2", "r2")}
            except (TypeError, ValueError, OverflowError):
                return self._json({"ok": False, "error": "bad input"}, 400)
            if not all(math.isfinite(v) for v in inp.values()):
                return self._json({"ok": False, "error": "bad input"}, 400)
            if b.get("stop") is True and epoch is not None:
                return self._json({"ok": drive.stop(epoch) is not None, "rearm": True})
            inp["hand"] = bool(b.get("hand"))  # handbrake: the drive motors brake, steering stays
            inp["pad"] = b.get("src", "pad") == "pad"  # calibration is for the real controller only
            inp["auto"] = b.get("auto") is True  # self-driving's button (L1, or G) is held
            ok = drive.set_input(inp, epoch)
            return self._json({"ok": ok, "rearm": not ok, "why": None if ok else drive.stop_why,
                               "auto": not ok and drive.stop_auto})
        elif self.path == "/api/mapping":
            try:
                m = mapping.validate(b.get("mapping"))
            except (TypeError, ValueError) as e:
                return self._json({"ok": False, "error": str(e)})
            drive.save_mapping(m)
            self._json({"ok": True, "mapping": m})
        elif self.path == "/api/test":
            # One motor at a time: {"port": "D", "action": "run|rotate|stop", "value": n, "speed": pct}
            port = str(b.get("port", "")).upper()
            action = str(b.get("action", ""))
            if port not in mapping.PORTS or action not in ("run", "rotate", "stop", "zero"):
                return self._json({"ok": False, "error": "bad test command"})
            try:
                value = max(-3600, min(3600, int(b.get("value") or 0)))
                speed = max(5, min(100, int(b.get("speed") or 50)))
            except (TypeError, ValueError, OverflowError):
                return self._json({"ok": False, "error": "bad test command"})
            with drive.lock:
                m = drive.mapper.mapping
            # a grouped motor moves with its group, so two motors on one axle never fight
            lines = mapping.test_lines(m, port, action, value, speed)
            ok = all([drive.send_line(x, epoch) for x in lines])
            self._json({"ok": ok, "error": None if ok else "Turn motors on first.", "ports": [x.split()[1] for x in lines]})
        elif self.path == "/api/auto/test":
            action, kind = b.get("action", "start"), b.get("kind", "roam")
            if action not in ("start", "end") or kind not in autopilot.TESTS:
                return self._json({"ok": False, "error": "unknown action"})
            self._json(drive.test_drive(epoch, action, kind))
        elif self.path == "/api/stop":
            why = b.get("why")
            why = why.strip()[:120] if isinstance(why, str) and why.strip() else "a console page was closed or reloaded"
            self._json({"ok": True, "epoch": drive.stop(why=why), "practice": drive.practice})
        elif self.path == "/api/connect":
            host = str(b.get("host", "")).strip()
            if not host:
                return self._json({"ok": False, "error": "enter the EV3 IP address"})
            with mode_lock:
                if fake.srv:
                    return self._json({"ok": False, "error": "Turn Practice off before connecting to the brick."})
                ok = link.connect(host)
            self._json({"ok": ok, "error": link.status()["error"]})
        elif self.path == "/api/disconnect":
            drive.disconnect()
            self._json({"ok": True})
        elif self.path == "/api/probe":
            host = str(b.get("host", "")).strip()
            self._json(probe(host, 1.0) if host else {"error": "no host"})
        elif self.path == "/api/scan":
            self._json(scan())
        elif self.path == "/api/bluetooth/open":
            Bluetooth.open_windows_panel()
            self._json({"ok": True})
        elif self.path == "/api/camera":
            try:
                cam.set(b.get("host"), b.get("port", 8080), b.get("key"))
            except camera.CameraError as e:
                return self._json({"ok": False, "error": str(e)})
            except OSError as e:
                return self._json({"ok": False, "error": f"Couldn't save the camera settings: {e.strerror or e}"})
            st = cam.status(max_age=0)
            self._json({"ok": True, "status": st})
        elif self.path == "/api/vision":
            # {"on": true} while the Camera view shows recognition (it stops a few seconds after the
            # last one), {"on": false} when the page is done. Answers with what was found.
            # {"floor": true} keeps the free-floor scan going in the same way; either or both.
            on, flo = b.get("on"), b.get("floor")
            if (on is not None and not isinstance(on, bool)) or flo not in (None, True) or (on is None and not flo):
                return self._json({"ok": False, "error": "bad vision command"})
            out = see.poll(on) if on is not None and not drive.practice else {"ok": True}
            if flo:
                out["floor"] = (practice_see if drive.practice else see).watch_floor()
            self._json(out)
        elif self.path == "/api/calibration/steer":
            self._json(drive.calibrate_steer(epoch))
        elif self.path == "/api/calibration/stop":
            drive.stop(why="the calibration was stopped")
            self._json({"ok": True})
        elif self.path == "/api/calibration/turn":
            action, side = str(b.get("action", "")), b.get("side")
            if action not in ("start", "keep", "done"):
                return self._json({"ok": False, "error": "bad calibration command"})
            self._json(drive.turn(action, side if side in ("left", "right") else None, epoch))
        elif self.path == "/api/calibration/forget":
            what = str(b.get("what", ""))
            self._json({"ok": drive.cal.forget(what)})
        elif self.path == "/api/vision/choose":
            # {"model": "nano|tiny|s|m", "chip": "auto|gpu|cpu"}: which recognition model, and where it runs
            self._json(see.choose(str(b.get("model", "")), str(b.get("chip", ""))))
        elif self.path == "/api/camera/colours":
            # {"colours": "normal" | "noir"}: noir for a camera without an infrared filter
            try:
                self._json({"ok": True, "status": cam.set_colours(b.get("colours"))})
            except camera.CameraError as e:
                self._json({"ok": False, "error": str(e)})
        elif self.path == "/api/camera/forget":
            cam.forget()
            self._json({"ok": True})
        elif self.path == "/api/map/reset":
            drive.world.reset()
            self._json({"ok": True})
        elif self.path == "/api/map/learned/forget":
            floor = b.get("floor")
            if floor is not None and floor not in autopilot.FLOORS:
                return self._json({"ok": False, "error": "unknown floor"})
            drive.world.forget_learned(floor)
            self._json({"ok": True, "learned": drive.world.learned()})
        elif self.path == "/api/map/placement/forget":
            drive.world.forget_placement()
            self._json({"ok": True})
        elif self.path == "/api/map/robot":
            self._json({"ok": True, "robot": drive.world.set_robot(b.get("robot"))})
        elif self.path == "/api/fake":
            if type(b.get("on")) is not bool:
                return self._json({"ok": False, "error": "Choose whether to turn Practice on."}, 400)
            self._json(set_practice(b["on"]))
        elif self.path == "/api/fake/copy-controls":
            with mode_lock:
                if not fake.srv:
                    return self._json({"ok": False, "error": "Turn Practice on first."})
                with practice_link.lock:
                    controls = practice_link.mapper.mapping
                try:
                    link.save_mapping(controls)
                except OSError:
                    return self._json({"ok": False, "error": "The brick's controls could not be saved."})
            self._json({"ok": True})
        elif self.path in ("/api/brick/ports", "/api/brick/run", "/api/brick/stop",
                           "/api/wifi/scan", "/api/wifi/join", "/api/wifi/saved", "/api/wifi/forget"):
            host = str(b.get("host", "")).strip()
            if not host:
                return self._json({"ok": False, "error": "no brick address"})
            try:
                if self.path == "/api/brick/ports":
                    brick.scan_ports(host)
                    r = {"ok": True}
                elif self.path == "/api/brick/run":
                    r = ev3_brick.run(host, "powershock-wifi.jar")
                elif self.path == "/api/brick/stop":
                    link.stop(why="PowerShock was stopped on the brick")
                    r = ev3_brick.stop(host)
                elif self.path == "/api/wifi/scan":
                    r = {"ok": True, "networks": ev3_brick.wifi_scan(host)}
                elif self.path == "/api/wifi/saved":
                    r = {"ok": True, "saved": ev3_brick.wifi_saved(host)}
                elif self.path == "/api/wifi/forget":
                    r = ev3_brick.wifi_forget(host, str(b.get("ssid", "")))
                else:
                    # The password goes straight into the key derivation and is never logged.
                    r = ev3_brick.wifi_join(host, str(b.get("ssid", "")), str(b.get("password", "")),
                                            over_wifi=host != LEJOS_PAN_IP)
            except ev3_brick.BrickError as e:
                r = {"ok": False, "error": str(e)}
            if self.path not in ("/api/wifi/scan", "/api/wifi/saved"):
                brick.refresh_soon()
            self._json(r)
        elif self.path == "/api/direct/controllers":
            self._json({"ok": True, "controllers": ev3_brick.find_controllers()})
        elif self.path in ("/api/direct/start", "/api/direct/status", "/api/direct/stop"):
            host = str(b.get("host", "")).strip()
            if not host:
                return self._json({"ok": False, "error": "Find the brick first (Setup page)."})
            try:
                if self.path == "/api/direct/status":
                    return self._json(ev3_brick.direct_status(host))
                if self.path == "/api/direct/stop":
                    r = ev3_brick.run(host, "powershock-wifi.jar")  # stops the direct program first
                    brick.refresh_soon()
                    return self._json(r)
                if fake.srv:
                    return self._json({"ok": False, "error": "Turn Practice off first: this drives the real brick."})
                mac = ev3_brick.controller_address(b.get("controller"))
                if not mac:
                    return self._json({"ok": False, "error": "Enter the controller's address: six pairs like AA:BB:CC:DD:EE:FF."})
                with link.lock:
                    m = copy.deepcopy(link.mapper.mapping)
                    eff = mapping.effective(m["ports"])
                    steer = [p for p in mapping.PORTS if eff[p].get("mode") == "position"]
                # where each steering motor stands now, from its centre: the new program counts from there
                centres = {p: link.tacho(p) for p in steer}
                link.stop(why="the brick is driving from the controller")
                link.disconnect()  # the receiver goes away; don't keep reconnecting to it
                r = ev3_brick.run_direct(host, ev3_brick.direct_config(m, mac, centres))
                if r.get("ok"):
                    link.connect(host)  # the direct program still sends the brick's status over WiFi
                brick.refresh_soon()
                self._json(r)
            except ev3_brick.BrickError as e:
                self._json({"ok": False, "error": str(e)})
        elif self.path == "/api/build":
            self._json(build_upload("", str(b.get("host", "")).strip()))
        else:
            self._json({"error": "not found"}, 404)


def main():
    link.rec = recorder.Recorder()  # drives with the real brick are recorded (Practice's aren't: nothing to learn)
    srv = ThreadingHTTPServer(("127.0.0.1", HTTP_PORT), Handler)
    srv.daemon_threads = True
    url = f"http://127.0.0.1:{HTTP_PORT}/"
    print(f"PowerShock Console at {url}  (Ctrl+C to quit)")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        link.disconnect()
        set_practice(False)


if __name__ == "__main__":
    main()
