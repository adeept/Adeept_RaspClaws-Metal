#!/usr/bin/env python3
# File name   : Robot.py
# Website     : www.Adeept.com
# Author      : Adeept
"""
Adeept RaspClaws Metal: six legs, one gimbal, one ultrasonic, one IMU.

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
"""

import logging
import os
import subprocess
import threading
import time
import yaml

from Hardware import Ultrasonic
from Hardware.BatteryMonitor import BatteryMonitor
from Hardware.Buzzer import Buzzer
from Hardware.LED import OnBoardLED
from Hardware.OLED import OLED
from Hardware.SystemInfo import SystemInfo
from Hardware.WS2812 import WS2812
from Hardware.pca9685 import PCA9685
from Motion.calibration import ServoCalibration
from Motion.servo_bank import ServoBank
from Hardware.MPU6050 import MPU6050
from gait import GAITS, TUNING, Gait, Leg

_SERVER_DIR = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(_SERVER_DIR, "runtime.yml"), encoding="utf-8") as _f:
    _RUNTIME_CFG = yaml.safe_load(_f) or {}

_GAIT_CFG = _RUNTIME_CFG.get("gait") or {}
# Per-gait tuning: factory numbers from the body, runtime.yml overrides per gait
_GAIT_TUNING = {name: dict(values) for name, values in TUNING.items()}
for _name, _values in (_GAIT_CFG.get("table") or {}).items():
    _GAIT_TUNING.setdefault(str(_name).lower(), {}).update(_values or {})
_SERVO_CFG = _RUNTIME_CFG.get("servo") or {}
_JOG_CFG = _RUNTIME_CFG.get("jog") or {}
_BATTERY_CFG = _RUNTIME_CFG.get("battery") or {}
_STEADY_CFG = _RUNTIME_CFG.get("steady") or {}

logger = logging.getLogger(__name__)
__all__ = ["Robot"]


