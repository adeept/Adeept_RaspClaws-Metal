# Adeept RaspClaws-Metal for Raspberry Pi

Adeept RaspClaws-Metal (item code ADR015-Metal) is an open source six-legged walking robot for artificial intelligence, robotics enthusiasts and students. Twelve leg joints walk it with a choice of gaits, a pan/tilt camera gimbal carries the vision, and an MPU6050 keeps the body level on uneven ground. Everything runs on the Raspberry Pi in Python and is compatible with the following models: 3B, 3B+, 4B, 5, etc.

## Robot Layout

Top view, front towards the top. The numbers are PCA9685 channels: `hip` swings a leg fore and aft, `knee` lifts it. `lf` / `lm` / `lb` are the left front / mid / back legs, `rf` / `rm` / `rb` the right ones, each drawn as its own box and hinged to the side of the body. The ultrasonic sits at the front, ahead of the body, on a pan joint (channel 14); the camera gimbal is mounted on top, so it is drawn inside the body outline.

```
                                 FRONT
                         ┌───────────────────┐
                         │    ultrasonic     │
                         │    ch14 (pan)     │
                         └─────────┬─────────┘
                                   │
                      ┌────────────┬────────────┐
┌─────── lf ───────┐  │                         │  ┌─────── rf ───────┐
│  hip 0 · knee 1  │──┤         camera          ├──│ hip 10 · knee 11 │
└──────────────────┘  │        ch12 pan         │  └──────────────────┘
┌─────── lm ───────┐  │        ch13 tilt        │  ┌─────── rm ───────┐
│  hip 2 · knee 3  │──┤    (mounted on top)     ├──│  hip 8 · knee 9  │
└──────────────────┘  │                         │  └──────────────────┘
┌─────── lb ───────┐  │         B O D Y         │  ┌─────── rb ───────┐
│  hip 4 · knee 5  │──┤        top view         ├──│  hip 6 · knee 7  │
└──────────────────┘  │                         │  └──────────────────┘
                      └─────────────────────────┘
                                 REAR
```

## What is on the robot

| Part | Control |
| ---- | ------- |
| Six legs, two joints each | PCA9685 channels 0–11 (`lf`, `lm`, `lb`, `rb`, `rm`, `rf`) |
| Camera gimbal | pan on channel 12, tilt on channel 13 |
| Ultrasonic ranger | mounted on channel 14, so it can sweep left and right |
| MPU6050 | body tilt, used by the levelling mode |
| WS2812 strip | police / rainbow / flowing / breath effects, any RGB colour |
| Buzzer, OLED, three onboard LEDs, battery monitor | Robot HAT |


## Quick Start

### 1. Download
```bash
sudo git clone -b refactor https://github.com/adeept/Adeept_RaspClaws-Metal.git
```

### 2. Install dependencies and set up the service
From the repository root on the Raspberry Pi, run the installer with `sudo`. It enables SPI/I2C, downloads the dependent repositories listed in `product.yml`, installs the apt and Python packages, and registers the WiFi and robot auto-start services:

```bash
cd ~/Adeept_RaspClaws-Metal
sudo python3 install.py
```

The installer reboots the Pi when finished. After reboot, the robot server starts automatically.

### 3. Choose the control mode
The server supports two profiles, configured in `Server/runtime.yml`:

| Mode | Description |
|------|-------------|
| `app` | Mobile app control, no password |
| `web` | Browser control, login `admin` / `123456` |

Set the default mode in `Server/runtime.yml`:

```yaml
server:
  mode: app      # app or web
```

You can also override it on the command line:

```bash
cd ~
sudo killall python3
sudo python3 Adeept_RaspClaws-Metal/Server/Server.py --mode web
```

### 4. Connect and control
- **App mode**: open the Adeept mobile app and connect to the Pi over the robot's IP address.
- **Web mode**: open a browser and visit `http://<pi-ip>:5000`.
- **Desktop**: `Client/app_client.py` (app profile) or `Client/web_client.py` (web profile), see [Client/README.md](Client/README.md).

