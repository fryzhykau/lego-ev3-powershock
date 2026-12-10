package powershock;

import lejos.internal.ev3.EV3UARTPort;

/**
 * Tells whether an EV3 sensor is still sending. leJOS keeps, for each sensor port, the index of
 * the newest reading in shared memory, read here through a protected static field. The index
 * moves on with every reading the sensor sends (about 45 a second for the ultrasonic). An
 * unplugged sensor sends nothing, so the index stops. Meanwhile leJOS keeps returning the last
 * value, and the port's status byte still says "data ready" (checked on the brick).
 */
final class UartWatch extends EV3UARTPort {
    private UartWatch() {
    }

    /** Index of the newest reading on sensor port 0..3 (1..4); it changes whenever a reading arrives. */
    static int newest(int port) {
        synchronized (actual) {
            return actual.getShort(port * 2);
        }
    }
}
