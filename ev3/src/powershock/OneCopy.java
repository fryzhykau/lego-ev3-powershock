package powershock;

import java.io.IOException;
import java.net.InetAddress;
import java.net.ServerSocket;

/**
 * Only one PowerShock program may drive the motors at a time. Each one holds this local port while it
 * runs. A second copy (say, a start the leJOS menu carried out late, after the console had already
 * started one with jrun) can't take it, and quits before it touches a motor or the screen.
 */
final class OneCopy {
    static final int PORT = 5099;
    private static ServerSocket held; // kept open, and so held, until the program ends

    private OneCopy() {
    }

    static boolean claim() {
        try {
            held = new ServerSocket(PORT, 1, InetAddress.getByName("127.0.0.1"));
            return true;
        } catch (IOException e) {
            return false;
        }
    }
}