The control server listens on port `8888` by default; the camera stream is served on port `5000`. Both can be changed in `Server/runtime.yml`.

Press `Ctrl+C` to stop the server.


## Architecture

The backend is a single WebSocket server split into layers: routing, robot behavior, gait, and hardware/vision drivers. `Server.py` only parses commands and dispatches them; `Robot.py` owns the hardware, the behavior and the modes; the gait engine lives in `gait.py`; drivers live under `Hardware/`, `Motion/` and `Vision/`.

```mermaid
flowchart TD
    subgraph Client["Clients"]
        APP["Mobile App"]
        WEB["Browser"]
        DESK["Desktop Client"]
    end

    subgraph Server["Server/ (WebSocket server, port 8888)"]
        ROUTER["ControlRouter<br/>Server.py<br/>command table · auth · logging"]
        ROBOT["Robot<br/>Robot.py<br/>behavior · jog · modes · state"]
        RUNTIME[("runtime.yml<br/>app / web profiles · gait · servo")]

        subgraph GAIT["gait.py"]
            ENGINE["Gait · Leg<br/>tripod · ripple · tetrapod"]
        end

        subgraph MOT["Motion/"]
            BANK["ServoBank · Joint"]
            CAL["ServoCalibration"]
        end

        subgraph HW["Hardware/ drivers"]
            SERVO["PCA9685 · Servo"]
            LED["OnBoardLED · WS2812"]
            SENS["Ultrasonic · MPU6050"]
            PWR["BatteryMonitor · Buzzer · OLED · SystemInfo"]
        end

        subgraph VIS["Vision/"]
            CAM["CameraCapture"]
            PROC["VisionProcessor"]
            API["vision_api · Flask app"]
        end
    end

    APP -->|WebSocket| ROUTER
    WEB -->|WebSocket| ROUTER
    DESK -->|WebSocket| ROUTER
    RUNTIME -.->|loads profiles| ROUTER
    ROUTER --> ROBOT
    ROBOT --> ENGINE
    ENGINE --> BANK
    BANK --> CAL
    BANK --> SERVO
    ROBOT --> LED
    ROBOT --> SENS
    ROBOT --> PWR
    ROBOT --> API
    CAM --> PROC --> API
    PROC -.->|video stream :5000| WEB
```

### Layer responsibilities

| Layer | Module | Responsibility |
|-------|--------|----------------|
| Routing | `Server/Server.py` | WebSocket entry, authentication, command-table lookup and dispatch to a Robot method; app/web profiles loaded from `runtime.yml`. |
| Behavior | `Server/Robot.py` | Hardware composition, walking and turning, gimbal and press-and-hold jog, IMU levelling, automatic modes, sensors polling and OLED status. |
| Gait | `Server/gait.py` | Continuous six-leg gait engine: per-gait stride, lift and period, walking vector `(fore, sway)` and per-leg trim. |
| Motion | `Server/Motion/` | Servo bank, per-joint state and angle calibration (`neutral / direction / min / max`), plus the `python3 -m Motion.calibrate` CLI. |
| Hardware | `Server/Hardware/` | Per-device drivers: PCA9685 and servos, WS2812 and onboard LEDs, ultrasonic, MPU6050, battery, buzzer, OLED, system info. |
| Vision | `Server/Vision/` | Camera capture, frame processing (line tracking, colour detection, motion) and the API the Robot calls; streams frames to the browser. |
| Voice | `Server/Voice/` | Standalone speech recognition based on sherpa-onnx. |

The `app` and `web` command tables are kept separate under `server.modes` in `runtime.yml`, so each profile can be tuned independently.


## Gaits and calibration

The gait table lives in `runtime.yml`; each gait carries its own numbers because a foot that stands on five sixths of the cycle needs a slower cycle than one that is airborne half of it.

