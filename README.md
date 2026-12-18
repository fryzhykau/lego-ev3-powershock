# PowerShock

Drive a LEGO Mindstorms EV3 running leJOS with a PS4 DualShock 4 controller, from a local web console on your Windows laptop.

![The Robot page: the car drawn from above with each motor and sensor wired to its brick port, its sizes and stats, and a test panel for each motor](docs/screenshots/robot.png)

- **Plug and drive:** pair the controller with Windows, connect the brick over WiFi or Bluetooth, and drive.
- **Your robot, your controls:** choose which stick drives which motor. Each port gets two-wheel drive, speed, or a steering angle, with smoothing and a steering centre.
- **See what the brick sees:** the brick, its motors and sensors in 3D, live. Each motor can be tested on its own.
- **A live map:** the robot's infrared, ultrasonic, colour and gyro sensors build a 3D map of the room as you drive.
- **A camera, if you have a Raspberry Pi:** drive from the robot's point of view. Optionally, the laptop recognises people, cups, balls, pets and more in the video, live.
- **Built for a safe first drive:** Stop and a dropped link switch the motors off. After Stop, turn them on again when you're ready. After a stop nobody chose (a link drop, the page losing focus), they come back on by themselves once you let go of the sticks.
- **No hardware?** **Practice** mode runs a pretend brick on the laptop.

Current version: **0.7.0** (see [CHANGELOG.md](CHANGELOG.md)).

## How it works

```
DualShock 4 ──Bluetooth/USB──▶ Windows laptop ──WiFi or Bluetooth──▶ EV3 brick
                               browser page + console (Python)        powershock-wifi.jar (Java 7)
```

- **The browser page** reads the controller through the Gamepad API.
- **The console** (`pc/ev3_console.py`, Python standard library only) applies your controls 50 times a second and sends a command line for each motor port to the brick.
- **The brick program** drives the motors and reports battery, ports and motor angles back 4 times a second.

| | A. Through the laptop (recommended) | B. Controller straight to the brick (experimental) |
|---|---|---|
| Path | DS4 → Windows → console → WiFi/Bluetooth → EV3 | DS4 → EV3 over Bluetooth |
| EV3 program | `powershock-wifi.jar` (`DS4Receiver`) | `powershock-bt.jar` (`DS4Drive`) |
| Status | works; tested with a real DS4 and EV3 | untested; many controllers refuse an unpaired host |
| Uses | your controls, the obstacle brake, the map, the camera | your controls, no WiFi lag; the map and battery still over WiFi, no obstacle brake |

## You need

- **Windows 10 or 11** with Bluetooth. The console uses Windows' built-in OpenSSH client.
- **Python 3.9 or newer.** Nothing to install. Optional object recognition needs Python 3.10+ and three packages (see below).
- **A JDK, 17 or newer,** to build the brick program. It is found in `%USERPROFILE%\.jdks`, `JAVA_HOME` or on `PATH`.
- **A LEGO EV3 with a leJOS 0.9.1-beta SD card.** For WiFi you also need a supported USB dongle, e.g. Netgear WNA1100.
- **A DualShock 4**, and Chrome or Edge.

## Quick start

1. **Get three jars from your own leJOS SD card.**
   - The build needs `ev3classes.jar`, `jna.jar` and the Java 7 class library `rt7.jar`. They aren't in this repository: Oracle's Java runtime may not be redistributed, and leJOS and JNA have their own licences.
   - Copy the SD card's files to a folder that holds `lejosimage.bz2` and `ejre-7u60-*.tar.gz`, then run:
     ```powershell
     python pc\tools\extract_libs.py <that folder>
     ```
2. **Build the brick program:**
   ```powershell
   .\build.ps1
   ```
3. **Start the console:**
   ```powershell
   python pc\ev3_console.py
   ```
   It opens http://127.0.0.1:8765.
4. **Setup page, Connect:** connect the brick.
   - **Bluetooth:** pair the EV3 in Windows, then Devices and Printers → right-click EV3 → *Connect using* → *Access point*.
   - **WiFi:** connect over Bluetooth first, then **Set up WiFi**.
