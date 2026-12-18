"""Drive recordings: what the robot was told, what it did and what its sensors saw, to learn from.

While Motors is on, the console writes one line about 4 times a second (each time the brick
reports), plus a line for each event (Motors on and off, the steering search, the drive check,
tests), to pc/drives/<date>_<time>.jsonl: one JSON object per line, one file per Motors-on.

The files stay on this laptop (pc/drives/ is git-ignored). They hold no addresses or names: only
the controls, the robot's sizes, motor and sensor readings and the map's estimate of where it was.

Writing happens on its own thread, so a slow disk never holds up driving: lines that can't be
queued are dropped (and counted), never waited for.
"""
import json
import os
import queue
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
FOLDER = os.path.join(HERE, "drives")
FILE_MAX = 20 * 1024 * 1024    # bytes: a longer drive goes on in a new file
FOLDER_MAX = 300 * 1024 * 1024  # bytes: the oldest recordings go once there's more than this
QUEUE_MAX = 2000               # lines waiting to be written; more than this are dropped
LIST_S = 5.0                   # s: how often status() looks at the folder (the page asks 4 times a second)
FORMAT = 1                     # bump when the lines change in a way a reader must know about


class Recorder:
    def __init__(self, folder=FOLDER, file_max=FILE_MAX, folder_max=FOLDER_MAX, clock=time.time):
        self.folder, self.file_max, self.folder_max, self.clock = folder, file_max, folder_max, clock
        self.q = queue.Queue(QUEUE_MAX)
        self.lock = threading.Lock()
        self.name = None      # the file being written, while a drive is recorded
        self.header = None
        self.lines = 0        # lines in this drive
        self.dropped = 0      # lines that couldn't be queued, in this drive
        self.error = None
        self.t0 = None
        self.listed = (0.0, [], 0)  # (when, files, bytes): the folder is listed at most every LIST_S
        threading.Thread(target=self._write, name="recorder", daemon=True).start()

    # ---------- called from the console's threads: never block ----------
    def start(self, header):
        """A drive begins (Motors on). header: what stays the same during it (controls, sizes...)."""
        now = self.clock()
        name = time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(now)) + ".jsonl"
        with self.lock:
            self.name, self.header, self.lines, self.dropped, self.t0 = name, header, 0, 0, now
        self._put(("open", name, dict(header, kind="start", format=FORMAT, at=round(now, 3))))

    def stop(self, why):
        with self.lock:
            name, self.name = self.name, None
        if name:
            self._put(("line", name, {"kind": "stop", "why": why, "t": self._t()}))
            self._put(("close", name, None))

    def event(self, what, **info):
        self.line(dict(info, kind="event", what=what))

    def line(self, d):
        with self.lock:
            name = self.name
        if name:
            self._put(("line", name, dict(d, t=self._t())))

    def _t(self):
        return round(self.clock() - (self.t0 or self.clock()), 3)  # seconds since Motors on

    def _put(self, item):
        try:
            self.q.put_nowait(item)
            if item[0] == "line":
                with self.lock:
                    self.lines += 1
        except queue.Full:
            with self.lock:
                self.dropped += 1

    def status(self):
        """For the page: whether a drive is being recorded, and how much is kept."""
        at, files, size = self.listed
        if time.monotonic() - at > LIST_S:
            files, size = self._files()
            self.listed = (time.monotonic(), files, size)
        with self.lock:
            return {"now": self.name, "lines": self.lines, "dropped": self.dropped, "error": self.error,
                    "files": len(files), "bytes": size}

    def _files(self):
        try:
            names = sorted(n for n in os.listdir(self.folder) if n.endswith(".jsonl"))
        except OSError:
            return [], 0
        sizes = []
        for n in names:
            try:
                sizes.append((n, os.path.getsize(os.path.join(self.folder, n))))
            except OSError:
                pass
        return sizes, sum(s for _, s in sizes)

    # ---------- the writer thread ----------
    def _write(self):
        f, name, part, written = None, None, 0, 0
        while True:
            what, item_name, d = self.q.get()
            try:
                if what == "open":
                    if f:
                        f.close()
                    os.makedirs(self.folder, exist_ok=True)
                    self._prune()
                    name, part, written = item_name, 0, 0
                    f = open(os.path.join(self.folder, name), "w", encoding="utf-8", newline="\n")
                    header = d
                    written += f.write(json.dumps(d, separators=(",", ":")) + "\n")
                elif what == "line" and f and item_name == name:
                    if written > self.file_max:  # a long drive: go on in a new file, with the same header
                        f.close()
                        part += 1
                        f = open(os.path.join(self.folder, f"{name[:-6]}_{part}.jsonl"), "w",
                                 encoding="utf-8", newline="\n")
                        written = f.write(json.dumps(dict(header, part=part), separators=(",", ":")) + "\n")
                    written += f.write(json.dumps(d, separators=(",", ":")) + "\n")
                    if self.q.empty():
                        f.flush()
                elif what == "close" and f and item_name == name:
                    f.close()
                    f, name = None, None
                if what != "line":
                    self.listed = (0.0, [], 0)  # a file opened or closed: list the folder afresh
                with self.lock:
                    self.error = None
            except (OSError, TypeError, ValueError) as e:
                with self.lock:
                    self.error = f"Couldn't write the drive recording: {e}"
                if f:
                    try:
                        f.close()
                    except OSError:
                        pass
                f, name = None, None

    def _prune(self):
        """Deletes the oldest recordings while the folder is over its size."""
        files, size = self._files()
        for n, s in files:
            if size <= self.folder_max:
                break
            try:
                os.remove(os.path.join(self.folder, n))
                size -= s
            except OSError:
                pass

    def flush(self, timeout=2.0):
        """Waits until everything queued has been written (for tests)."""
        end = time.monotonic() + timeout
        while not self.q.empty() and time.monotonic() < end:
            time.sleep(0.01)
        time.sleep(0.05)
