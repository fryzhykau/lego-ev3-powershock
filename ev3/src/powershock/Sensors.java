package powershock;

import lejos.hardware.port.Port;
import lejos.hardware.port.SensorPort;
import lejos.hardware.port.UARTPort;
import lejos.hardware.sensor.EV3ColorSensor;
import lejos.hardware.sensor.EV3GyroSensor;
import lejos.hardware.sensor.EV3IRSensor;
import lejos.hardware.sensor.EV3UltrasonicSensor;
import lejos.hardware.sensor.SensorModes;
import lejos.robotics.SampleProvider;

/**
 * Reads the EV3 sensors the console uses for its live map, on its own thread, so a slow
 * sensor can never hold up driving. Sensors are opened once they are detected and read
 * about 20 times a second; the latest readings are appended to the status line:
 *   " s1=ir:37"   infrared, proximity 0..100 (100 = nothing in range)
 *   " s2=us:123"  ultrasonic, distance in cm (255 = nothing in range)
 *   " s3=col:5"   colour sensor, leJOS colour ID (-1 none, 0 red, 1 green, 2 blue, 3 yellow, 6 white, 7 black, 13 brown)
 *   " s4=gy:-45"  gyro, angle in degrees since it was opened
 *   " q2=us"      a sensor that is open but has sent nothing for QUIET_MS (unplugged?): no reading
 * Touch and NXT sensors are left alone.
 *
 * An unplugged sensor doesn't make leJOS fail: it keeps returning the last value. So a reading
 * only counts while the sensor is still sending (UartWatch); otherwise the console must not
 * mistake the last distance for a current one. leJOS sets the sensor up again once it's back.
 */
final class Sensors implements Runnable {
    static final int CONN_UART = 122;
    static final int TYPE_COLOR = 29, TYPE_US = 30, TYPE_GYRO = 32, TYPE_IR = 33;
    private static final Port[] PORTS = {SensorPort.S1, SensorPort.S2, SensorPort.S3, SensorPort.S4};
    private static final long RETRY_MS = 3000;
    /** A sensor that has sent nothing for this long is reported as quiet, with no reading. */
    static final long QUIET_MS = 500;

    private final SensorModes[] open = new SensorModes[4];
    private final SampleProvider[] mode = new SampleProvider[4];
    private final String[] kind = new String[4];
    private final long[] retryAt = new long[4];
    private final float[] sample = new float[4];
    /** The newest reading's index last seen on each port, and when it last moved on. */
    private final int[] seenIdx = new int[4];
    private final long[] seenAt = new long[4];
    private volatile String line = "";
    private volatile boolean running = true;

    /** Latest readings, e.g. " s3=col:5 s4=ir:37" (empty if none). */
    String telemetry() {
        return line;
    }

    void stop() {
        running = false;
    }

    public void run() {
        while (running) {
            StringBuilder b = new StringBuilder();
            long now = System.currentTimeMillis();
            for (int i = 0; i < 4; i++) {
                try {
                    if (open[i] == null && now >= retryAt[i]) {
                        tryOpen(i, now);
                    }
                    if (mode[i] != null) {
                        mode[i].fetchSample(sample, 0);
                        int idx = UartWatch.newest(i);
                        if (idx != seenIdx[i]) {
                            seenIdx[i] = idx;
                            seenAt[i] = now;
                        }
                        if (now - seenAt[i] <= QUIET_MS) {
                            b.append(" s").append(i + 1).append('=').append(kind[i]).append(':').append(value(i, sample[0]));
                        } else {
                            b.append(" q").append(i + 1).append('=').append(kind[i]);
                        }
                    }
                } catch (Throwable e) {
                    close(i); // unplugged or misbehaving: try again later
                    PortWatch.watch(4 + i);
                    retryAt[i] = now + RETRY_MS;
                }
            }
            line = b.toString();
            try {
                Thread.sleep(50);
            } catch (InterruptedException e) {
                break;
            }
        }
        for (int i = 0; i < 4; i++) {
            close(i);
        }
    }

    /** A port whose sensor said it's one the map doesn't use: left alone until it's unplugged. */
    private final boolean[] ignored = new boolean[4];