class Robot:
    # PCA9685
    PCA_BUS, PCA_ADDRESS, PWM_FREQ = 1, 0x5F, 50
    SERVO_COUNT = 16
    SERVO_MAX_VEL = float(_SERVO_CFG.get("max_vel", 200))
    SERVO_MAX_ACC = float(_SERVO_CFG.get("max_acc", 1000))

    # Wiring: The gait tables only know the leg names, so this map is
    # the one place that has to change when a servo is rewired.
    LEGS = (
        Leg("lf", 1, 0, 1),
        Leg("lm", 1, 2, 3),
        Leg("lb", 1, 4, 5),
        Leg("rb", -1, 6, 7),
        Leg("rm", -1, 8, 9),
        Leg("rf", -1, 10, 11),
    )
    PAN, TILT, SONAR = 12, 13, 14
    JOINTS = {"pan": PAN, "tilt": TILT, "sonar": SONAR}

    # Walking
    DEFAULT_SPEED = float(_GAIT_CFG.get("speed", 60))
    # Press-and-hold joint jog: degrees per step and step period
    JOG_STEP = float(_JOG_CFG.get("step", 4.0))
    JOG_PERIOD = float(_JOG_CFG.get("period", 0.06))

    # Servo ticker: the single clock of the robot
    # 0.02 s matches one PWM frame of the PCA9685 at 50 Hz. Writing faster than
    # that cannot change the pulse the servos actually see, and it leaves the
    # I2C bus a workable budget for all twelve channels inside one tick.
    TICK = 0.02
    # Diagnostics: report late ticks and the worst tick cost every few seconds.
    # Turn back on when chasing a hitch; it costs a little log noise per window.
    TICK_LOG = False

    # Buzzer startup chime
    STARTUP_BEEP = [["C5", 0.12]]
    # WS2812 startup breathing
    WS2812_BREATH = (0, 80, 255)

    # Obstacle avoidance
    AVOID_CLEAR_CM, AVOID_SLOW_CM = 40.0, 20.0
    AVOID_SPEED, AVOID_TURN = 0.8, 1.0
    AVOID_HOLD = 0.6

    # Keep_distance / follow
    FOLLOW_MIN_CM, FOLLOW_MAX_CM, FOLLOW_DEADBAND, FOLLOW_SPEED = 10.0, 20.0, 5.0, 0.8
    
    # Background mode tick
    MODE_TICK = 0.15

    # Vision tracking
    VISION_TICK, VISION_TIMEOUT = 0.1, 0.2
    VISION_SPEED, VISION_TURN, VISION_DEADBAND = 0.5, 0.5, 0.15
    # One-pole smoothing on the error, a dropped frame must not reset the gait.
    VISION_SMOOTH, VISION_MISS = 0.35, 5
    # Camera tilt while line following: degrees below neutral, 0 disables
    VISION_TILT, VISION_TILT_DURATION = 30.0, 0.4

    # IMU steady: per-leg lift trim that keeps the body level
    STEADY_GAIN = float(_STEADY_CFG.get("gain", 0.5))
    STEADY_LIMIT = float(_STEADY_CFG.get("limit", 30.0))
    STEADY_DEADBAND = float(_STEADY_CFG.get("deadband", 5.0))
    STEADY_PERIOD = float(_STEADY_CFG.get("period", 0.1))
    STEADY_SAMPLES = int(_STEADY_CFG.get("samples", 5))
    # Where each foot sits, (fore, side) in -1..1: pitch is weighted by fore,
    # roll by side, so a tilted body is levelled per corner.
    STEADY_POSITIONS = {"lf": (1, 1), "lm": (0, 1), "lb": (-1, 1),
                        "rb": (-1, -1), "rm": (0, -1), "rf": (1, -1)}

    # OLED status
    OLED_TITLE = "Adeept RaspClaws Metal"
    STATUS_TICK, NETWORK_TICK = 1.0, 60.0
    MODE_LABELS = {"stand": "STAND", "walk": "WALK", "avoid": "AVOID",
                   "follow": "FOLLOW", "steady": "STEADY",
                   "vision_line": "VIS LINE", "vision_color": "VIS COLOR",
                   "vision_motion": "VIS MOTION"}

    # Mode names
    VISION_MODES = ("vision_line", "vision_color", "vision_motion")

    def __init__(self, cal_path=None, vision=None, profile=None):
        # Runtime state
        self._profile = str(profile or "").lower()
        self._lock = threading.RLock()
        self._oled_lock = threading.Lock()
        self._oled_lines = None
        self._network = ("Offline", "-")
        self._status_stop = self._status_thread = None
        self._closed = False
        self._speed = max(0.0, min(100.0, self.DEFAULT_SPEED))
        self._mode = "stand"
        self._mode_stop = self._mode_thread = None
        self._avoid_side = -1
        self._avoid_angles = 45
        # Press-and-hold joint jog
        self._jog_stop = self._jog_thread = None
        self._jog_channel = None
        # Vision
        self._vision = vision
        self._vision_seq = 0
        self._vision_error = 0.0
        self._vision_miss = 0

        # PCA9685 and the sixteen joints
        self._pca = PCA9685(bus_num=self.PCA_BUS, address=self.PCA_ADDRESS, freq=self.PWM_FREQ)
        self._cal = ServoCalibration.load(path=cal_path, count=self.SERVO_COUNT)
        if self._cal.error:
            logger.info("calibration: %s (layout defaults in use)", self._cal.error)
        config = self._cal.to_config()
        for channel in config:
            config[channel].update(max_vel=self.SERVO_MAX_VEL, max_acc=self.SERVO_MAX_ACC)
        self._bank = ServoBank(pca=self._pca, count=self.SERVO_COUNT, config=config)
        # Boot pose: every joint to the neutral of its calibration entry
        self._bank.jump_all({ch: joint.neutral for ch, joint in enumerate(self._bank.joints)})

        # Gait engine
        self._gait = Gait(
            self._bank, self.LEGS, GAITS,
            name=_GAIT_CFG.get("name", "tripod"),
            tuning=_GAIT_TUNING,
            speed=self._speed / 100.0,
        )

        # Servo ticker: gait update and bank update share one dt
        self._ticker_stop = threading.Event()
        self._ticker = threading.Thread(target=self._tick_loop, name="robot-servo-tick", daemon=True)
        self._ticker.start()

        # Sensors and peripherals
        self._led = OnBoardLED()
        self._ultra = Ultrasonic()
        self._battery = BatteryMonitor(
            r_upper=float(_BATTERY_CFG.get("r_upper", 10)),
            r_lower=float(_BATTERY_CFG.get("r_lower", 10)),
            adc_vref=float(_BATTERY_CFG.get("adc_vref", 5.25)),
        )
        self._buzzer = Buzzer()
        self._system_info = SystemInfo()
        self._ws2812 = WS2812(bright=128)

        self._ws2812.start()
        self._ws2812.start_breath(*self.WS2812_BREATH)
        self._buzzer.play(self.STARTUP_BEEP)

        self._imu = None
        try:
            self._imu = MPU6050()
        except Exception:
            logger.warning("MPU6050 is not available, steady mode disabled")

        self._oled = None
        try:
            self._oled = OLED()
        except Exception:
            logger.warning("Failed to initialize OLED, Please check whether the OLED is installed.")

        # Network is probed once at boot: _network_status forks ifconfig and iw,
        # and doing that from the status thread inside a servo tick stalls the
        # whole loop for a frame or more.
        self._network = self._network_status()

        if self._oled is not None:
            self._oled_status()
            self._status_stop = threading.Event()
            self._status_thread = threading.Thread(target=self._status_loop, args=(self._status_stop,), name="robot-status", daemon=True)
            self._status_thread.start()

    # ------------------------------------------------------------------
    # status display
    # ------------------------------------------------------------------
    def _network_status(self):
        try:
            config = subprocess.run(["ifconfig", "wlan0"], capture_output=True, text=True, timeout=0.5)
            ip = next((line.split()[1] for line in config.stdout.splitlines()
                       if line.strip().startswith("inet ") and len(line.split()) > 1), "")
            link = subprocess.run(["iw", "dev", "wlan0", "link"], capture_output=True, text=True, timeout=0.5)
            mode = "Station Mode" if "Connected" in link.stdout else "AP Mode"
        except Exception:
            mode = ""
            ip = ""
        return mode, ip

    def _battery_text(self):
        try:
            return "%.0f%%" % self._battery.read().percent
        except Exception:
            return "--"

    def _oled_status(self):
        if self._oled is None:
            return
        # One 128x64 page is a ~1 KiB I2C burst on the very bus the twelve
        # servos are written to: about 100 ms at 100 kHz and 25 ms at 400 kHz,
        # i.e. several tick periods. Never push it while the gait is running --
        # the page is refreshed by the status thread once the robot stops.
        if self._gait.moving:
            return
        net, ip = self._network
        mode = self.MODE_LABELS.get(self._mode, self._mode)
        profile = "Profile: " + (self._profile if self._profile else "-")
        lines = [self.OLED_TITLE, profile, "Net: " + net, "IP: " + ip,
                 "Bat:  " + self._battery_text(), "Mode: " + mode]
        if lines != self._oled_lines:
            with self._oled_lock:
                try:
                    self._oled.show_lines(lines, font_size=10, line_height=10)
                    self._oled_lines = lines
                except Exception as exc:
                    logger.warning("OLED status failed: %s", exc)

    def _status_loop(self, stop):
        while not stop.wait(self.STATUS_TICK):
            self._oled_status()

    def _set_mode(self, mode):
        if mode != self._mode:
            self._mode = mode
            self._oled_status()

    # ------------------------------------------------------------------
    # clock
    # ------------------------------------------------------------------
    def _tick_loop(self):
        stop, period, last = self._ticker_stop, self.TICK, time.monotonic()
        window, ticks, worst_gap, worst_work, late = last, 0, 0.0, 0.0, 0
        while not stop.is_set():
            now = time.monotonic()
            gap = now - last
            dt = min(gap, 0.05)          # a stalled loop must not teleport the legs
            last = now
            with self._lock:
                try:
                    self._gait.update(dt)
                    self._bank.update(dt)
                except Exception as exc:
                    logger.error("servo tick failed: %s", exc)
                    return
            if self.TICK_LOG:
                work = time.monotonic() - now
                ticks += 1
                worst_gap = max(worst_gap, gap)
                worst_work = max(worst_work, work)
                if gap > period * 1.5:
                    late += 1
                    logger.warning("late tick: gap %.1f ms, work %.1f ms (mode %s, phase %.2f)",
                                   gap * 1000.0, work * 1000.0, self._mode, self._gait._phase)
                if time.monotonic() - window >= 5.0:
                    logger.info("tick window: %d cycles, worst gap %.1f ms, worst work %.1f ms, %d late",
                                ticks, worst_gap * 1000.0, worst_work * 1000.0, late)
                    window, ticks, late = time.monotonic(), 0, 0
                    worst_gap = worst_work = 0.0
            stop.wait(max(0.0, period - (time.monotonic() - now)))

    def _stop_ticker(self):
        stop, self._ticker_stop = self._ticker_stop, None
        if stop is not None:
            stop.set()
        thread, self._ticker = self._ticker, None
        if thread is not None and thread.is_alive():
            thread.join(timeout=0.5)

    def _stop_status(self):
        stop, self._status_stop = self._status_stop, None
        if stop is not None:
            stop.set()
        thread, self._status_thread = self._status_thread, None
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)

    def _ensure_open(self):
        if self._closed:
            raise RuntimeError("Robot is closed")

    # ------------------------------------------------------------------
    # walking
    # ------------------------------------------------------------------
    def drive(self, speed=None, direction=1):
        """Walk forward or backward: speed 0..100 (None = the current set_speed)."""
        self._ensure_open()
        if speed is not None:
            self.set_speed(speed)
        if self._speed <= 0:
            self.stop()
            return
        fore = 1.0 if direction >= 0 else -1.0
        # A phone repeats the same hold command every second
        with self._lock:
            if self._mode == "walk" and self._gait.fore == fore and self._gait.sway == 0.0:
                return
        self._stop_mode()
        with self._lock:
            self._gait.walk(fore, 0.0, self._speed / 100.0)
        self._set_mode("walk")

    def turn(self, direction):
        """Rotate on the spot: all six legs sweep the same way, the body follows."""
        self._ensure_open()
        if self._speed <= 0:
            self.stop()
            return
        sway = 1.0 if direction > 0 else -1.0
        with self._lock:
            if self._mode == "walk" and self._gait.fore == 0.0 and self._gait.sway == sway:
                return
        self._stop_mode()
        with self._lock:
            self._gait.walk(0.0, sway, self._speed / 100.0)
        self._set_mode("walk")

    def _walk_at(self, fore=0.0, sway=0.0, speed=None):
        with self._lock:
            if fore or sway:
                self._gait.walk(fore, sway, speed if speed is not None else self._speed / 100.0)
            else:
                self._gait.stand(0.2)

    def stop(self):
        with self._lock:
            if self._mode == "stand" and not self._gait.moving:
                return                      # already standing: repeats are no-ops
        self._stop_mode()
        with self._lock:
            self._gait.stand()
        self._set_mode("stand")

    def halt(self):
        """stop() plus every joint back to its calibrated neutral."""
        self.stop()
        with self._lock:
            for joint in self._bank.joints:
                joint.move_to(joint.neutral)

    def set_speed(self, speed):
        speed = max(0.0, min(100.0, float(speed)))
        with self._lock:
            self._speed = speed
            self._gait.speed = speed / 100.0

    def set_led(self, port, status):
        """Switch one onboard LED: port 1..3, status 1 = on / 0 = off."""
        if self._led is not None:
            self._led.set_led(int(port), int(status))

    def set_gait(self, name):
        """Switch gait by name, one of this body's algorithms."""
        name = str(name).lower()
        with self._lock:
            self._gait.name = name
        return self._gait.name

    # ------------------------------------------------------------------
    # gimbal and joints
    # ------------------------------------------------------------------
    def _resolve(self, joint):
        """Joint name (pan / tilt / sonar) or channel number -> channel."""
        channel = joint if isinstance(joint, int) else self.JOINTS.get(str(joint).lower())
        if channel is None or not 0 <= channel < self.SERVO_COUNT:
            raise ValueError("joint must be one of %s, got %r" % (sorted(self.JOINTS), joint))
        return channel

    def gimbal(self, pan=None, tilt=None, duration=None):
        """Aim the camera gimbal; values are offsets around the calibrated neutral."""
        self._ensure_open()
        for channel, offset in ((self.PAN, pan), (self.TILT, tilt)):
            if offset is not None:
                self._move_offset(channel, float(offset), duration)

    def _move_offset(self, channel, offset, duration=None):
        with self._lock:
            joint = self._bank.joints[channel]
            joint.move_to(joint.to_absolute(offset), duration)

    def jog_joint(self, joint, direction):
        """Press-and-hold jog for pan, tilt or sonar."""
        channel = self._resolve(joint)
        self._ensure_open()
        self.jog_stop()
        direction = 1.0 if direction >= 0 else -1.0
        self._jog_channel = channel
        self._jog_stop = threading.Event()
        self._jog_thread = threading.Thread(target=self._jog_loop, args=(channel, direction),
                                            name="robot-jog-ch%d" % channel, daemon=True)
        self._jog_thread.start()

    def _jog_loop(self, channel, direction):
        stop, period, step = self._jog_stop, self.JOG_PERIOD, self.JOG_STEP
        while not stop.wait(period):
            with self._lock:
                joint = self._bank.joints[channel]
                target = joint.angle if joint.target is None else joint.target
                joint.move_to(target + direction * step)

    def jog_stop(self):
        """Hold every jogging joint at its current angle."""
        stop, self._jog_stop = self._jog_stop, None
        thread, self._jog_thread = self._jog_thread, None
        if stop is not None:
            stop.set()
        if thread is not None and thread.is_alive():
            thread.join(timeout=0.3)
        if self._jog_channel is not None:
            with self._lock:
                self._bank.joints[self._jog_channel].stop()
            self._jog_channel = None

    def steady(self):
        self._ensure_open()
        if self._imu is None:
            raise RuntimeError("MPU6050 is not available")
        self._start_mode("steady", self._steady_step, self.STEADY_PERIOD)

    def steady_off(self):
        if self._mode == "steady":
            self._stop_mode()

    def _steady_step(self):
        """One levelling tick: one IMU read in, six lift trims out.
        Due to the mounting orientation of the MPU6050, the pitch and roll need to be swapped here."""
        _roll, _pitch, _ = self._imu.get_rpy_averaged(self.STEADY_SAMPLES)
        roll = _pitch
        pitch = _roll
        pitch = 0.0 if abs(pitch) < self.STEADY_DEADBAND else pitch
        roll = 0.0 if abs(roll) < self.STEADY_DEADBAND else roll
        gain, limit = self.STEADY_GAIN, self.STEADY_LIMIT
        trim = {name: max(-limit, min(limit, gain * (pitch * fore + roll * side)))
                for name, (fore, side) in self.STEADY_POSITIONS.items()}
        self.gimbal(0.0, -pitch, duration=self.STEADY_PERIOD)
        with self._lock:
            self._gait.set_trim(trim)

    # ------------------------------------------------------------------
    # automatic modes
    # ------------------------------------------------------------------
    def automatic(self):
        self._start_mode("avoid", self._avoid_step)

    def keep_distance(self):
        self._start_mode("follow", self._follow_step)

    def vision_line(self):
        self._start_mode("vision_line", self._vision_line_step, self.VISION_TICK, vision_mode="findline")
        self.gimbal(0.0, self.VISION_TILT, self.VISION_TILT_DURATION)

    def vision_color(self):
        self._start_mode("vision_color", self._vision_color_step, self.VISION_TICK, vision_mode="findColor")
        self.gimbal(0.0, self.VISION_TILT/2, self.VISION_TILT_DURATION)

    def vision_motion(self):
        """Chase the largest moving object (Vision "watchDog")."""
        self._start_mode("vision_motion", self._vision_motion_step, self.VISION_TICK, vision_mode="watchDog")

    def _vision_result(self):
        seq, result = self._vision.wait_result(self._vision_seq, self.VISION_TIMEOUT)
        if result is None:
            return None
        self._vision_seq = seq
        return result

    def _vision_drive(self, error):
        self._vision_error += self.VISION_SMOOTH * (error - self._vision_error)
        sway = 0.0 if abs(self._vision_error) < self.VISION_DEADBAND else self._vision_error * self.VISION_TURN
        self._walk_at(self.VISION_SPEED, sway)

    def _vision_lost(self):
        """A frame without the target: keep walking, stand only after a few misses."""
        self._vision_miss += 1
        if self._vision_miss > self.VISION_MISS:
            self._walk_at()

    def _vision_line_step(self):
        result = self._vision_result()
        if result is not None and result.line_found:
            self._vision_miss = 0
            self._vision_drive(result.line_error)
        else:
            self._vision_lost()

    def _vision_color_step(self):
        result = self._vision_result()
        if result is not None and result.color_detected:
            self._vision_miss = 0
            self._vision_drive(result.color_error_x)
        else:
            self._vision_lost()

    def _vision_motion_step(self):
        self._vision_result()

    def _start_mode(self, mode, step, period=None, vision_mode=None):
        self._ensure_open()
        self._stop_mode()
        if self._gait.name != "tripod":
            with self._lock:
                self._gait.name = "tripod"

        if vision_mode is not None:
            self.gimbal(0.0, 0.0, duration=0.3)
            self._vision.set_mode(vision_mode)
            self._vision_seq = self._vision.result_seq()
            self._vision_error = 0.0
            self._vision_miss = 0
        with self._lock:
            self._gait.stand(0.3)
        self._mode = mode
        self._mode_stop = threading.Event()
        self._mode_thread = threading.Thread(target=self._mode_loop, args=(step, self._mode_stop, period), name="robot-" + mode, daemon=True)
        self._mode_thread.start()
        self._oled_status()

    def _stop_mode(self):
        previous = self._mode
        was_vision = previous in self.VISION_MODES
        stop, thread = self._mode_stop, self._mode_thread
        self._mode_stop = self._mode_thread = None
        if previous == "vision_line" or previous == "vision_color":
            self.gimbal(0.0, 0.0, duration=0.3)
        self._mode = "stand"
        if stop is not None:
            stop.set()
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        if previous == "steady":
            with self._lock:
                self._gait.set_trim()
        if was_vision and self._vision is not None and self._vision.is_running():
            self._vision.set_mode("none")
        if previous != "stand":
            self._oled_status()

    def _mode_loop(self, step, stop, period):
        while not stop.is_set():
            try:
                step()
            except Exception as exc:
                if not stop.is_set():
                    logger.error("%s failed: %s", step.__name__, exc)
                    if self._mode in self.VISION_MODES:
                        self.gimbal(0.0, 0.0, duration=0.3)
                return
            stop.wait(self.MODE_TICK if period is None else period)

    def _avoid_step(self):
        distance = self._ultra.get_distance()
        if distance > self.AVOID_CLEAR_CM:
            self._walk_at(self.AVOID_SPEED, 0.0)
        elif distance > self.AVOID_SLOW_CM:
            self._walk_at()
            time.sleep(self.AVOID_HOLD)
            sonar_joint = self._bank.joints[self.SONAR]
            sonar_joint.move_to(sonar_joint.neutral - self._avoid_angles, duration=0.3)
            time.sleep(self.AVOID_HOLD)
            left_distance = self._ultra.get_distance()
            sonar_joint.move_to(sonar_joint.neutral + self._avoid_angles, duration=0.6)
            time.sleep(self.AVOID_HOLD)
            right_distance = self._ultra.get_distance()
            sonar_joint.move_to(sonar_joint.neutral, duration=0.3)
            time.sleep(self.AVOID_HOLD)
            if left_distance > right_distance:
                self._avoid_side = -self._avoid_side
            self._walk_at(self.AVOID_SPEED, self._avoid_side * self.AVOID_TURN)
            time.sleep(self.AVOID_HOLD*2)
        else:
            self._walk_at(-self.AVOID_SPEED, 0.0)
        time.sleep(self.AVOID_HOLD)

    def _follow_step(self):
        distance = self._ultra.get_distance()
        if distance > self.FOLLOW_MAX_CM + self.FOLLOW_DEADBAND:
            self._walk_at(self.FOLLOW_SPEED, 0.0)
        elif distance < self.FOLLOW_MIN_CM - self.FOLLOW_DEADBAND:
            self._walk_at(-self.FOLLOW_SPEED, 0.0)
        else:
            self._walk_at()
        time.sleep(0.2)

    # ------------------------------------------------------------------
    # properties and lifecycle
    # ------------------------------------------------------------------
    @property
    def battery(self):
        return self._battery

    @property
    def buzzer(self):
        return self._buzzer

    @property
    def oled(self):
        return self._oled

    @property
    def system_info(self):
        return self._system_info

    @property
    def ws2812(self):
        return self._ws2812

    @property
    def mode(self):
        """stand / walk / avoid / follow / steady / vision_*."""
        return self._mode

    @property
    def gait(self):
        """Current gait name."""
        return self._gait.name

    def close(self):
        if self._closed:
            return
        self._stop_status()
        self._stop_mode()
        self.jog_stop()
        self._closed = True
        self._stop_ticker()
        with self._lock:
            self._bank.close()
            for device in (self._battery, self._buzzer, self._oled, self._led, self._ws2812, self._imu, self._ultra, self._system_info):
                if device is not None:
                    device.close()
            self._battery = self._buzzer = self._oled = self._led = None
            self._system_info = self._ws2812 = self._imu = self._ultra = self._system_info = None
            self._pca.deinit()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
        return False


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    with Robot() as robot:
        try:
            robot.set_speed(60)
            for gait_name in ("tripod", "ripple", "tetrapod"):
                print("gait:", robot.set_gait(gait_name))
                robot.drive(direction=1); time.sleep(3)
                robot.drive(direction=-1); time.sleep(2)
                robot.turn(-1); time.sleep(2)
                robot.turn(1); time.sleep(2)
                robot.stop(); time.sleep(0.5)

            robot.gimbal(pan=-30, tilt=10); time.sleep(0.6)
            robot.gimbal(pan=0, tilt=0); time.sleep(0.6)

            robot.steady(); time.sleep(4)
            print("steady:", robot.mode)
            robot.steady_off()

            robot.automatic(); time.sleep(4)
            robot.stop(); time.sleep(0.5)
            robot.keep_distance(); time.sleep(4)
            robot.halt()
        except KeyboardInterrupt:
            pass
        finally:
            robot.halt()
