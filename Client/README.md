# Adeept RaspClaws-Metal Desktop Client

Desktop clients for the Adeept RaspClaws-Metal hexapod (ADR015-Metal). There is one client per server profile: a browser shell (`web_client.py`) and a full control panel (`app_client.py`). The only third-party dependency is **PySide6** (Qt 6, with QtWebEngine and QtWebSockets).

The robot is a six-legged walker: twelve leg joints on PCA9685 channels 0–11, the camera gimbal on 12 (pan) and 13 (tilt), the ultrasonic on 14, plus an MPU6050, WS2812 strip, buzzer and three onboard LEDs.


| Mode | Client file | What it does |
| ---- | ----------- | ------------ |
| **web** | `web_client.py` | Desktop browser shell. Enter the robot IP, it loads the console the robot publishes on `http://<ip>:5000`. Controls, video and login all come from that web page. |
| **app** | `app_client.py` | Single-file client. WebSocket `8888` for commands plus MJPEG `5000` for video; transport and UI live in one file. |

Both clients talk to `Server/Server.py`; pick the one that matches `--mode`.

## app_client controls

| Panel | Controls |
| ----- | -------- |
| **Drive** | Forward / Backward, Turn Left / Turn Right (rotate on the spot), speed slider 0–100 (`wsB`), arrow keys work while the window has focus, Esc stops |
| **Gait** | Fast (`tripod`), Slow (`ripple`) — switches mid-walk and keeps walking |
| **Gimbal** | Cam Up / Cam Down (`tilt`) on the outer rows, Cam Left / Cam Right (`pan`) in the middle — same cross layout as Drive; press and hold, release stops that axis |
| **Balance** | Steady — MPU6050 levelling, one leg trim per corner; needs the IMU fitted |
| **Modes** | Automatic (`automatic`, ultrasonic obstacle avoidance), Keep Distance (`keepDistance`), Motion Get (`motionGet`), Find Color, Line Follow — exclusive toggles, off sends `stop` or `stopCV` |
| **Auxiliary** | Home (`DTS`, every joint back to its calibrated neutral), Buzzer Music |
| **Onboard LED** | P1 / P2 / P3 (`switch_N_on` / `switch_N_off`) |
| **WS2812 Lights** | Police, Rainbow, Flowing, Breath, RGB picker, Off (`policeOff`) |
| **Find Color** | Toggle, RGB picker or click the video to sample a colour (`findColorSet`) |
| **Line Follower** | CVFL toggle, white / black line (`CVFLColorSet`) |
| **Status bar** | TEMP / LOAD / RAM / BATT, polled every 3 s |

## Quick Start

Four steps: Python → PySide6 → server → client. The server runs on the Raspberry Pi, the client runs on your PC.

### 1. Install Python

Install **Python 3.10 or newer** (3.13 recommended) on the machine that will run the client.

**Windows**

Download the installer from [python.org](https://www.python.org/downloads/) and tick *Add python.exe to PATH*. Verify:

```powershell
python --version
```

**Linux (Debian / Ubuntu / Raspberry Pi OS)**

```bash
sudo apt update && sudo apt install -y python3 python3-venv python3-pip
python3 --version
```

**macOS**

Install with Homebrew, or use the python.org package:

```bash
brew install python@3.13
python3 --version
```

### 2. Install PySide6

Use a virtual environment so the system Python stays clean.

**Windows (PowerShell)**

```powershell
python -m pip install --upgrade pip
pip install PySide6
```

**Linux / macOS**

```bash
cd ~/Adeept_RaspClaws-Metal
python3 -m pip install --upgrade pip
pip install PySide6
```

### 3. Start the server in a mode (on the robot)

`Server/Server.py` takes `--mode app` or `--mode web`. The CLI flag overrides `server.mode` in `Server/runtime.yml`, which defaults to `web`. Vision (MJPEG on `5000`) starts with the server unless `server.vision.enabled` is false.

On the Raspberry Pi, in the repository root:

```bash
sudo killall python3
cd ~/Adeept_RaspClaws-Metal

# app
sudo python3 Server/Server.py --mode app

# web
sudo python3 Server/Server.py --mode web
```

Match the client to the mode: `app_client.py` against the `app` profile, `web_client.py` against the `web` profile.

### 4. Run the client

Run the client that matches the server mode. Please confirm your Raspberry Pi IP address and ensure this PC and the robot are on the same local area network.

**Windows**

```powershell
python Client\web_client.py --host 192.168.4.1     # web profile server
python Client\app_client.py --host 192.168.4.1     # app profile server
```

**Linux / macOS**

```bash
cd ~/Adeept_RaspClaws-Metal

python3 Client/web_client.py --host 192.168.4.1     # web profile server
python3 Client/app_client.py --host 192.168.4.1     # app profile server
```

Leave `--host` off and type the IP in the window instead; press Enter or click **Connect**.


## Files

| File | Purpose |
| ---- | ------- |
| `web_client.py` | web-mode desktop shell (QtWebEngine + address bar + fullscreen + JS log switch) |
| `app_client.py` | app-mode client, transport and UI merged into one file |
| `logo.png` | brand mark, shown in the top bar and used as the window icon |

## Notes and limits

The `app` profile runs without a password; the `web` profile expects `admin/123456`. The web shell only speaks the web profile — if the server runs in app mode, web login fails, so use `app_client.py`.

