# Changelog

All notable changes to PowerShock. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

## Versioning

- **One version for the whole app.** It lives in [`VERSION`](VERSION). The console reads it (`pc/version.py`), and `build.ps1` stamps it into every brick program.
- **The brick reports its version.** `powershock-wifi.jar` sends `V <version>` when the console connects and shows it on the brick's screen. The Program page compares it with the laptop's version.
- **Before 1.0.0**, a minor version (0.**8**.0) may change the protocol between the console and the brick, so upload the new build after updating. Patch versions (0.7.**1**) are fixes only.

### Making a release

1. Move the items under **Unreleased** into a new section `## [x.y.z] - YYYY-MM-DD`.
2. Put the same `x.y.z` in `VERSION`.
3. Run `.\build.ps1` and the tests: `cd pc; python -m unittest`.
4. Commit, then tag it: `git tag vx.y.z`.

## [Unreleased]

### Added
- **The robot learns how far its wheels really carry it, on each floor:** driving straight at something the ultrasonic sensor sees, it compares the distance ahead with the motor degrees. Once a floor has three good stretches, the map uses that instead of the gearing setting. The robot's sizes show what it learned, with **Forget what it learned**.
- **Felt marks:** when the wheels turn but the car doesn't move (pushing against a thin table leg the sensors can't see, or spinning on the floor), the map takes back the distance it counted and marks something across the nose (or tail). Self-driving backs off at once and keeps away from the mark afterwards. Stuck with the wheels turned, it first tries the same way with them straight (on thick carpet that's often grip, not an obstacle); such a mark is tentative and fades after 30 s, while one made with the wheels straight stays. Boxed in, it tries backing out straight every 8 s instead of waiting. The wheels-spinning verdict clears once the car stands still, so it can't send self-driving backing off again when it drives on. A distance ahead that changed counts as moving whatever the gyro says (on thick carpet turned front wheels slide, and the car goes on almost straight), and the first stretch after setting off isn't judged.
- **Test 3 (full circles) and Test 4 (turn round)** on the Self-driving card. Test 3 drives a full circle each way at full lock, counted by the gyro, and sets the steering ratio from the turning circles. Test 4 turns the car 180° in short legs forward and back, as near the same spot as it can, and says how many legs it took. Both need the gyro.
- **Drive recordings:** while Motors is on with the real brick, the console records what the car was told, what its motors did and what its sensors saw, about 4 times a second, plus the steering search, the drive check and the tests, to `pc/drives/` on this laptop (one file per Motors-on, never committed). Set **Floor** on the Self-driving card to what it drives on, so each recording says; **Record drives** turns it off. This is the data that learning how the car behaves on each floor, and later drifting, will need.
- **Self-driving with the range sensor:** on the Driving page, set **Self-driving** to **Range sensor only**, turn Motors on and hold **L1** (**G** on the keyboard): a car first finds its steering's end stops and centres it, then drives a little forward and back, ending where it began, to check with the range sensor and the gyro that forward is forward and the steering steers the right way (once each time Motors comes on), then the robot drives ahead slowly, turns towards the clearer side (from the map) when its infrared or ultrasonic sensor sees something, and backs up a little when it's boxed in or stalled. The sensors only look ahead, but the map remembers what they saw before the car turned, so it backs up only as far as the map shows room. If the wheels stall while backing, it takes that as something unseen behind and stops backing; with no room either way, a car waits and says so. Two tests on the Self-driving card self-drive without holding a button, at up to 30%, then stop and say how it went: **Test 1** drives out at least 5 m and finds its way back to where it set off (it needs a gyro or the turning circle measured), and **Test 2** roams freely for 60 s. While the car drives itself, a green steering-wheel icon shows in the top bar, with the time left in a test. Let go and it stops; push a stick and you drive. It runs on the laptop, so no brick upload is needed. Driving with the camera comes later.
- **Free roll:** a new **Letting go: Free roll** switch on each drive and speed port, next to Smoothing (off by default).
  - With the stick at the centre, the motors go slack and the car rolls on, instead of being slowed down to a stop.
  - Pushing the stick the other way while it rolls brakes, and the further you push, the harder it brakes: fully back stops it from full speed in about 0.4 s.
  - Braked to a stop, it stays stopped while the stick is held back. Centre the stick and push again to reverse, as on a hobby car's speed control.
  - Throttle again while it rolls picks up from the speed the wheels really turn at, so there's no jerk.
  - Stop, the handbrake, a dropped link and the brick's watchdog still brake at once. The obstacle brake slows a rolling car too, and stops it when the sensor can't see.
  - Needs the new brick program uploaded. An older brick program reads free roll as a stop and brakes, so it can never keep driving by mistake. Not used while the controller drives the brick directly.
- **R2 is a throttle too:** on a controller, R2 drives forward on top of the drive stick, as in driving games, and it still boosts the speed. For safety, after the motors switch on or anything stops them, R2 drives only once it has been let go. It's left out on the keyboard (Shift only boosts) and when your controls give the triggers jobs of their own.
- **Controls follow a rebuilt robot:** when a new set of motors is plugged in and the controls have jobs on the wrong kind (the medium motor drives, a large one steers), the console moves them, once: steering to the medium motor, driving to the large ones. Before, it only moved jobs whose motor was missing. A choice made by hand afterwards stays.
- **Drive from the brick:** on the Controller page, **Straight to the EV3** now switches the controller from the laptop to the brick with one button, so it drives with no WiFi lag. The console finds the controller's address in Windows, writes your controls to the brick (steering, followers, smoothing, stick calibration and the handbrake, as on the laptop) and starts the direct program; the page shows when the brick has the controller. **Options** switches motors on, **✕** off, and a dropped controller switches them off. **Back to the laptop** swaps back. The brick still sends its status over WiFi meanwhile, so the battery, map, sensors and camera picture keep working and the top bar says **Controller on the brick**; the console only watches, sends nothing, and refuses **Motors on**. The obstacle brake is off. Needs the new brick program uploaded; still untested with a real controller.
- **The camera on the map:** a camera button in the top right corner of the Driving page's map (or **C**) shows the robot's camera there, picture-in-picture, so you can watch the map and the road at once. Click the picture for full screen; the page remembers whether it's open, and the video runs only while it's shown.
- **Camera colours:** on the Pi page, **Colours** can be set to **No infrared filter** for a camera whose picture looks pink or purple. The Pi's camera program then uses the camera's own NoIR tuning and keeps the choice. Needs the updated `pi/powershock_cam.py` on the Pi.
- **A licence:** PowerShock is now MIT-licensed (see `LICENSE`), so others may reuse and adapt it. Third-party code keeps its own licence. The console's footer says so and links to the licence.

### Changed
- **A test that can't be finished goes back to where it began.** Test 3 drives back along its arc, Test 4 goes back over its legs, and Test 1 heads home when it can't get 5 m out in time. Test 3 also measures the turning circle from part of a circle (45° or more) when something gets in the way.
- **Tests 3 and 4 stop when the wheels spin but the car doesn't move:** at full lock the gyro must see it turn. On the real car, on thick carpet with flat batteries, each leg of Test 4 counted 12 cm on the wheels while the gyro saw no turning.
- **The drive check backs up first when something is close ahead,** then comes forward again, so it works with the car's nose up to something.
- **The steering's centre is accepted within 6° of the motor after three tries** (about 1.5° at the wheels on a rack), instead of failing: with tired batteries on carpet it stopped 4° away.
- **The practice brick has a gyro** (port 1), so Practice can try everything that uses one.
- **Driving from the brick is one button:** a new icon in the top bar, after the controller, switches the controller straight to the brick, and when the brick drives it (the icon turns green) brings it back to the laptop. It opens the Controller page, where the progress and the next step show. **Drive from the brick** there finds the controller in Windows by itself; the address box is tucked away under **Use another controller**.
- **The steering centres itself after a restart:** the brick counts the steering's centre from wherever it pointed when PowerShock started. Once **Find steering limits** has been run, the first time Motors comes on after PowerShock starts (or after the link was down for 15 s or more, long enough for a restart), the console finds the centre again by itself, in about 5 s. The car doesn't drive until it's done, and a note by the Motors switch says so. Stop cancels it; it tries again the next time Motors comes on.
- **Motors come back on by themselves after a stop nobody chose:** a dropped link, a page that stalled or lost focus, or a controller that dropped. They wait until all is well again and every stick, trigger and button is let go, so the robot can't leap off, and they give up after a minute. Stop, Space, Esc, ✕, Options and the slider still keep them off, and pressing one while they wait cancels it. Before, every stop needed Motors turned on again by hand.
- **Sensors on the 3D brick look like the real ones:** small 3D boxes that turn with the brick, with a white shell and dark grey body. The ultrasonic sensor has its red-ringed eyes, the infrared sensor a smoked red window, the colour sensor its lens, the touch sensor its red cross plunger, and the gyro its turning-arrows mark. They're named by what PowerShock reads from the sensor, so a gyro shows as **Gyro sensor** instead of "EV3 sensor" on bricks whose port detection can't tell EV3 sensors apart. Their labels now sit centred under them.
- **The motor slider in the top bar is greyed out until it can switch the motors on:** with no link to the brick, with the console stopped, or while the controller drives the brick directly. Its tooltip says why. Before, sliding it snapped back to Off and quietly changed the saved speed limit. Once the motors are on it always works, so sliding it left can switch them off.
- **When the motors switch off, the page says why:** a short note under the slider names the cause, such as ✕ or Options on the controller, Space or Esc, the page losing focus, the link dropping, or no driving input reaching the console for 0.3 s. The next-step panel and the slider's tooltip keep the full reason. Before, every cause showed the same "Motors stopped".
- **The Driving tab** has a steering wheel icon.
- **The live map takes a fifth less room** on screens 1280 px wide or less, like the other 3D views.
- **New screenshots in the README** for every page, including the Pi page, the robot size form, and the brick's details on Setup.
- **The robot size form** is in three groups (wheels and drive, sensors, camera), each with a small drawing whose line lights up for the box you're editing; every box shows its unit (mm, °, ×, g) and a one-line hint.
- **The brick's details** on the Setup page are three rows (Software, Bluetooth, WiFi), each with an icon, its state, one main value and small labelled chips. The link this laptop is using is marked **In use**, and WiFi shows the brick's signal.
- **The Map is part of the Driving page:** the live map, with its readout and the sensors beside it, sits on top, and how the robot drives (speed boost, the obstacle brake, the car's limits, the motor ports) below. The Map tab is gone; old links to it open Driving. The brake's live state shows once, by the map.
- **The Brick card starts folded** to one line: battery, how it's connected, the program, and a square per port coloured by what's in it. The arrow opens the 3D brick, and the page remembers.
- **The Your robot drawing is clickable:** the Pi camera opens the Pi page, a motor its card on the Driving page, a sensor its row in Devices, the brick the Setup page, and the car the size form.

### Fixed
- **Self-driving backs up far enough to turn.** Each back-up stopped after 2.5 s, which on thick carpet with tired batteries was only about 10 cm, too little room for a long car to turn, so it shuffled on the spot. It now backs up its full 25 cm, taking up to 7 s; it still stops early if the map shows something behind or the wheels stall.
- **An ultrasonic sensor that sits behind the infrared no longer makes things look further away.** Both distances counted from one place, so with the ultrasonic 9 cm further back (as on a real car), the brake and the map took what it saw as 9 cm further from the car's nose than it was. The ultrasonic now has its own place under the robot's sizes, and both readings count from the front-most sensor. A long car can also place its sensors up to 60 cm from the driven axle (was 30 cm).
- **Centring the steering no longer fails when the turn back stops short.** On the car, with the wheels on the floor, one turn back to the centre could stop a few degrees short, and the whole search failed though it had found both end stops. It now looks where the steering stopped and turns the rest of the way, up to 3 tries, and says how far off it was if that's still not enough.
- **The brick-drive icon in the top bar turns green again** while the controller drives the brick: the icon kept its grey.
- **Find steering limits no longer stops short of an end stop over WiFi.** It took 0.6 s without a change in the steering's angle as the end stop, but the brick reports the angle only 4 times a second, and over WiFi those reports can stall. On a real car one stop was "found" about 96° early, so the centre was set 48° off: full left only reached straight ahead. A stop now needs three fresh reports in a row without movement, the angle is read fresh before centring, and the centre is only set once the steering is really back there. When the reports stall for more than half a second, the motor stops and waits for them, then carries on; after 4 s without one it gives up and changes nothing.
- **The brick's screen no longer blinks while PowerShock runs.** The console started the program beside the leJOS menu, and both drew on the screen. It now asks the menu to start it, and uses SSH only when the menu ignores the request. Only one PowerShock program can run at a time: a second copy quits before it touches a motor. The brick program also redraws its screen only when something on it changes. Needs the new brick program uploaded for the one-copy guard.
- **The map no longer turns by itself with a drifting gyro.** An EV3 gyro that was nudged while setting its zero creeps steadily (on a real brick, 0 to 450° in about half an hour), and the map's heading followed it with the robot standing still. While the driving wheels don't turn, the gyro's change is now taken as drift and ignored.
- **An unplugged sensor no longer looks like a working one (obstacle brake).** leJOS keeps returning a sensor's last value after it's unplugged, so the brick kept sending it as a current reading: on a real brick, the ultrasonic stayed at 74 cm for 26 s with no sensor attached. The obstacle brake trusted it and would have let the robot drive towards something the sensor could no longer see. The brick now notices when a sensor stops sending (within 0.5 s) and reports it as quiet. The brake then stops driving towards that side, and the Robot and Driving pages say **no reading: check its cable**. Needs the new brick program uploaded.
- **Motors and sensors are found on bricks that are slow to detect them.** Some EV3 bricks take about 2 s to identify what's plugged in, and stop noticing changes on a port the program has let go of. There, every port read as empty: sensors were ignored and motors wouldn't drive. The brick program now waits 2.5 s at start-up (it waited 0.7 s), and keeps unused ports in detect mode so a motor or sensor plugged in later is still found. Needs the new brick program uploaded.
- **Stop requires turning Motors on again.** Late controller, motor test and calibration commands from the stopped session are refused. If the page goes quiet, active motor tests and calibration stop too.
- **Practice uses its own controls, robot sizes and calibration.** An explicit copy action can transfer controls to the brick profile.
- **Brake coverage required** blocks driving in directions without a usable sensor or camera reading and shows the missing coverage in the top bar.
- **The Your robot drawing:** on a car, the size line under the axles no longer runs into the labels of the devices below it.
- **Camera not answering on some Windows laptops:** the console couldn't find a Pi by its `.local` name when Windows only answers the name for IPv4 or IPv6 asked separately, so the camera showed "isn't answering" while the Pi was up. It now looks up each separately.
- **An open page no longer saves old controls back.** A console page kept its own copy of the controls and only refreshed it on load, so after the controls changed elsewhere (another tab, Practice, the API), the next edit there, even moving the speed slider, saved the old copy over them. With mirrored drive motors, that could make them fight. The page now takes changes made elsewhere, unless an edit of its own is still being saved.
- **Weak WiFi no longer drops the link every second or two.** When the brick goes quiet for 0.6 s, the console pauses the motors (one stop line, then nothing that could queue up and arrive late) and the top bar says **Weak link, motors paused**. Driving goes on by itself when the brick answers again, and **Motors on** stays on. Only 3 s of silence (was 1.5 s) drops the link, which then switches Motors off as before. After a drop the console connects again at once, and the connection attempt no longer holds up the 50 Hz sender.
- **Reconnecting after a drop is quicker** (brick program, needs an upload). The brick used to keep serving its old connection for up to 5 s when it hadn't heard that the link was gone, while the console's new one waited. Now the newest connection that sends a command takes over at once, and the old one is closed (motors stop). A scan or address check, which sends nothing, never takes over. The practice brick does the same.
- **The top bar fits again with the brick on WiFi:** the brick's address no longer shows twice, the program reads "PowerShock running" (the full sentence is its tooltip), and when space runs out the longer items end in "…" so **Stop motors** always stays in view.
### Security
- **Self-driving can only drive while its button is held** with Motors on, and only once chosen on the Driving page (off by default). It stands in for the sticks before the controls mapping, so the obstacle brake, Stop, the handbrake, the 0.3 s input timeout and the brick's watchdog all still apply, and a pushed stick takes over. The one exception is the page's tests: they drive without the button held, but for 2½ minutes at most, at up to 30%, and only while Motors is on and the page keeps sending. Stop, a pushed stick or a quiet page ends it for good: switching Motors on again doesn't bring it back. Before driving itself, it checks with the range sensor that forward is forward, and won't drive if forward goes backwards (a drive motor's Reverse set the wrong way).
- **The car doesn't drive while the steering looks for its end stops.** Before, the throttle still worked during **Find steering limits**, with the wheels at an unknown angle.
- **Safety rule changed on purpose:** Motors on no longer always stays off after a dropped link (see **Changed**). It comes back only after a stop nobody chose, within a minute, with the page in front, the link and controller back, and every stick, trigger and button let go. The console tells the page which stops were automatic, so a Stop pressed on another console page is never undone.

## [0.8.0] - 2026-11-27

### Added
- **A footer** on every page: the version, a link to the source on GitHub and to fiodar.ai, the licence status (all rights reserved for now; three.js MIT, YOLOX Apache-2.0) and that LEGO and Sony's trademarks aren't ours.
- **Controls follow the motors:** when a port your controls use has no motor, but every job can find one, the console moves the jobs onto the motors that are plugged in (steering to a medium motor, driving to the large ones) and keeps each job's settings. It waits for the motors to stay the same for 1.5 s and for nobody to have driven for 2 s, never moves anything with a motor missing, and says what moved on the Robot page.
- **Wrong-port warning:** a motor plugged into a sensor port (1–4), or a sensor in a motor port (A–D), is marked **Wrong port?** on the brick on the Robot page, and the note above it says which ports to check. The brick can't identify a motor in a sensor port, so a sensor port that stays unidentified for 3 seconds is flagged.
- **Drive gearing** under **Robot size** on the Map page: **Motor turns per wheel turn**, for robots with gears or a differential between the drive motors and the wheels. The map, the speed shown, the obstacle brake and the top speed calibration use it. It starts at 1, so robots set up before keep working as they did.
- **Handbrake:** hold ◯ on the controller (F on the keyboard) and the motors that drive brake, while steering still works. The throttle keeps going underneath, so letting go powers straight out of the slide. For drifting with grip-reduced rear wheels.
- **Robot weight** under **Robot size** on the Map page, in grams. Saved with the robot's size, for planning later; nothing uses it yet.
- **Car calibration,** repeatable, on the Driving page: **Find steering limits** (feels for both end stops, sets centre, keeps the steering 4° inside them), **Measure left/right turn** (drives a slow circle at full lock; gives the turning circle, the wheels' real angle and the map's steering ratio), and **Top speed**, learned while driving straight at full power and shown for the battery voltage now. Kept in `pc/calibration.json`.
- **Practice brick:** a medium steering motor on D, with end stops at 55° each way, starting a little off centre.
- **Bigger recognition models, and the graphics chip:** choose Fast (nano), Balanced (tiny), Better (s) or Best (m) under **Recognition model** on the Map page, and whether it runs on the processor or the graphics chip.
  - **Downloads:** `python pc/tools/get_model.py --all` (or `--model s`), each checked against a pinned checksum. All four are YOLOX, Apache-2.0.
  - **The graphics chip** needs `onnxruntime-directml` instead of `onnxruntime`. With two graphics chips, the console times each and uses the faster.
  - **The camera view and the Map page** say which model runs, where, and how long a picture takes.
- **Motor groups:** a port can be **Same as** another port, so two motors (two large motors on one axle, say) run as one. The follower gets exactly the leader's command, optionally reversed. Set it from **Works with** on each motor in the Robot page's Devices list, or on the Driving page. Testing either motor moves the whole group, and the brake and the map count both as driving.
- **Sensor names in the Devices list:** EV3 sensors show as "Colour sensor", "Infrared sensor" and so on, as the brick program asks each one what it is, instead of "EV3 sensor".
- **Map page:** a live 3D map of what the robot's sensors find while it drives, seen from behind the robot or from above.
  - **Position:** worked out from the wheel motors' angles and the robot's size. In car layouts the steering angle is used too, and a gyro, if one is plugged in, gives the heading.
  - **Walls and obstacles:** the infrared or ultrasonic sensor marks them on an occupancy grid. Each cell keeps a score, so one stray reading doesn't draw a wall.
  - **Floor colours:** painted by the colour sensor.
  - **Robot size:** wheel diameter, wheel spacing, axle spacing, steering ratio and sensor positions, saved to `pc/worldmap.json`.
- **Brick program:** a sensor thread (`Sensors.java`) reads IR, ultrasonic, colour and gyro sensors as they are plugged in. Their readings go to the console in the status line (`s1=ir:37`, `s3=col:5`, …). Older consoles ignore them.
- **Practice brick** now has colour and infrared sensors and drives around a small room with two boxes, blue tape and a red mat.
- **Tests** for odometry, the grid, sensor parsing and the practice room.
- **Robot camera:** a Raspberry Pi with a camera rides on the robot and streams live video.
  - **On the Pi:** `pi/powershock_cam.py` uses only the standard library. It works with `rpicam-vid`, `libcamera-vid` or `raspivid`, needs an access key for every request, and has a `--test` pattern mode.
  - **In the console:** the Robot page's 3D view switches between **Brick** and **Camera**, and **Connection → Camera** sets it up.
  - **Relay:** the console relays the video, so the page only ever talks to the console.
  - **Quick to connect by name:** the console tries the Pi's IPv4 address first. On Windows, a `.local` name otherwise cost about 2 seconds per connection, on a refused IPv6 attempt.
  - **Setup guide:** `docs/CAMERA.md`.
  - **3D Raspberry Pi** in the Camera setup panel, shown as a Pi 2 or Pi 3: what plugs in where.
    - The camera ribbon, with its contacts facing the HDMI port.
    - The camera module, power, the microSD card underneath, the WiFi dongle or built-in WiFi, and the lights.
    - Numbered markers on the model match a list that explains each connection. Pointing at a list entry lights up its part, and parts turn green when the camera is live.
    - It shows a Pi 3 B+ (built-in WiFi under a metal cover, PoE header) or a Pi 2 (USB WiFi dongle).
  - **Camera setup is three short steps:**
    1. Prepare the SD card: a model switch, three facts and a one-line "Which one do I have?".
    2. Plug everything in: the 3D Pi, with part buttons and one explanation at a time.
    3. Start the camera and connect: the command with a Copy button, then the address and key.
    - Each step turns green as it is done.
  - **Full screen:** the Camera view goes full screen with a button, F or a double-click, and driving keeps working there. A small overlay shows whether the motors are on.
  - **Own window:** a button opens just the video in a separate window (`/camera`), e.g. for a second monitor. Clicking into it takes the focus from the console, which switches the motors off; click back in the console to drive.
- **Controller colour swatches** replace the colour dropdown on the Robot page.
- **Object recognition** on the camera's video, run on the laptop (optional):
  - **What it shows:** boxes and names for 80 kinds of everyday thing (people, cups, bottles, chairs, balls, pets…), about 10 times a second.
  - **Turning it on:** the **Recognise objects** button on the Camera view, or **R**, also in full screen. It runs only while it's on screen, and stops a few seconds after you leave.
  - **Setup:**
    - PowerShock's first optional packages: `numpy`, `onnxruntime`, `pillow`, in `pc/requirements-vision.txt`.
    - The YOLOX-nano model (Apache-2.0, 3.7 MB), downloaded by `pc/tools/get_model.py`, which checks its SHA-256 checksum.
    - Without them the console works as before, and the page shows the setup commands.
  - **Guide:** `docs/VISION.md`.
  - **Tests:** decoding the model's output, overlapping boxes, the frame reader, the checked download, and starting and stopping. Tests that need the packages are skipped without them.
  - **Fresh pictures only:** each start waits for a new picture, never one left from an earlier run, which could be from another camera.
- **Obstacle brake,** on the laptop: with an infrared or ultrasonic sensor facing ahead, the robot slows down near obstacles and stops short of them.
  - **Settings:** on the Driving page, on by default. It slows from 40 cm and stops 15 cm short.
  - **Only driving towards the obstacle is braked:** backing away and turning on the spot always work.
  - **Allows for delay:** it allows for how far the robot has driven since the sensor reading (up to a quarter of a second old), using the speeds the brick measures.
  - **No reading for 0.8 s:** it stops driving towards whatever might be there.
  - **Speed comes back gradually** after a stop.
  - **Shown while braking:** in the status bar, the camera's full-screen view and on the Map page.
  - **Robot side:** no brick upload is needed. It only ever takes speed away from the commands.
- **Things the camera recognises on the map:** labelled markers where they stand, kept as the robot drives on.
  - **Distance:** worked out from the camera's height and tilt (new **Robot size** fields), or from the infrared sensor straight ahead.
  - **Turning it on:** **Recognise things while this page is open** on the Map page.
- **The map** draws the brake's stop and slow-down lines in front of the robot.
- **The camera watches the floor** (`pc/floor.py`, needs only Pillow): in about 30 directions, how far the floor is free before something stands on it.
  - **For the brake:** the nearest thing across the robot's whole width counts, not just along the infrared sensor's line. **Use the camera too** on the Driving page, on by default.
  - **On the map:** a green fan of free floor and a red edge where things stand, marked on the map like the infrared sensor's finds.
  - **In Practice,** a pretend camera sees the practice room.
- **More room for people and pets:** with object recognition set up, a person, cat, dog or bird close ahead makes the brake keep twice the distance, at half the speed.
- **The camera on the 3D robot,** with lines to the corners of the floor it can see, so its height and tilt can be checked by eye.
- **Moving between WiFi networks,** for driving from floor to floor:
  - **The brick** keeps every network added under **Set up WiFi** (adding one no longer replaces the others), and **Forget** removes one. Only their names are ever read back.
  - **Brick program:** when the signal is weak, it moves to the strongest saved network or access point. It only looks while the robot stands still, at most every two minutes, and only with two or more saved networks, because a scan stalls the link for a second or two. It sends its signal in the status line (`w=-62`).
  - **The Pi:** a new service, `pi/powershock_wifi.py`, does the same with NetworkManager, and the camera reports its signal.
  - **The console** finds the brick again if it comes back at a new address.
  - **Adding a network over WiFi** works too: the brick saves it and restarts its WiFi a moment later, and the console reconnects. It used to need Bluetooth.
  - **The map's instrument panel** shows both signals.
- **An instrument panel on the map:** live speed, heading and turn rate, an arrow showing where the robot will be in a second, and what the autopilot (the obstacle brake, for now) decides: what you ask for against what it allows, why, and its last few decisions.
- **Where the camera sits, worked out:** stopping at a few distances from a box, the infrared sensor and the camera together suggest the camera's tilt and height. **Use these** on the Map page saves them.

### Fixed
- **A switched-off brick no longer looks connected:** the brick's screen says NOT REACHABLE, each port "Not available", the Devices list says why, and the top bar says "Brick not reachable" instead of "Brick found". The console forgets its last port check once the brick stops answering.
- **The console stopping** shows on the page (the brick's screen, the message strip, the Devices list) instead of freezing on the last live picture. Status requests time out and never pile up.
- **The Map** no longer shows the last sensor readings, beam and speed once the brick stops sending.
- **The Setup page's** Pairing steps, Change network, Enter address and camera Set up buttons work again, and so does **Calibrate** for the sticks.
- **PowerShock running but not connected** shows as ready on the brick's screen, not "not running". The WiFi tile says "last seen" for an address remembered from before, and Upload waits until the brick answers.
- **Obstacle brake with two range sensors:** with infrared and ultrasonic both plugged in, the brake followed only the sensor on the later port, even when the other saw something nearer. It now goes by whichever sees the nearer obstacle.
- **Motors that share a shaft no longer strain against each other while stopped,** which made the batteries hot. leJOS keeps a stopped motor actively holding its angle, and two motors on one shaft each held a different angle, so they stalled against each other with the robot standing still (about 1.8 A, falling voltage). A stopped speed motor now brakes at once, then floats after 0.3 s. Steering still holds its angle.
- **Sensors on the real brick:** the brick program now asks each EV3 sensor what it is. Under leJOS, the brick's port detection never says which EV3 sensor is plugged in, so on a real brick no sensor was ever read (the practice brick hid this).
- **Saving the robot size** on the Map page showed "Saved." on the Driving page instead.

### Changed
- **Notices sit in a strip right under the top bar,** across the whole width, instead of a card on each page. What the controller needs (a button press, waking up) is the tooltip of its amber icon in the top bar, with its battery.
- **Stop looks inactive** (grey) while nothing can move: Motors off, no motor turning, no calibration drive. It still works then (click, Space or Esc), and turns red the moment anything can move.
- **The Devices list** (test each motor, which motors work together) moved into the **Your robot** card, under the drawing; with the brick out of reach it hides instead of repeating that.
- **The Gearing page's 3D gears** look like LEGO's: gears from 20 teeth have a full-width toothed rim, a thinner web with the holes in it and a raised hub round the axle, in slightly glossy plastic; the double-bevel gears are black.
- **The 3D brick** shows the WiFi dongle (a USB stick with a blue light) and the SD card when the brick reports them, and now faces you with that side. On smaller screens the 3D brick, controller and Pi take a fifth less room.
- **The 3D controller's labels** sit next to the stick or button they describe, with a thin line to it, and follow the model as you turn it; on narrow screens they stay in a row below.
- **Car and Tank** are picked with small top-view drawings; the Robot tab has a robot icon.
- **Your robot,** a new card on the Robot page: the car (or tank) from above, drawn to its saved sizes, with each motor, sensor and the camera where it sits, wired to its port on the brick and coloured by how it's doing. Below it: weight, wheels and gearing, size, top speed, turning circle and steering. **Car / Tank / Fit to my motors** and the robot's sizes moved here from the Driving and Map pages; replacing your own controls with a plain layout now asks first. The Robot tab has a car icon.
- **Driving page:** no Normal speed slider (it's the Motors slider in the top bar).
- **Controller colour** is one swatch: each click moves on to the next colour.
- **A Pi page** for the Raspberry Pi camera: its status, the setup steps and the object recognition model (moved from Setup and the Map page).
- **Setup repeats itself less:** with the brick not answering it says so once, and the brick's files, programs, ports and details wait until it answers. The file and program lists fold under "Files and programs on the brick".
- **Robot page:** the camera has its own card next to the brick (no more Brick/Camera tabs), and with no picture it's a short message instead of a black box. The 3D controller card moved to the **Controller** page. Notices (what to do next, the controller needing a button press) share one slim panel at the top of every page. F only goes full screen while the controller drives, since it's the keyboard's handbrake.
- **Motors is a slider in the top bar:** all the way left is off; anywhere else is on, at that speed limit (the Driving page's Normal speed). The motor test buttons use the same speed, so the Devices card no longer has its own Speed buttons.
- **A strip under the top bar** says what to do next, or what's wrong, on every page, in plain words instead of the SSH error. The top bar shows icons and coloured dots, with the words in each item's tooltip, so Stop always fits.
- **Motor groups on the Driving page** share one card: the leader's settings, with each motor that follows it (and its Reversed switch) underneath.
- **Motors on is in the top bar,** next to Stop, on every page. The controller in the top bar opens a **Drive with** menu (Controller or Keyboard), which also says how the controller is doing. The Robot page card now only appears when there's something to say: the controller needs a button press, or the keyboard's keys.
- **A new look: an instrument cluster at night,** and the old look kept as **Day look**:
  - **Cabin and panels:** a dark blue-graphite cabin, with panels drawn as hairline edges rather than shadows.
  - **Lit wells:** the 3D brick, controller, gears, Pi, map and camera sit in lit wells.
  - **Light shows state:** selected items are backlit, and live things glow in the EV3's status-light colours (green, amber, red).
  - **Stop motors:** the button glows red while the motors are on. It stays still if you've asked your system for less motion.
  - **Headings and readouts** use Bahnschrift, the DIN lettering of road signs and dashboards, built into Windows.
  - **The map** draws the infrared beam as light at night, and walls it's sure of grow brighter.
  - **Switching looks:** **Day look** at the bottom of the menu switches, and the choice is remembered.
- **A simpler menu: 6 pages instead of 8,** with nothing removed:
  - **Setup** brings together Connection, Program and Brick, in the order you use them: Connect (Bluetooth, WiFi, Practice, Camera), Program on the brick, Brick. Status bar items jump to their section, and old links (`#connection`, `#program`, `#brick`) still work.
  - **Controls is now Driving**, so it isn't confused with Controller.
  - **Gearing** moved to the end of the menu, below a divider, as a tool.
  - **Opening a page** starts at its top, instead of at the last page's scroll position.
  - **The Devices list** on the Robot page links to the specs for each port.
  - **A Start button that can't be used** now looks greyed out, not green.
  - **README screenshots** show the new menu.
- **3D DualShock 4 rebuilt from reference drawings:**
  - **Outline:** traced from the Wikimedia Commons layout drawing (162 mm wide).
  - **Shell:** one smooth surface. The grips flow out of the body and bend down, and the stick bosses and button pods are blended in.
  - **Parts:** every part sits where it is on the real pad, sized to match. The D-pad has four separate arrows, and the touchpad is full size.
  - **View:** the default view shows the top of the pad.
- **3D EV3 brick** matched to a photo of the real one:
  - Real proportions (about 76 × 119 × 48 mm).
  - A raised light-grey screen housing that steps up from the white body.
  - The seam line between the screen and the buttons.
  - White sides with Technic holes, and a grey EV3 band along the bottom.
- **Devices list** shows live readings from IR, ultrasonic, colour and gyro sensors.
- **Controller legend** chips are drawn as single pills again; they had a pill inside a pill.
- **Brick view:** the brick and its motors and sensors fit the card on wide screens. Unchecked ports show just their letter, so their labels no longer overlap.
- **README screenshots** show the 3D brick properly.

### Security
- **Motors can't stay on across a dropped link,** even one that comes straight back between two status checks: the console numbers each link and refuses input switched on for an earlier one, and forgets the last input when the link drops. Motors can't be switched on without a link.

## [0.7.0] - 2026-11-26

### Added
- **App versioning**:
  - `VERSION`, this changelog and `pc/version.py`.
  - The brick program reports its version (`V` line), and the console shows both.
- **Controller page**:
  - Step-by-step pairing for Bluetooth and USB, which ticks itself once the controller is seen.
  - What to do when the controller is asleep.
  - Battery, model and firmware, read through Windows (`pc/ds4_hid.py`), with no browser device picker.
- **Stick calibration**: **Calibrate** (rest position and full range), plus dead-zone and response-curve sliders, and **Reset**.
- **Status bar**: the controller's battery.
- **Controls page**: steering ports get a **Centre** control (nudge, **Set centre here**, **Go to 0°**).
- **`pc/tools/extract_libs.py`** copies the three jars the build needs from your own leJOS SD card.
- **Tests** for the link to the brick, WiFi setup and stick calibration.
- **Privacy check** (`pc/tools/privacy_check.py`, also run by the tests): it stops addresses, network names, secrets and SD-card files from being published.
- **Contributor guides:**
  - `AGENTS.md`: rules for people and coding agents.
  - `CLAUDE.md`.
- **README** with screenshots.

### Changed
- **Page layouts**:
  - Robot, Brick, Controller, Controls, Gearing and Connection were reworked.
  - Setup steps sit behind buttons instead of always-open cards.
- **Stop button**: clearer, and it shows when the motors are live.
- **README**: rewritten.

### Fixed
- **Motors off when the link drops**:
  - **Motors on** switches off when the link to the brick drops or the controller disconnects.
  - The robot no longer drives off by itself when the link comes back.
- **"Not used" ports**: a port switched to "Not used" while moving now stops.
- **Saving settings while driving** no longer re-centres the steering or drops the throttle.
- **Connections**:
  - Only one connection to the brick is opened at a time.
  - A brick that stops answering is dropped within 1.5 s.
  - Old commands no longer pile up during a WiFi stall.
- **Stop** can no longer be undone by a late input message.
- **Brick off**: when the brick is switched off, the console says "Not answering" instead of showing it as connected.
- **WiFi setup** works with network names that contain non-ASCII characters.

### Security
- **The console**:
  - answers only its own page
  - checks `Host` and `Origin`
  - needs its own header on every `/api/` call
  - limits request size
- **Brick program** (`powershock-wifi.jar`):
  - Lines are capped at 256 characters, and at most 32 motor tests can be queued.
  - Test turns are capped at ±3600° with a time limit, and steering angles at ±720°.
  - A silent client is dropped after 5 s.
  - Status is sent from its own thread, so a stuck connection can't block the safety stop.
- **SSH helper**: its temporary password file is removed on exit.

## [0.6.0] - 2026-11-25

### Added
- **Controls mapping**:
  - The console sends per-port commands (`P A=s:40 B=p:30:60 C=- D=-`): speed or steering angle for each motor port, with smoothing.
  - Presets: **Tank**, **Car**, **Fit to my motors**.
  - A `zero` test command sets a steering centre.
- **Gearing page**: speed vs. force with standard LEGO gears, in 3D.
- **Robot page**: a 3D DualShock 4 (three.js r187, vendored, MIT).

## [0.5.0] - 2026-11-25

### Added
- **Motor tests**:
  - `M <port> run|rotate|stop|zero` from the console's Devices panel.
  - Held runs stop 0.4 s after the last repeat.

## [0.4.0] - 2026-11-25

### Added
- **Hot-plug motors**:
  - A port is claimed only once a motor is detected there; large or medium is chosen by the detected type.
  - Unused ports keep detecting.

## [0.3.0] - 2026-11-25

### Added
- **Live status to the console** (`T ...` lines, 4 times a second): battery, what is plugged into each port, motor angles and speeds.
- **The web console** (`pc/ev3_console.py`):
  - Connection over Bluetooth or WiFi.
  - Brick details over SSH; brick WiFi setup.
  - Build and upload of the brick program.
  - A practice brick.

## [0.2.0] - 2026-11-25

### Added
- **Port check program** (`powershock-ports.jar`), printing JSON.
- **Motor ports released** when the receiver is stopped, so port detection keeps working.

## [0.1.0] - 2026-11-25

### Added
- **The first version**:
  - The WiFi/Bluetooth-network receiver (`l r a` lines on port 5000, 500 ms safety stop).
  - An experimental direct-Bluetooth DS4 driver over L2CAP via JNA.
  - Tank mixing.
  - A pygame client for the laptop.

[Unreleased]: https://github.com/fryzhykau/lego-ev3-powershock/compare/v0.8.0...HEAD
[0.8.0]: https://github.com/fryzhykau/lego-ev3-powershock/releases/tag/v0.8.0
[0.7.0]: https://github.com/fryzhykau/lego-ev3-powershock/releases/tag/v0.7.0