5. **Setup page, Program on the brick:** **Upload latest build**, then **Start**. Java takes about 30 seconds to start on the EV3.
6. **Controller page:** pair the DualShock 4 with Windows, then press any button with the console open.
7. **Driving page:** pick **Car**, **Tank** or **Fit to my motors**.
   - **Plugged in differently later, or rebuilt?** The console moves the jobs onto the motors that are plugged in, each with its own settings: steering to a medium motor, driving to the large ones, A before B. It does this when a motor your controls use isn't there but every job has a motor somewhere else. It also does it once for each newly plugged-in set of motors when jobs sit on the wrong kind, say the medium motor drives and a large one steers. A choice you make by hand afterwards stays. It waits until the motors have been the same for a moment and nobody has driven for 2 seconds, and says what moved above the brick. With a motor missing it changes nothing: a loose cable could otherwise turn the car's direction round. Check the direction once after a move, with the wheels off the ground.
8. **Top bar:** with a controller connected, slide the **Motors** slider (the power icon) to the right and drive. To use the keyboard, click the controller in the top bar and choose **Keyboard** first. The slider sets the same **Normal speed** as the Driving page. On a controller, **R2 is a throttle too**: it drives forward on top of the drive stick, and it still boosts the speed, so R2 pressed fully drives at full speed. After the motors switch on, or anything stops them, R2 drives only once it has been let go. It's left out when your controls give the triggers jobs of their own, and on the keyboard, where Shift only boosts. **Stop** (or Space, Esc, ✕ or Options on the controller) cancels driving, motor tests, and calibration. Turn **Motors** on again to move. When the motors switch off by themselves (the link drops, the page stalls or loses focus, the controller drops), they come back on by themselves within a minute, once all is well again and every stick, trigger and button is let go. Press Stop (or ✕) meanwhile to keep them off.
   - **The strip under the top bar** says what to do next, or what's wrong, on every page. The top bar itself shows icons and coloured dots; hover over one for the words.
   - **Handbrake:** hold ◯ (or F on the keyboard). The motors that drive brake while it's held, and the steering still works. Keep the throttle on and let go to power out of the slide: lock the rear wheels in a turn and the car swings round. The brick brakes for about a third of a second, then lets the wheels roll.
   - **Free roll:** turn on **Free roll** on the drive port's card (Driving page) to drive like a real car. Let go of the throttle and the car rolls on. Pull the stick the other way while it rolls and it brakes, harder the further you pull. Once it's stopped, centre the stick and pull again to reverse. Stop, the handbrake and the obstacle brake still work as before. It needs the brick program from this version.

The brick's battery shows top-left on the leJOS screen. A blinking number means it's low: charge first.

## The console

The menu has the pages you use while driving, then the setup and a tool:

- **Robot:** your robot drawn from above with each device wired to its port and how it's doing, its sizes and measured stats; the brick in 3D, live; the camera; and a test panel for each motor.
- **Driving:** the live map of what the sensors found, and how the robot drives: speed boost, the obstacle brake, the car's limits and each motor port.
- **Controller:** the DualShock in 3D, live, with what each stick and button does and what the brick gets; pairing, battery and stick calibration.
- **Pi:** the Raspberry Pi camera: whether it's live, how to set it up, and which object recognition model runs.
- **Setup:** connect the brick, put PowerShock on the brick, and check the brick.
- **Gearing:** a gear calculator.

It looks like a car's instrument cluster at night: a dark cabin, with the 3D brick, controller, map and camera in lit wells, and the EV3's own status-light colours for what's live. **Day look**, at the bottom of the menu, switches to a light version, and the console remembers your choice.

### Camera

Give the robot eyes: a Raspberry Pi with a camera rides on it and streams live video. The Robot page shows the video in its own **Camera** card, next to the brick, so you can drive from the robot's point of view.

- **On the Pi:** run `pi/powershock_cam.py`. It uses only the standard library and works with any Raspberry Pi OS camera tool.
- **In the console:** the **Pi** page takes the Pi's address and the access key it prints.
- **Setup guide:** [docs/CAMERA.md](docs/CAMERA.md) covers the SD card, connecting the camera, the access key and starting at boot.

![The Pi page: the camera live, with Colours set to No infrared filter; the object recognition model; and how to set up the Pi, with a 3D Raspberry Pi showing where each cable goes](docs/screenshots/pi.png)

### Object recognition (optional)

The laptop can recognise 80 kinds of everyday thing in the camera's video, and draw a box and a name around each, about 10 times a second. Turn it on with the **Recognise objects** button on the Camera view, or press **R**.

