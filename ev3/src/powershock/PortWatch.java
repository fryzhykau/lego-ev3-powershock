package powershock;

import lejos.hardware.Battery;
import lejos.internal.ev3.EV3AnalogPort;

/**
 * Live port and battery readings, cheap enough to poll several times a second.
 *
 * leJOS keeps the EV3's port detection (the kernel's "DCM" connection manager) in
 * shared memory, read by protected static methods on EV3AnalogPort. Subclassing it
 * lets us read those directly, even on ports a motor object already holds. Free ports
 * are kept open in detect mode (watch()), because on some bricks detection stops on a
 * port that's let go. Each port reports two numbers:
 *   connection: 125 tacho motor, 122 EV3 UART sensor, 121 EV3 analog (touch),
 *               119/118/120 NXT sensors, 126 nothing, ...
 *   device type: 7 large motor, 8 medium motor, 16 EV3 touch, 29 color,
 *               30 ultrasonic, 32 gyro, 33 infrared, 126 none, ...
 */
public final class PortWatch extends EV3AnalogPort {
    static final int CONN_TACHO = 125;
    static final int TYPE_LARGE = 7;
    static final int TYPE_MEDIUM = 8;

    /** {connection, device type} for motor port 0..3 (A..D): live if free, else as last seen. */
    static int[] motorCodes(int i) {
        int conn = getMotorPortType(i);
        int typ = getMotorType(i);
        if (conn == 0 && typ == 0 && lastFree[i] != null) {
            return lastFree[i];
        }
        return new int[] {conn, typ};
    }

    /** {connection, device type} for sensor port 0..3 (1..4): live if free, else as last seen. */
    static int[] sensorCodes(int i) {
        int conn = getPortType(i);
        int typ = getAnalogSensorType(i);
        if (conn == 0 && typ == 0 && lastFree[4 + i] != null) {
            return lastFree[4 + i];
        }
        return new int[] {conn, typ};
    }

    /** Last reading taken while a port was free; see snapshot(). */
    private static final int[][] lastFree = new int[8][];

    private PortWatch() {
    }

    /** Diagnostic: prints a few readings with no ports opened. jrun -cp powershock-wifi.jar powershock.PortWatch */
    public static void main(String[] args) throws InterruptedException {
        prime();
        for (int i = 0; i < 6; i++) {
            System.out.println(snapshot());
            Thread.sleep(700);
        }
    }

    private static final lejos.hardware.port.Port[] PORTS = {
        lejos.hardware.port.MotorPort.A, lejos.hardware.port.MotorPort.B,
        lejos.hardware.port.MotorPort.C, lejos.hardware.port.MotorPort.D,
        lejos.hardware.port.SensorPort.S1, lejos.hardware.port.SensorPort.S2,
        lejos.hardware.port.SensorPort.S3, lejos.hardware.port.SensorPort.S4};
    /** Detect-mode handles on the ports nothing else uses (index 0..3 = A..D, 4..7 = 1..4). */
    private static final lejos.hardware.port.ConfigurationPort[] watching =
            new lejos.hardware.port.ConfigurationPort[PORTS.length];
    /**
     * How long the connection manager may take to identify a device after a port is put in
     * detect mode. Some bricks take about 2 s (leJOS's own DeviceIdentifier allows 2 s).
     */
    private static final long DETECT_MS = 2500;

    /**
     * Call once before opening any motors. Puts every port in detect mode (this also switches
     * detection back on after a program that was killed) and waits until the connection manager
     * has had time to identify what's plugged in, so motors and sensors are found at start-up.
     */
    public static void prime() {
        for (int i = 0; i < PORTS.length; i++) {
            watch(i);
        }
        try {
            Thread.sleep(DETECT_MS);
        } catch (InterruptedException ignored) {
        }
        snapshot();
    }

    /**
     * Keeps port idx in detect mode while nothing else uses it. On some bricks a port that's
     * let go keeps its last reading and stops noticing plug-ins, so free ports stay held.
     */
    static synchronized void watch(int idx) {
        if (watching[idx] != null) {
            return;
        }
        try {
            watching[idx] = PORTS[idx].open(lejos.hardware.port.ConfigurationPort.class);
        } catch (RuntimeException e) {
            watching[idx] = null; // in use by this program; we'll read whatever it reports
        }
    }

    /** Lets go of port idx just before a motor or sensor opens it. */
    static synchronized void release(int idx) {
        lejos.hardware.port.ConfigurationPort c = watching[idx];
        watching[idx] = null;
        if (c != null) {
            c.close();
        }
    }

    /**
     * leJOS turns the connection manager off for ports a program opens; they then read 0.
     * For those we report the last reading from before the port was opened, with "h"
     * (held) appended, e.g. "B=125:7h".
     */
    private static String codes(int idx, int conn, int typ) {
        if (conn == 0 && typ == 0) {
            int[] last = lastFree[idx];
            return last == null ? "0:0h" : last[0] + ":" + last[1] + "h";
        }
        lastFree[idx] = new int[] {conn, typ};
        return conn + ":" + typ;
    }

    /** "8.61 0.162 0.000 A=126:126 B=125:7 ... 4=126:126" */
    public static String snapshot() {
        StringBuilder b = new StringBuilder();
        b.append(fmt(Battery.getVoltage(), 2)).append(' ')
                .append(fmt(Battery.getBatteryCurrent(), 3)).append(' ')
                .append(fmt(Battery.getMotorCurrent(), 3));
        char[] motors = {'A', 'B', 'C', 'D'};
        for (int i = 0; i < 4; i++) {
            b.append(' ').append(motors[i]).append('=').append(codes(i, getMotorPortType(i), getMotorType(i)));
        }
        for (int i = 0; i < 4; i++) {
            b.append(' ').append(i + 1).append('=').append(codes(4 + i, getPortType(i), getAnalogSensorType(i)));
        }
        return b.toString();
    }

    private static String fmt(float v, int decimals) {
        // String.format is slow on the EV3's JVM; this is called 4 times a second.
        long scale = decimals == 2 ? 100 : 1000;
        long n = Math.round(v * scale);
        String s = Long.toString(Math.abs(n) / scale) + "." + pad(Math.abs(n) % scale, decimals);
        return n < 0 ? "-" + s : s;
    }

    private static String pad(long v, int width) {
        String s = Long.toString(v);
        while (s.length() < width) {
            s = "0" + s;
        }
        return s;
    }
}
