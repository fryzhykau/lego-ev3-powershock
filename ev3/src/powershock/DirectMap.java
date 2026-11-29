package powershock;

import java.io.BufferedReader;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStreamReader;

/**
 * The console's controls mapping (pc/mapping.py, Mapper) on the brick, for driving straight from
 * the controller with no laptop. Pure logic, no leJOS imports. Keep it in step with mapping.py.
 *
 * The console writes the mapping as lines before it starts the program (pc/ev3_brick.py,
 * direct_config). Without that file the controls are mapping.py's tank preset.
 *   controller AA:BB:CC:DD:EE:FF
 *   sticks <deadzone %> <curve %>
 *   stick <lx|ly|rx|ry> <offset> <lo> <hi>
 *   drive <throttle axis> <steer axis> <turn %>
 *   speed <base %> <boost axis>
 *   port <A-D> off
 *   port <A-D> drive <left|right> <invert 0|1> <max %> <smooth s>
 *   port <A-D> speed <axis> <invert> <max %> <smooth s>
 *   port <A-D> position <axis> <invert> <range °> <speed %> <smooth s>
 *   port <A-D> follow <leader A-D> <invert>
 *   centre <A-D> <°>    where a steering motor stood, from its centre, when the program started
 */
final class DirectMap {
    static final String[] AXES = {"LX", "LY", "RX", "RY", "L2", "R2", "R2-L2", "none"};
    static final int NONE = 7;

    String controller;
    final char[] mode = {'d', 'd', 'd', 'o'}; // o off, d drive, s speed, p position, f follow
    final int[] input = {3, 0, 0, 0};
    final boolean[] invert = new boolean[4];
    final boolean[] rightSide = {false, false, true, false};
    final double[] max = {100, 100, 100, 100};
    final double[] range = {45, 45, 45, 45};
    final int[] speed = {60, 60, 60, 60};
    final double[] smooth = new double[4];
    final int[] leader = {-1, -1, -1, -1};
    final double[] centre = new double[4];
    int throttle = 1, steer = 0, boost = 5;
    double turn = 100, base = 50, deadzone = 8, curve = 0;
    final double[] offset = new double[4];
    final double[] lo = {-1, -1, -1, -1};
    final double[] hi = {1, 1, 1, 1};

    /** The smoothed value per port: speed %, or angle for a position port. */
    final double[] value = new double[4];
    /** This tick's commands: '-', 's' (a = %) or 'p' (a = angle from where the program started, b = speed %). */
    final char[] out = {'-', '-', '-', '-'};
    final int[] a = new int[4];
    final int[] b = new int[4];

    DirectMap() {
        mode[0] = 's'; // the tank preset: A speed on RY, B left and C right drive, D off
    }

    static DirectMap load(String path) {
        DirectMap m = new DirectMap();
        BufferedReader r = null;
        try {
            r = new BufferedReader(new InputStreamReader(new FileInputStream(path), "US-ASCII"));
            String l;
            int n = 0;
            while ((l = r.readLine()) != null && n++ < 64) {
                try {
                    m.line(l.trim());
                } catch (RuntimeException ignored) {
                    // one bad line leaves that setting as it was
                }
            }
        } catch (IOException e) {
            // no file: the tank preset
        } finally {
            if (r != null) {
                try {
                    r.close();
                } catch (IOException ignored) {
                }
            }
        }
        return m;
    }

    void line(String l) {
        String[] p = l.split("\\s+");
        if (p[0].equals("controller") && p.length == 2 && p[1].matches("([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}")) {
            controller = p[1];
        } else if (p[0].equals("sticks") && p.length == 3) {
            deadzone = num(p[1], 0, 40);
            curve = num(p[2], 0, 100);
        } else if (p[0].equals("stick") && p.length == 5) {
            int i = indexOf(new String[] {"lx", "ly", "rx", "ry"}, p[1]);
            offset[i] = num(p[2], -0.3, 0.3);
            lo[i] = num(p[3], -1, offset[i] - 0.3);
            hi[i] = num(p[4], offset[i] + 0.3, 1);
        } else if (p[0].equals("drive") && p.length == 4) {
            throttle = axis(p[1]);
            steer = axis(p[2]);
            turn = num(p[3], 0, 100);
        } else if (p[0].equals("speed") && p.length == 3) {
            base = num(p[1], 10, 100);
            boost = axis(p[2]);
        } else if (p[0].equals("centre") && p.length == 3) {
            centre[port(p[1])] = num(p[2], -720, 720);
        } else if (p[0].equals("port") && p.length >= 3) {
            int i = port(p[1]);
            String kind = p[2];
            if (kind.equals("off")) {
                mode[i] = 'o';
            } else if (kind.equals("drive") && p.length == 7) {
                rightSide[i] = p[3].equals("right");
                invert[i] = p[4].equals("1");
                max[i] = num(p[5], 0, 100);
                smooth[i] = num(p[6], 0, 3);
                mode[i] = 'd';
            } else if (kind.equals("speed") && p.length == 7) {
                input[i] = axis(p[3]);
                invert[i] = p[4].equals("1");
                max[i] = num(p[5], 0, 100);
                smooth[i] = num(p[6], 0, 3);
                mode[i] = 's';
            } else if (kind.equals("position") && p.length == 8) {
                input[i] = axis(p[3]);
                invert[i] = p[4].equals("1");
                range[i] = num(p[5], 5, 720);
                speed[i] = (int) num(p[6], 5, 100);
                smooth[i] = num(p[7], 0, 3);
                mode[i] = 'p';
            } else if (kind.equals("follow") && p.length == 5) {
                leader[i] = port(p[3]);
                invert[i] = p[4].equals("1");
                mode[i] = 'f';
            }
        }
    }