It's the one part of PowerShock that needs more than the standard library. Set it up once, with Python 3.10 or newer:

```powershell
python -m pip install -r pc\requirements-vision.txt
python pc\tools\get_model.py
```

The second command downloads the YOLOX-nano model (3.7 MB, Apache-2.0) and checks its checksum. Everything runs on the laptop. The full guide is [docs/VISION.md](docs/VISION.md).

**Bigger models and the graphics chip:** under **Recognition model** on the Pi page, choose Fast, Balanced, Better or Best (YOLOX nano, tiny, s or m), and whether it runs on the processor or the graphics chip. `python pc\tools\get_model.py --all` downloads them all. With `onnxruntime-directml` installed, even Best takes under 20 ms a picture on a laptop graphics card. See [docs/VISION.md](docs/VISION.md#bigger-models-and-the-graphics-chip).

![Object recognition on the Camera view, with a test picture: a red disc the model takes for a frisbee](docs/screenshots/vision.png)

### Map

A live 3D map of what the robot's sensors find while it drives, seen from behind the robot or from above. The camera button in the map's top right corner (or **C**) shows the robot's camera there too, so you can watch the map and the road at once; click the picture for full screen.

- **Infrared or ultrasonic sensor,** facing forward: draws walls and obstacles.
- **Colour sensor,** pointing at the floor: paints the floor's colours.
- **Gyro sensor,** if you have one: keeps the heading accurate. It measures turning only, not G-forces. Keep the robot still while PowerShock starts, because the gyro sets its zero then. Any drift while the wheels stand still is ignored.

Plug a sensor into any sensor port; it's picked up within a few seconds. The robot's position is worked out from its wheels, so set its sizes to match your robot (Robot page, **Your robot** → **Edit sizes and where things sit**): wheel diameter, wheel spacing, axle spacing, and where the sensors sit. If there are gears between the drive motor and the wheels (a gearbox, or the ring on a differential), set **Motor turns per wheel turn**: roll the robot until a wheel turns once and count how often the motor turned. Leave it at 1 when the motor turns the wheel directly. Without it, speed and distance come out wrong by the same factor. **Weight** (in grams, the whole robot with batteries, from a kitchen scale) is kept for later planning; nothing uses it yet. In Practice mode, the pretend robot drives around a small room with two boxes, blue tape and a red mat.

![Edit sizes and where things sit: wheels and drive, sensors, and camera, each with a small drawing of what to measure and its unit](docs/screenshots/sizes.png)

What to expect from the sensors that come with EV3 sets:

- **Infrared:** reads up to about 70 cm, with a wide beam.
- **Ultrasonic:** up to about 1.5 m, with a narrower beam.
- **Drift:** each wheel slip adds an error, so the map drifts. **Clear map** starts again from where the robot is.

**Seen by the camera:** with the Raspberry Pi camera and [object recognition](#object-recognition-optional) set up, turn on **Recognise things while this page is open**. What the camera recognises (people, chairs, cups, pets…) appears on the map as a labelled marker where it stands, and stays there as the robot drives on.
- **Direction:** from where it is across the picture.
- **Distance:** from where it meets the floor in the picture, so set the camera's height and tilt under **Edit sizes and where things sit** on the Robot page. Straight ahead, the infrared sensor's distance is used instead.
- **Fewer wrong guesses:** a thing has to be seen twice before it's drawn. Something that should be in view but isn't seen any more (a person who walked off) is taken off the map.
- **Recognition on the Robot page's Camera view** puts things on the map too.

The map also draws the obstacle brake's lines in front of the robot: where it stops, and where it starts slowing. They light up while it brakes.

**The instrument panel** in the corner of the map shows, live while the robot is linked:
- **Speed** in cm/s, from the wheels, and whether it's going forward or backward. An arrow on the floor shows where the robot will be in a second.
- **Heading:** a compass needle and how far it has turned from where the map started, and how fast it's turning.
- **The autopilot:** what it's doing (clear, slowing, stopped, careful), how much speed you ask for against how much it allows, and why: the nearest thing ahead and which sensor saw it.
- **WiFi:** the brick's and the camera's signal in dBm, to see where in the house it gets weak. -50 is strong; below -75 the link starts to fail.
- **Its last decisions,** such as "Slowed: 32 cm ahead, camera", with how long ago. Only changes to the driving are listed, not everything it sees. For now, the autopilot is the obstacle brake.

**The floor the camera sees:** while the console is linked to the robot and **Use the camera too** is on (Driving page), the camera watches the floor. It needs only Pillow, not the recognition model.
- **On the map:** a green fan shows where the floor is free, in about 30 directions at once. Where something stands on the floor, the fan ends in a red edge, and the map marks it, as the infrared sensor does. The camera counts half as much as the sensor.
- **The camera on the robot:** drawn where it sits, with lines to the corners of the floor it can see. Change its height or tilt under **Edit sizes and where things sit** on the Robot page, and the lines move.
- **Where the camera sits, worked out:** not sure how high the camera is, or how far it looks down? Stand the robot with its infrared sensor facing a box or wall, and stop at a few distances between 20 and 60 cm, holding still for a moment at each. The map compares where the camera sees the floor end with what the sensor measures, and suggests a tilt and height. **Use these** saves them.
- **How it works:** it learns what the floor looks like just in front of the robot, then follows each column of the picture up until it stops looking like floor. Shadows still count as floor.
- **Weak spots:** a patterned rug, things the same colour as the floor, white skirting on a white floor. The live map on the Driving page says when the floor is too patterned to judge, and the brake then uses only the sensor.
- **In Practice,** a pretend camera sees the practice room.

![The Driving page: the live map with the robot from behind, the walls its infrared sensor found, and the path driven from the start; the sensors and the obstacle brake beside it](docs/screenshots/map.png)

### Driving

Which stick drives which motor. Pick a starting layout, then fine-tune each motor port.

- **Steering ports** get a **Centre** control: nudge the wheels straight, then **Set centre here**.
- **Car calibration:** what the car can really do, measured on the car. Repeat it any time, for example after rebuilding the steering. Results are kept in `pc/calibration.json`, with their dates.
  - **Find steering limits:** with Motors on and the wheels clear, the steering motor turns slowly each way until it meets its end stop. Centre is set halfway between, and the steering's **Turns up to** is set 4° short of the stops. The car doesn't drive meanwhile.
    - The brick counts the centre from wherever the steering pointed when PowerShock started. So once this has been run, the console centres the steering again by itself the first time Motors comes on after PowerShock starts (or after the link was down for 15 s or more). It takes about 5 s, the car waits for it, and a note by the Motors switch says so.
  - **Measure left turn / right turn:** with Motors on and about a metre of clear floor, the car drives slowly at full lock. Press **Back where it started** when it gets there. The distance the wheels measured gives the turning circle and the front wheels' real angle, and the map's steering ratio is set from it. It stops at once if the page closes, Motors goes off, or you press Stop, and the obstacle brake still works.
  - **Top speed:** learned by itself whenever you drive straight at full power, against the battery voltage, and shown for the battery now. A motor's top speed falls as the battery drains.
- **Motors that work together** (two large motors on one axle, say): on the Robot page's **Devices** list, set **Works with** on one of them to the other, or on this page set the second port to **Same as A**. Grouped motors are joined by a bar in the Devices list, and share one card on this page: the leader's settings, with each motor that follows it underneath. It gets exactly what A gets, after smoothing, so the two always start, stop and change speed together. Turn on its **Reversed** if it's mounted facing the other way, or the two would fight. The test buttons on the Robot page move the whole group, and the obstacle brake and the map count both as driving.
- **Changes** apply while you drive and are saved.
- **Obstacle brake** (on unless you switch it off): with an infrared or ultrasonic sensor facing ahead, the robot slows down when something is closer than 40 cm and stops 15 cm short. Both distances can be changed.
  - **Brake coverage required** (off by default): forward and reverse each need a fresh reading in that direction. A clear camera view covers forward. Reverse needs a rear-facing range sensor. The top bar says which reading is missing, and a tank can still turn on the spot. Motor tests and steering calibration move individual ports and need clear space.
  - **Infrared and ultrasonic together:** it goes by whichever sees the nearer obstacle. Each misses things the other sees: infrared misses dark surfaces, ultrasonic misses soft or slanted ones. Mount them close together at the front, since the map places both where **Robot size** says the sensor is.
  - **Only driving towards the obstacle is braked.** With the default settings you can back away, and a tank can turn on the spot.
  - **It runs on the laptop,** in the same loop that sends the commands, so no brick upload is needed. The sensor reading is up to a quarter of a second old, so the brake allows for how far the robot has driven since.
  - **No reading for 0.8 s:** it stops driving towards whatever might be there.
  - **While it brakes,** the status bar, the camera's full-screen view and the live map on the Driving page say so.
  - **Pushing something on purpose,** like a ball: switch the brake off.
  - **Use the camera too** (on by default, with a camera set up): the camera watches the floor across the robot's whole width, not just the sensor's narrow line. The nearer of the two counts. It works without an infrared sensor too, but then only for driving forward.
  - **People and pets:** with [object recognition](#object-recognition-optional) set up, a person, cat, dog or bird close ahead makes the brake keep twice the distance, at half the speed.
  - **If the camera stops** while it's the only thing watching, the brake stops the robot, as it does without a sensor reading.
- **Self-driving** (off until you choose it, on the Driving page): set **Drives by** to **Range sensor only**, turn Motors on, then hold **L1** on the controller (**G** on the keyboard). The robot drives by itself for as long as you hold it.
  - **It starts with the steering:** a car first finds its steering's end stops (max left and max right) and centres it between them, once each time Motors comes on, so it knows where straight is and how far it can turn. The card says **Finding the steering's end stops and centring it first**, and the car doesn't drive meanwhile. If the search fails, the card says why and it doesn't drive.
  - **Then it checks which way is forward:** it drives about 10 cm forward and back again (back first, then forward, when something is close ahead), ending where it began. The wheel angles can't tell which way it really went, since they follow the Reverse settings too, so the sensors judge, from wherever the car stands:
    - **The range sensor,** when something is in reach ahead: it should get closer, then further.
    - **The gyro,** from anywhere, on a car: the check drives with the wheels turned a little right, so forward should turn the car clockwise and back should turn it back. That can't tell a reversed drive from reversed steering, but it shows that one of them is wrong. (A tank turns the same way whichever way it drives, so a tank drives the check straight and only the range sensor judges.)
    - **If something is the wrong way round,** the card says which (or that it's one of the two) and it doesn't drive: turn Reverse on (or off) for that motor. With neither sensor able to tell, it says forward wasn't confirmed, and how far the wheels counted, and drives on. Leave a little room in front and behind.
  - **What it does:** drives ahead slowly. When its infrared or ultrasonic sensor sees something within about 55 cm, it turns towards the side the map shows clearer, until it has turned a good way and the way ahead is clear. Boxed in, or with the wheels stalled, it backs up about 25 cm with the wheels turned the other way (a three-point turn; a tank turns on the spot instead). With no fresh reading, it waits.
  - **Backing up:** the sensors only look ahead, but the map remembers what they saw before the car turned. So it backs up only as far as the map shows room behind, stopping about 12 cm short. If the wheels stall while it backs up, it has bumped into something the map didn't have, and it stops backing. With no room ahead or behind, the card says **Boxed in**: drive it out with the sticks, then let go.
  - **Two tests** on the Self-driving card, with Motors on. Each self-drives without holding a button, at up to 30% (or Speed, if lower), after the steering search and the drive check, then stops by itself and says how it went: how far it drove, and how often it turned or backed up. They work even with **Drives by** set to Off, since pressing one is the choice. Stop, a pushed stick, or the page losing focus end a test at once, and it never comes back by itself.
    - **Any test that can't be finished ends where it began,** as near as it can get.
    - **Test 1: out 5 m and back.** It roams until the wheels have covered at least 5 m, then heads back to where it set off, steering by the map and still turning away from obstacles. It stops within about 20 cm of the start (or once it has passed its closest point) and says how close it got, by the map. If it can't get 5 m out in time, it heads back anyway, with an extra minute to get there. Measure where it really is: the difference is how far the map is off. It needs to know which way the car faces, so it needs a gyro, or the turning circle measured (Car calibration); 2 minutes at most.
    - **Test 2: free roam.** It roams for 60 s.
    - **Test 3: full circles.** A full circle to the right at full lock, then one to the left, counted by the gyro. How far the wheels went on each is the turning circle, and with the axle spacing that tells how far the front wheels really turn, so it sets the **steering ratio** (as Measure left/right turn under Car calibration does, but by itself). It needs the gyro and about 1.5 m of clear floor. If something comes within reach of the brake, it measures from the part of the circle it drove (if that was at least 45°), then drives back along the same arc to where it began.
    - **Test 4: turn round.** It turns the car 180° by the gyro, as near the same spot as it can: short legs at full lock, forward one way and back the other, like a three-point turn in a narrow street. Each leg ends early for something ahead, for something the map shows behind, or when the wheels stop; it says how many legs it took and how far it drifted. If it can't finish, it goes back over its legs, last first, to where it began. A tank just turns on the spot. It needs the gyro.
  - **It learns how far its wheels really carry it, on each floor.** While it drives straight at something the ultrasonic sensor sees, the distance ahead shrinks by exactly as much as it moves, so that stretch gives the real distance per motor degree, whatever the gearing setting, the tyres or the carpet say. A stretch counts if it's 20 cm or more and its readings fall on a straight line. Once a floor (as set under **Floor**) has 3 such stretches and 60 cm, the map uses what it learned instead of the gearing setting; the robot's sizes say so under the gearing, with **Forget what it learned**. It's kept in `pc/learned.json` on this laptop, never committed.
  - **It notices when it's stuck against something it can't see,** such as a thin table leg: the wheels turn but the car doesn't (at full lock the gyro sees no turning, or driving straight at something the distance doesn't change). The map then takes back the distance it counted, and marks something across its nose (or tail, if it was backing up). Self-driving backs off at once, and keeps away from that mark afterwards as if the sensor saw it. Stuck with the wheels turned can just be grip (on thick carpet, front wheels at full lock plough the pile and the back ones spin), so self-driving first tries the same way with the wheels straight: if it moves, it was grip. A mark made with the wheels turned is tentative and fades after 30 s; one made with them straight stays. Boxed in, it tries backing out straight every 8 s.
  - **Drive recordings,** to learn from: while Motors is on with the real brick, the console writes what the car was told, what its motors did and what its sensors saw, about 4 times a second, plus the steering search, the drive check and the tests. One file per Motors-on, in `pc/drives/` (JSON Lines), kept on this laptop and never committed; the oldest go past 300 MB. Set **Floor** to what it drives on, so each recording says. **Record drives** on the Self-driving card turns it off. Practice isn't recorded.
  - **The top bar shows it:** a green steering-wheel icon appears while self-driving has the car (with the seconds left in a test; amber when it's boxed in or waiting for a reading). Click it for the Driving page.
  - **You stay in charge:** let go and it stops. Push a stick and you drive, for as long as you hold it. Stop, Space, the handbrake and the obstacle brake all still work, and **Speed** is a share of the speed limit.
  - **Needs** a range sensor facing ahead, and a throttle on a stick (a trigger can't reverse). The card says what's missing. Without a gyro, a car turns for a set time instead of a set angle, until its turning circle has been measured.
  - **It only sees a narrow line straight ahead,** so chair legs, low things and things to the side can be missed, and behind it, it only knows what it saw earlier. Stay close, and keep it off tables for now. Driving with the camera, which sees the whole width, comes later.

![How it drives, on the Driving page: speed boost, the obstacle brake, car calibration, and the Car layout with drive on B and C and steering on D](docs/screenshots/driving.png)

### Controller

The Controller page covers:

- **Pairing:** steps for Bluetooth and USB.
- **Wake-up help:** what to do when the controller falls asleep.
- **Controller details:** battery, model and firmware, read through Windows.
- **Stick calibration:**
  - **Calibrate** learns the sticks' rest position and full range.
  - **Dead zone** and **Response** tune the feel.

![The Controller page: the DualShock in 3D with what each control does, wake-up help, controller details and stick calibration](docs/screenshots/controller.png)

### Gearing

Work out speed and force with standard LEGO gears, shown in 3D.

![The Gearing page: a 12-tooth gear driving a 36-tooth gear, 3× slower and 3× stronger](docs/screenshots/gearing.png)

### Setup

Everything the robot needs before driving, in the order you need it:

1. **Connect:** Bluetooth, WiFi, **Practice**, and the camera. Practice keeps its own controls, robot sizes and measurements until you quit the console. **Copy Practice controls to brick profile** explicitly replaces the brick's controls, speed and brake settings. Check the motor ports and directions before driving the brick.
   - **Set up WiFi** puts the brick on your network. Your password is turned into a WPA key on the laptop, so only the key reaches the brick.
   - **More than one network:** add each one the robot drives through, such as a router and its extender on another floor. The brick keeps them all, and **Forget** removes one. With brick program 0.8 or later, the brick moves to the strongest when its signal is weak. It only looks while the robot stands still, at most every two minutes, and only with two or more networks saved, because looking for networks stalls the radio for a second or two. The brick's dongle only sees 2.4 GHz networks. The Pi does the same with its own service: see [CAMERA.md](docs/CAMERA.md#7-move-to-the-strongest-wifi-optional).
   - **A new address after a switch:** if the brick's link has been lost for 8 seconds, the console looks for the PowerShock program on the laptop's networks, and connects to it at its new address. It only does this when exactly one brick answers.
   - **The laptop** must be on the same home network as the brick and the Pi. A router and its extenders, or a mesh, are one network, even with different names.
   - **Enter address** connects to the brick by its IP address.
2. **Program on the brick:** is PowerShock on the brick, and is it this version? **Upload latest build**, **Start**, **Stop**.
3. **Brick:** battery, memory, what's plugged into each port with LEGO's specs, and the brick's software, Bluetooth and WiFi, with the link this laptop uses marked **In use**.

![The Setup page in Practice: connect over Bluetooth, WiFi or Practice, and the program on the brick](docs/screenshots/setup.png)

![The Brick section with a real brick on WiFi: battery, memory and SD card, the ports, and the brick's software, Bluetooth and WiFi with WiFi in use](docs/screenshots/brick.png)

## Safety and security

- **The motors stop:**
  - within 0.5 s if commands stop arriving
  - at once if the connection drops
  - when the controller disconnects, or the console page is closed or loses focus

  A dropped link also switches **Motors** off, even if it comes straight back: the console refuses input that was switched on before the drop, so the slider has to go up again. Motors can't be switched on at all without a link.
- **With the brick off or out of reach,** the page says so everywhere (the brick's screen reads NOT REACHABLE, each port "Not available") instead of showing the last reading. The same goes for the console itself stopping.
- **The obstacle brake** only ever takes speed away. It's a help, not a guarantee. The infrared sensor misses thin chair legs and dark or shiny things, and sees only straight ahead. The camera misses things the colour of the floor, and can't see what's right under its nose. Drive slowly near people and pets.
- **Self-driving** drives only while you hold its button with Motors on, and only after you've chosen it on the Driving page. **The tests** are the one exception: 2½ minutes at most, at up to 30%, ended for good by Stop, a pushed stick or the page losing focus. Everything above still applies to it: it stands in for the sticks, before the controls and the brake.
- **The console** listens only on `127.0.0.1` and answers only its own page. It refuses requests from other machines, from other websites open in your browser, and with a foreign `Host` name (DNS rebinding).
- **PowerShock on the brick** listens on TCP port 5000 with no password: anyone on the same network could connect and move the motors.
  - Commands are range-limited, and input size is capped.
  - The leJOS image itself already lets anyone on the network log in over SSH as `root` without a password.
  - Use the brick on networks you trust, or over Bluetooth.
- **Your WiFi password** is turned into a WPA key on the laptop, as `wpa_passphrase` does. The password is never stored, logged or sent.

## Versioning

PowerShock uses [Semantic Versioning](https://semver.org/), with one version for the whole app.

- **Where it lives:** in [`VERSION`](VERSION).
- **On the brick:** `build.ps1` stamps it into the brick programs, and the brick reports it when the console connects.
- **In the console:** it shows next to the name. The Setup page warns when the brick runs an older version.

Changes are listed in [CHANGELOG.md](CHANGELOG.md), which also describes how to make a release. How the project grew, and what worked and what didn't along the way, is in [docs/JOURNEY.md](docs/JOURNEY.md).

## B. Controller straight to the brick (experimental)

The brick reads the controller itself, with no laptop or WiFi in between, so there's no lag. It drives with your controls from the Driving page. The brick still sends its status to the console over WiFi (battery, ports, motor angles, sensors, signal), so the map and the camera picture keep working; the obstacle brake is off, because the laptop only watches.

1. **Pair the controller with Windows first** (way A), so the console can read its address.
2. **Switch:** click the brick icon in the top bar, just after the controller (or, on the Controller page, choose **Straight to the EV3**, then press **Drive from the brick**). The console reads the controller's address from Windows by itself (**Use another controller** takes a typed one), writes your controls to the brick, swaps its program for *powershock-bt.jar* and switches the brick's Bluetooth on. It takes about 30 seconds. Leave the steering straight: it keeps the centre it has now.
3. **Connect the controller:** turn it off (hold **PS** for about 10 seconds), then hold **Share + PS** until it double-blinks. The page shows when the brick has it.
4. **Drive:** **Options** switches motors on, **✕** off. If the controller drops, the motors stop and stay off until you press Options again.
5. **Back:** the same top-bar icon (green while the brick drives), or **Back to the laptop**, starts the usual program again; then press **PS** on the controller and it reconnects to the laptop.
6. **If it fails:** the page shows the brick's last error.
   - `errno 110/111/112/113`: the controller refused the unpaired brick, or wasn't in pairing mode. Try step 3 again; if it keeps failing, use A.
   - `16` or `98`: leJOS's Bluetooth service holds the channels.

Without the console, start *powershock-bt.jar* from the leJOS menu: put the address in `DS4_MAC` in `ev3/src/powershock/DS4Drive.java` first. It then drives like the tank preset.

## Development

```powershell
cd pc; python -m unittest      # all tests, no hardware needed
.\build.ps1                    # brick programs into out\
.\build.ps1 -Ev3Ip <address>   # build and upload
```

Read [AGENTS.md](AGENTS.md) before contributing, whether you are a person or a coding agent. It covers project rules, privacy checks, tests and the release steps.

```
ev3/src/powershock/      brick side (Java 7, leJOS 0.9.1)
  DS4Receiver.java       A: TCP server on port 5000; port commands (P), motor tests (M), version (V) and status (T) back
  Drive.java             claims motors as they're plugged in; speed / angle / test commands; limits
  Sensors.java           reads IR, ultrasonic, colour and gyro sensors for the map, on its own thread
  PortWatch.java         what's plugged into each port, from the kernel's connection manager
  Version.java           the version stamped in by build.ps1
  PortProbe.java         one-off port check (JSON)
  DS4.java, DS4State.java, DS4Drive.java   B: L2CAP driver via JNA
  Mixer.java             tank mixing for the old "left right aux" lines
pc/
  ev3_console.py         the console: web server, 50 Hz sender, practice brick
  console/               the page (index.html), 3D controller (ds4model.js), 3D gears (gears3d.js),
                         3D map (map3d.js), three.js
  mapping.py             controls mapping, stick calibration and response curve
  worldmap.py            the live map: position from the wheels, occupancy grid from the sensors
  ev3_brick.py           talks to the brick: SSH, upload, start/stop, WiFi setup, port check
  ds4_hid.py             DualShock battery, model and firmware through Windows' HID API
  version.py             reads VERSION
  tools/BrickMenu.java   leJOS menu over RMI (versions, battery)
  tools/extract_libs.py  copies the three jars from your SD card
  camera.py              the robot camera: Pi address and key, status, video relay
  vision.py              object recognition on the camera's video (optional; numpy, onnxruntime, Pillow)
  requirements-vision.txt   the packages object recognition needs
  tools/get_model.py     downloads and checks the recognition model into pc/models/ (not in git)
pi/
  powershock_cam.py      runs on a Raspberry Pi: streams its camera as MJPEG (needs the access key)
  test_*.py              tests
  ds4_client.py, ds4_mix.py, fake_ev3.py   older pygame client and its stand-in brick
build.ps1                compile for Java 7, stamp the version, package, upload
docs/TROUBLESHOOTING.md  battery, WiFi, Bluetooth PAN, SSH, port detection, DualShock
docs/CAMERA.md           setting up the Raspberry Pi camera
docs/VISION.md           setting up object recognition: packages, model download, what to expect
docs/JOURNEY.md          how the project came about: stages, what worked and what didn't
```

Not done yet: light bar and rumble; pairing for variant B, so it reconnects with just the PS button; the obstacle brake for variant B.

## Licence

PowerShock is released under the [MIT License](LICENSE). Third-party code keeps its own licence: three.js is MIT (see `pc/console/vendor/three/LICENSE`). The optional recognition model, YOLOX-nano, is Apache-2.0 and isn't included: `pc/tools/get_model.py` downloads it from its source.
