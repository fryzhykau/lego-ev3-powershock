package powershock;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.ServerSocket;
import java.net.Socket;
import java.util.ArrayList;
import java.util.List;

/**
 * Status only, for the direct program (DS4Drive): while the controller drives the brick over
 * Bluetooth, the console still gets the same "V <version>" and "T ..." lines on port 5000 over
 * WiFi, for its map, battery and sensors. Anything sent here is read and thrown away: nothing
 * from the network moves a motor while the controller drives.
 *
 * Every connection gets the status (up to MAX_OPEN), so the console's scan can look without
 * pushing the console off. Writing happens on its own thread, so a stalled link can't hold up
 * the motors.
 */
final class StatusServer {
    static final int MAX_OPEN = 4;

    private final ServerSocket server;
    private final List<Socket> clients = new ArrayList<Socket>();
    private volatile String line = "";
    private volatile boolean running = true;

    StatusServer(int port) throws IOException {
        server = new ServerSocket(port);
        daemon(new Runnable() {
            public void run() {
                accept();
            }
        }, "status-accept");
        daemon(new Runnable() {
            public void run() {
                send();
            }
        }, "status-send");
    }

    /** The latest status line, with its newline; sent to everyone 4 times a second. */
    void publish(String l) {
        line = l;
    }

    void close() {
        running = false;
        try {
            server.close();
        } catch (IOException ignored) {
        }
        synchronized (clients) {
            for (Socket s : clients) {
                quietClose(s);
            }
            clients.clear();
        }
    }

    private void accept() {
        while (running) {
            try {
                final Socket s = server.accept();
                synchronized (clients) {
                    if (clients.size() >= MAX_OPEN) {
                        quietClose(s);
                        continue;
                    }
                }
                try {
                    s.setTcpNoDelay(true);
                    // the version first, before it's on the list the status lines go to
                    s.getOutputStream().write(("V " + Version.get() + "\n").getBytes("US-ASCII"));
                } catch (IOException e) {
                    quietClose(s);
                    continue;
                }
                synchronized (clients) {
                    clients.add(s);
                }
                daemon(new Runnable() {
                    public void run() {
                        drain(s);
                    }
                }, "status-read");
            } catch (Throwable e) {
                try {
                    Thread.sleep(200);
                } catch (InterruptedException ie) {
                    return;
                }
            }
        }
    }

    /** Reads and discards what the console sends, and notices when it goes. */
    private void drain(Socket s) {
        try {
            InputStream in = s.getInputStream();
            byte[] buf = new byte[256];
            while (running && in.read(buf) >= 0) {
                // nothing from the network drives here
            }
        } catch (Throwable ignored) {
            // dropped
        } finally {
            drop(s);
        }
    }

    private void send() {
        String last = null;
        while (running) {
            String l = line;
            if (l != last && l.length() > 0) {
                last = l;
                List<Socket> now;
                synchronized (clients) {
                    now = new ArrayList<Socket>(clients);
                }
                for (Socket s : now) {
                    try {
                        OutputStream out = s.getOutputStream();
                        out.write(l.getBytes("US-ASCII"));
                        out.flush();
                    } catch (Throwable e) {
                        drop(s);
                    }
                }
            }
            try {
                Thread.sleep(50);
            } catch (InterruptedException e) {
                return;
            }
        }
    }

    private void drop(Socket s) {
        synchronized (clients) {
            clients.remove(s);
        }
        quietClose(s);
    }

    private static void quietClose(Socket s) {
        try {
            s.close();
        } catch (IOException ignored) {
        }
    }

    private static void daemon(Runnable r, String name) {
        Thread t = new Thread(r, name);
        t.setDaemon(true);
        t.start();
    }
}