    /**
     * Which sensor this is, from the name of its first mode ("IR-PROX", "COL-REFLECT",
     * "US-DIST-CM", "GYRO-ANG"), or 0 if it's none the map uses.
     */
    static int typeOf(String name) {
        if (name == null) {
            return 0;
        }
        if (name.startsWith("IR-")) {
            return TYPE_IR;
        }
        if (name.startsWith("COL-")) {
            return TYPE_COLOR;
        }
        if (name.startsWith("US-")) {
            return TYPE_US;
        }
        if (name.startsWith("GYRO") || name.startsWith("GYR-")) {
            return TYPE_GYRO;
        }
        return 0;
    }

    /**
     * Opens the sensor on port i. Under leJOS the brick's port detection leaves the type of EV3
     * sensors unknown (125), so the sensor itself is asked its name, on a port that then stays
     * open for it: each port is opened once per plug-in, never opened and closed over and over.
     */
    private void tryOpen(int i, long now) {
        int[] c = PortWatch.sensorCodes(i);
        if (c[0] != CONN_UART) {
            ignored[i] = false; // unplugged: a new sensor gets asked again
            return;
        }
        if (ignored[i]) {
            return;
        }
        int type = c[1];
        UARTPort u = null;
        PortWatch.release(4 + i);
        try {
            if (type != TYPE_IR && type != TYPE_COLOR && type != TYPE_US && type != TYPE_GYRO) {
                u = PORTS[i].open(UARTPort.class);
                String name = u.initialiseSensor(0) ? u.getModeName(0) : null;
                type = typeOf(name);
                if (type == 0) {
                    u.close();
                    u = null;
                    if (name != null) {
                        // a sensor the map doesn't use: the port is left as it is, so it isn't asked again
                        ignored[i] = true;
                    } else {
                        retryAt[i] = now + RETRY_MS; // still starting up
                        PortWatch.watch(4 + i); // keep detecting, in case it's unplugged meanwhile
                    }
                    return;
                }
            }
            switch (type) {
                case TYPE_IR: {
                    EV3IRSensor s = u != null ? new EV3IRSensor(u) : new EV3IRSensor(PORTS[i]);
                    open[i] = s;
                    mode[i] = s.getDistanceMode();
                    kind[i] = "ir";
                    break;
                }
                case TYPE_COLOR: {
                    EV3ColorSensor s = u != null ? new EV3ColorSensor(u) : new EV3ColorSensor(PORTS[i]);
                    open[i] = s;
                    mode[i] = s.getColorIDMode();
                    kind[i] = "col";
                    break;
                }
                case TYPE_US: {
                    EV3UltrasonicSensor s = u != null ? new EV3UltrasonicSensor(u) : new EV3UltrasonicSensor(PORTS[i]);
                    open[i] = s;
                    mode[i] = s.getDistanceMode();
                    kind[i] = "us";
                    break;
                }
                default: {
                    EV3GyroSensor s = u != null ? new EV3GyroSensor(u) : new EV3GyroSensor(PORTS[i]);
                    open[i] = s;
                    mode[i] = s.getAngleMode();
                    kind[i] = "gy";
                    break;
                }
            }
            seenIdx[i] = UartWatch.newest(i);
            seenAt[i] = now;
        } catch (RuntimeException e) {
            if (u != null && open[i] == null) {
                u.close();
            }
            throw e;
        }
    }

    private String value(int i, float v) {
        if ("us".equals(kind[i])) {
            // metres, Infinity when nothing is in range
            return Float.isInfinite(v) || Float.isNaN(v) || v > 2.55f ? "255" : Integer.toString(Math.round(v * 100));
        }
        if (Float.isNaN(v) || Float.isInfinite(v)) {
            return "ir".equals(kind[i]) ? "100" : "0";
        }
        return Integer.toString(Math.round(v));
    }

    private void close(int i) {
        SensorModes s = open[i];
        open[i] = null;
        mode[i] = null;
        kind[i] = null;
        if (s instanceof java.io.Closeable) {
            try {
                ((java.io.Closeable) s).close();
            } catch (Throwable ignored) {
            }
        }
    }
}
