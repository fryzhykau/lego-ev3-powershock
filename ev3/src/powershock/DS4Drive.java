package powershock;

import java.io.FileOutputStream;
import java.io.IOException;

import lejos.hardware.Button;
import lejos.hardware.lcd.LCD;

/**
 * Direct Bluetooth variant: DS4 -> EV3 with no laptop in between, so no WiFi lag. The console
 * starts it with "Drive from the brick" (Controller page), after writing the controller's address
 * and your controls to CONFIG (see DirectMap). It can also be started from the leJOS menu, with
 * the address as the first argument or in CONFIG. Bluetooth must be on; then hold Share + PS.
 *
 * Safety, as with the laptop:
 *   - motors start off; Options switches them on, ✕ off again;
 *   - no report for 500 ms stops them, and switches them off until Options is pressed again;
 *   - ESCAPE on the brick exits.
 * No obstacle brake or map here: those run on the laptop.
 *
 * Over WiFi, it still sends the receiver's status lines on port 5000 (StatusServer), with the
 * controller's state added (" ds=driving"), so the console's map, battery and sensors keep working;
 * nothing from the network moves a motor. Also writes what it's doing to STATUS ("state<TAB>detail"), for the console to show.
 */
public final class DS4Drive {
    static final String DS4_MAC = "00:00:00:00:00:00"; // or put your controller's address here
    static final String CONFIG = "/home/lejos/programs/powershock-direct.cfg";
    static final String STATUS = "/tmp/powershock-direct.txt";
    static final long WATCHDOG_MS = 500;

    private static volatile DS4State state;
    private static volatile long lastReportAt;
    private static volatile boolean linked;
    private static volatile String problem = "";

    public static void main(String[] args) throws Exception {
        if (!OneCopy.claim()) {
            System.err.println("PowerShock is already running");
            return;
        }
        PortWatch.prime(); // read every port while it's still free, before the motors claim them
        DirectMap map = DirectMap.load(args.length > 1 ? args[1] : CONFIG);
        String mac = args.length > 0 ? args[0] : map.controller != null ? map.controller : DS4_MAC;
        Drive drive = new Drive();

        LCD.clear();
        LCD.drawString("PowerShock BT " + Version.get(), 0, 0);
        LCD.drawString(mac, 0, 1);
        LCD.drawString("ESC = exit", 0, 7);
        if (mac.equals(DS4_MAC)) {
            status("error", "No controller address. Start this from the console's Controller page.");
            LCD.drawString(pad("no controller"), 0, 3);
            Button.ESCAPE.waitForPressAndRelease();
            return;
        }

        final DS4 ds4 = new DS4(mac);
        Thread reader = new Thread(new Runnable() {
            public void run() {
                readLoop(ds4);
            }
        }, "ds4");
        reader.setDaemon(true);
        reader.start();
        // the console still watches over WiFi: battery, ports, motor angles, sensors and signal for its map
        final Sensors sensors = new Sensors();
        Thread sense = new Thread(sensors, "sensors");
        sense.setDaemon(true);
        sense.start();
        final WifiRoam wifi = new WifiRoam();
        Thread roam = new Thread(wifi, "wifi");
        roam.setDaemon(true);
        roam.start();
        StatusServer watch = null;
        try {
            watch = new StatusServer(DS4Receiver.PORT);
        } catch (IOException e) {
            // port in use: drive anyway, without the console watching
        }

        boolean armed = false, optionsWas = true; // Options must be pressed afresh
        long lastRefresh = 0, last = System.currentTimeMillis(), lastStatus = 0;
        String shown = null;
        String shownPorts = null;
        try {
            while (!Button.ESCAPE.isDown()) {
                long now = System.currentTimeMillis();
                if (now - lastRefresh >= 250) {
                    lastRefresh = now;
                    drive.refresh(); // claim motors as they get plugged in
                }
                DS4State s = state;
                boolean fresh = s != null && now - lastReportAt < WATCHDOG_MS;
                if (!fresh) {
                    armed = false; // a dropped controller switches motors off, as a dropped link does
                    optionsWas = true;
                } else {
                    if (s.cross) {
                        armed = false;
                    } else if (s.options && !optionsWas) {
                        armed = true;
                    }
                    optionsWas = s.options;
                }
                map.step(armed ? s : null, (now - last) / 1000.0, armed && s.circle);
                last = now;
                for (int i = 0; i < 4; i++) {
                    // motors off: every port is left alone, steering too, as with the laptop
                    drive.command(i, armed ? map.out[i] : '-', map.a[i], map.b[i]);
                    if (armed && map.out[i] == 's' && map.a[i] != 0) {
                        DS4Receiver.movingAt = now; // WiFi only looks for a better network while standing still
                    }
                }
                String st = armed ? "driving" : fresh ? "connected" : linked ? "quiet" : "waiting";
                String detail = armed ? "Motors on. ✕ switches them off."
                        : fresh ? "Controller connected. Press Options to switch motors on."
                        : linked ? "The controller went quiet: motors off."
                        : "Hold Share + PS on the controller." + (problem.length() > 0 ? " Last try: " + problem : "");
                if (!st.equals(shown) || (st.equals("waiting") && !detail.equals(shownDetail))) {
                    shown = st;
                    shownDetail = detail;
                    status(st, detail);
                    LCD.drawString(pad(armed ? "MOTORS ON" : fresh ? "Options=motors on" : linked ? "quiet" : "Share+PS to pair"), 0, 3);
                }
                if (watch != null && now - lastStatus >= DS4Receiver.TELEMETRY_MS) {
                    lastStatus = now;
                    String err = st.equals("waiting") ? errno(problem) : "";
                    watch.publish("T " + PortWatch.snapshot() + drive.telemetry() + sensors.telemetry() + wifi.telemetry()
                            + " ds=" + st + (err.length() > 0 ? ":" + err : "") + "\n");
                }
                String ports = map.out[0] + "" + map.a[0] + " " + map.out[1] + map.a[1] + " " + map.out[2] + map.a[2] + " " + map.out[3] + map.a[3];
                if (shownPorts == null || !ports.equals(shownPorts)) { // only redraw what changed
                    shownPorts = ports;
                    LCD.drawString(pad(ports), 0, 5);
                }
                Thread.sleep(20);
            }
        } finally {
            status("stopped", "");
            if (watch != null) {
                watch.close();
            }
            sensors.stop();
            wifi.stop();
            drive.close();
            ds4.close();
        }
    }