| Gait | Airborne | Default stride / lift / period | Reached by |
| ---- | -------- | ------------------------------ | ---------- |
| `tripod` | 50 % | 27° / 18° / 0.9 s | `fast` command, and forced by the automatic and vision modes |
| `ripple` | 17 % | 30° / 24° / 2.5 s | `slow` command |
| `tetrapod` | 33 % | 30° / 24° / 1.6 s | `runtime.yml` or `Robot.set_gait()` from Python |

Servo neutrals, directions and limits are stored per channel in `~/.adeept/servo_calibration.json`. Run the interactive tool once to build that table, because the factory defaults in `Motion/calibration.py` are only a starting layout:

```bash
cd ~/Adeept_RaspClaws-Metal/Server
sudo python3 -m Motion.calibrate
```

## Routines extension

`Server/Extensions/routines.py` holds `Routines`, a routine player that drives the same `ServoBank` but sits outside the control path: `Server.py` and `Robot.py` never import it, so the server has no routine command. Stop the server, then run one routine from the `Server` folder:

```bash
cd ~/Adeept_RaspClaws-Metal/Server
sudo python3 -m Extensions.routines                # the whole number
sudo python3 -m Extensions.routines nose 3         # nose taps, three loops
sudo python3 -m Extensions.routines nose 3 0.22    # same, a faster beat
```

| Routine | Move |
| ------- | ---- |
| `nose` | front legs straight ahead, the shins nod up and down in the air, the camera dips and lifts with them |
| `shimmy` | all six feet down, the body rocks on the knees and the gimbal swings with it |
| `scan` | the ultrasonic sweeps left and right, the camera follows part of it |
| `nod` | the camera tilts down and up on the gimbal |
| `shake` | the camera pans left and right, fast, body still |
| `routine` | nose, scan, nod, shimmy, shake, nose |



## Repository layout

```
Adeept_RaspClaws-Metal/
├── install.py            one-shot installer: interfaces, packages, services
├── product.yml           product code and the repositories install.py pulls
├── Server/
│   ├── Server.py         WebSocket router and command table
│   ├── Robot.py          hardware, behavior, modes
│   ├── gait.py           six-leg gait engine
│   ├── runtime.yml       profiles, gait, servo and sensor settings
│   ├── Hardware/         device drivers
│   ├── Motion/           servo bank, calibration, demo
│   ├── Extensions/       preset routines, outside the control path
│   ├── Vision/           camera capture, vision processing, Flask stream
│   ├── Voice/            optional speech recognition
│   └── dist/             prebuilt web console
└── Client/               PySide6 desktop clients, see Client/README.md
```


## Resources Links

[RobotName]: Adeept RaspClaws-Metal \
[Item Code]: ADR015-Metal \
[Official Raspberry Pi website]: https://www.raspberrypi.org/downloads/    \
[Official website]:  https://www.adeept.com/     


## Getting Support or Providing Advice

Adeept provides free and responsive product and technical support, including but not limited to:   
* Product quality issues 
* Product use and build issues
* Questions regarding the technology employed in our products for learning and education
* Your input and opinions are always welcome

We also encourage your ideas and suggestions for new products and product improvements
For any of the above, you may send us an email to:     \
Technical support: support@adeept.com      \
Customer Service: service@adeept.com


## About Adeept

Adeept was founded in 2015 and is a company dedicated to open source hardware and STEM education services. The Adeept technical team continuously develops new technologies, uses excellent products as technology and service carriers, and provides comprehensive tutorials and after-sales technical support to help users combine learning with entertainment. The main products include various learning kits and robots for Arduino, Raspberry Pi, ESP32 and BBC micro:bit.    \
Adeept is committed to assist customers in their education of robotics, programming and electronic circuits so that they may transform their creative ideas into prototypes and new and innovative products. To this end, our services include but are not limited to:   
* Educational and Entertaining Project Kits for Robots, Smart Cars and Drones
* Educational Kits to Learn Robotic Software Systems for Arduino, Raspberry Pi and micro: bit
* Electronic Component Assortments, Electronic Modules and Specialized Tools
* Product Development and Customization Services


## Copyright

Adeept brand and logo are copyright of Shenzhen Adeept Technology Co., Ltd. and cannot be used without written permission.