    /** One stick axis, raw -1..1 -> calibrated, dead-zoned and shaped -1..1 (mapping.stick). */
    double stick(int i, double raw) {
        double v = Math.max(-1, Math.min(1, raw)) - offset[i];
        v = v > 0 ? v / (hi[i] - offset[i]) : v < 0 ? v / (offset[i] - lo[i]) : 0;
        v = Math.max(-1, Math.min(1, v));
        double dz = deadzone / 100.0;
        double m = Math.abs(v);
        if (m <= dz) {
            return 0;
        }
        double t = (m - dz) / (1 - dz);
        double k = curve / 100.0;
        t = (1 - k) * t + k * t * t * t;
        return v > 0 ? t : -t;
    }

    /** mapping.read_axis: sticks up are positive here. */
    double axisValue(int ax, DS4State s) {
        switch (ax) {
            case 0: return stick(0, s.lx);
            case 1: return -stick(1, s.ly);
            case 2: return stick(2, s.rx);
            case 3: return -stick(3, s.ry);
            case 4: return Math.max(0, Math.min(1, s.l2));
            case 5: return Math.max(0, Math.min(1, s.r2));
            case 6: return Math.max(-1, Math.min(1, s.r2 - s.l2));
            default: return 0;
        }
    }

    /**
     * One tick (mapping.Mapper.step). s null means no input: speed ports stop at once and steering
     * holds its angle. hand is the handbrake: driving ports get 0 while it's held.
     */
    void step(DS4State s, double dt, boolean hand) {
        double scale = 0, left = 0, right = 0;
        if (s != null) {
            double bo = boost != NONE ? axisValue(boost, s) : 0;
            scale = (base + (100 - base) * Math.max(0, bo)) / 100;
            double thr = axisValue(throttle, s);
            double st = axisValue(steer, s) * turn / 100;
            left = thr + st;
            right = thr - st;
            double n = Math.max(1, Math.max(Math.abs(left), Math.abs(right)));
            left /= n;
            right /= n;
        }
        for (int i = 0; i < 4; i++) {
            char md = mode[i];
            out[i] = '-';
            if (md == 'o' || md == 'f') {
                continue;
            }
            double sign = invert[i] ? -1 : 1;
            double goal;
            double full = md == 'p' ? range[i] : 100;
            if (s == null) {
                goal = md == 'p' ? value[i] : 0;
                if (md != 'p') {
                    value[i] = 0; // stopping is immediate
                }
            } else {
                if (md == 'd') {
                    goal = sign * (rightSide[i] ? right : left) * scale * max[i];
                } else if (md == 's') {
                    goal = sign * axisValue(input[i], s) * scale * max[i];
                } else {
                    goal = sign * axisValue(input[i], s) * range[i];
                }
                if (smooth[i] > 0 && dt > 0) {
                    double stp = full / smooth[i] * dt;
                    value[i] += Math.max(-stp, Math.min(stp, goal - value[i]));
                } else {
                    value[i] = goal;
                }
            }
            if (md == 'p') {
                out[i] = 'p';
                a[i] = (int) Math.round(value[i]);
                b[i] = speed[i];
            } else {
                out[i] = 's';
                a[i] = s != null && hand ? 0 : (int) Math.round(Math.max(-100, Math.min(100, value[i])));
            }
        }
        // followers get exactly what their leader got, after its smoothing: never out of step
        for (int i = 0; i < 4; i++) {
            int ld = leader[i];
            if (mode[i] == 'f' && ld >= 0 && out[ld] != '-') {
                int sign = invert[i] ? -1 : 1;
                out[i] = out[ld];
                a[i] = a[ld] * sign;
                b[i] = b[ld];
            }
        }
        for (int i = 0; i < 4; i++) {
            if (out[i] == 'p') {
                a[i] -= (int) Math.round(centre[i]); // the motor's count started where it stood, not at centre
            }
        }
    }

    private static int axis(String s) {
        return indexOf(AXES, s);
    }

    private static int port(String s) {
        if (s.length() != 1 || s.charAt(0) < 'A' || s.charAt(0) > 'D') {
            throw new IllegalArgumentException("port " + s);
        }
        return s.charAt(0) - 'A';
    }

    private static int indexOf(String[] all, String s) {
        for (int i = 0; i < all.length; i++) {
            if (all[i].equals(s)) {
                return i;
            }
        }
        throw new IllegalArgumentException(s);
    }

    private static double num(String s, double lo, double hi) {
        double v = Double.parseDouble(s);
        if (Double.isNaN(v)) {
            throw new IllegalArgumentException(s);
        }
        return Math.max(lo, Math.min(hi, v));
    }
}