    private static String shownDetail = "";

    private static void readLoop(DS4 ds4) {
        while (true) {
            try {
                ds4.connect();
                problem = "";
                linked = true;
                long lastSeen = System.currentTimeMillis();
                while (System.currentTimeMillis() - lastSeen < WATCHDOG_MS) {
                    DS4State s = ds4.read();
                    if (s != null) {
                        state = s;
                        lastSeen = System.currentTimeMillis();
                        lastReportAt = lastSeen;
                    }
                }
            } catch (DS4.DS4Exception e) {
                problem = e.getMessage();
                sleep(1000);
            } finally {
                linked = false;
                ds4.close();
            }
        }
    }

    /** The number from "... errno 112", or "". */
    static String errno(String problem) {
        int i = problem.lastIndexOf("errno ");
        if (i < 0) {
            return "";
        }
        String n = problem.substring(i + 6).trim();
        return n.matches("\\d{1,4}") ? n : "";
    }

    /** For the console: one line, replaced each time. */
    private static void status(String state, String detail) {
        FileOutputStream f = null;
        try {
            f = new FileOutputStream(STATUS);
            f.write((state + "\t" + detail + "\n").getBytes("UTF-8"));
        } catch (IOException ignored) {
            // the screen still says it
        } finally {
            if (f != null) {
                try {
                    f.close();
                } catch (IOException ignored) {
                }
            }
        }
    }

    private static void sleep(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException ignored) {
        }
    }

    private static String pad(String s) {
        if (s.length() > 18) {
            return s.substring(0, 18);
        }
        StringBuilder b = new StringBuilder(s);
        while (b.length() < 18) {
            b.append(' ');
        }
        return b.toString();
    }
}
