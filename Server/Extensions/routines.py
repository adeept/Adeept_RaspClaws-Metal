#!/usr/bin/env python3
"""Run from the Server folder::
    python3 -m Extensions.routines             # the whole number
    python3 -m Extensions.routines nose 3      # one routine, three loops
"""
import os
import sys
import time
import yaml

from Motion.calibration import ServoCalibration
from Motion.profile import SCURVE
from Motion.servo_bank import ServoBank

LEGS = {"lf": 0, "lm": 2, "lb": 4, "rb": 6, "rm": 8, "rf": 10}
SIDE = {"lf": 1, "lm": 1, "lb": 1, "rb": -1, "rm": -1, "rf": -1}
PAN, TILT, SONAR = 12, 13, 14
REAR = ("lm", "lb", "rm", "rb")
FRONT = ("lf", "rf")

def _flat():
    return {name: (0.0, 0.0) for name in LEGS}

with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "runtime.yml"), encoding="utf-8") as _f:
    _servo = (yaml.safe_load(_f) or {}).get("servo") or {}
MAX_VEL = float(_servo.get("max_vel", 200.0))
MAX_ACC = float(_servo.get("max_acc", 1000.0))

class Routines:
    """Builds and plays routine frames on a shared ServoBank."""
    TICK = 0.02
    BEAT = 0.3
    BRACE = {"lm": 34.0, "rm": 34.0, "lb": -8.0, "rb": -8.0}
    CROUCH = 5.0
    NOSE_HIP = 80.0
    NOSE_LOW, NOSE_KNEE = 32.0, 96.0   # low end kept folded so the front foot stays off the floor
    NOSE_MID = 44.0
    NOSE_LEAN = 12.0
    NOSE_TILT_DOWN, NOSE_TILT_UP = 28.0, -18.0
    ROCK = 38.0
    ROUTINES = ("nose", "shimmy", "scan", "nod", "shake", "routine")

    def __init__(self, bank, tick=None):
        self.bank = bank
        self.tick = self.TICK if tick is None else float(tick)
        for joint in bank.joints:
            if joint.max_vel is None:
                joint.max_vel = MAX_VEL
            if joint.max_acc is None:
                joint.max_acc = MAX_ACC
        bank.jump_all({c: j.neutral for c, j in enumerate(bank.joints)})

    @classmethod
    def from_hardware(cls, cal_path=None):
        """Open the PCA9685 and calibration table, like Robot.py."""
        cal = ServoCalibration.load(path=cal_path)
        config = cal.to_config()
        for channel in config:
            config[channel].update(max_vel=MAX_VEL, max_acc=MAX_ACC)
        bank = ServoBank(count=cal.count, actuation_range=cal.actuation_range,
                         config=config)
        return cls(bank)

    def nose(self, taps=2):
        """Front legs ahead, then they nod with the gimbal, ends held in air."""
        brace = self._nose_stance()
        low = {name: (self.NOSE_HIP, self.NOSE_LOW) for name in FRONT}
        high = {name: (self.NOSE_HIP, self.NOSE_KNEE) for name in FRONT}
        frames = [(self._nose_stance(0.0), self.BEAT, {"tilt": 0}),
                  (dict(brace, **low), self.BEAT * 1.6, {"tilt": 0})]
        for _ in range(max(1, taps)):
            frames.append((dict(brace, **high), self.BEAT, {"tilt": self.NOSE_TILT_UP}))
            frames.append((dict(brace, **low), self.BEAT, {"tilt": self.NOSE_TILT_DOWN}))
        frames.append((dict(self._nose_stance(0.0), **low), self.BEAT, {"tilt": 0}))
        return frames

    def shimmy(self, beats=4):
        """All feet down; the body rocks on the knees and the head rocks too."""
        flat = _flat()
        left = {name: (0, self.ROCK if name[0] == "l" else 0) for name in LEGS}
        right = {name: (0, self.ROCK if name[0] == "r" else 0) for name in LEGS}
        frames = [(flat, self.BEAT, {"pan": 0, "sonar": 0})]
        for _ in range(beats):
            frames.append((left, self.BEAT, {"pan": -42, "sonar": -45, "tilt": 10}))
            frames.append((flat, self.BEAT * 0.5, {"pan": 0, "sonar": 0, "tilt": 0}))
            frames.append((right, self.BEAT, {"pan": 42, "sonar": 45, "tilt": 10}))
            frames.append((flat, self.BEAT * 0.5, {"pan": 0, "sonar": 0, "tilt": 0}))
        frames.append((flat, self.BEAT, {"pan": 0, "sonar": 0, "tilt": 0}))
        return frames

    def scan(self, sweeps=2, span=45.0):
        """Ultrasonic sweeps the room, the camera follows most of the turn."""
        flat = _flat()
        frames = []
        for _ in range(sweeps):
            frames.append((flat, self.BEAT * 1.6, {"sonar": span, "pan": span * 0.8}))
            frames.append((flat, self.BEAT * 1.6, {"sonar": -span, "pan": -span * 0.8}))
        frames.append((flat, self.BEAT, {"sonar": 0, "pan": 0}))
        return frames

    def nod(self, beats=3):
        """Camera nods; positive tilt looks down on this gimbal."""
        flat = _flat()
        frames = []
        for _ in range(beats):
            frames.append((flat, self.BEAT, {"tilt": 16}))
            frames.append((flat, self.BEAT, {"tilt": -10}))
        frames.append((flat, self.BEAT, {"tilt": 0}))
        return frames

    def shake(self, beats=4):
        """Fast pan left and right, body still."""
        flat = _flat()
        frames = []
        for _ in range(beats):
            frames.append((flat, self.BEAT * 0.6, {"pan": 24}))
            frames.append((flat, self.BEAT * 0.6, {"pan": -24}))
        frames.append((flat, self.BEAT * 0.6, {"pan": 0}))
        return frames

    def routine(self):
        """The whole number: nose, look around, shimmy, shake, nose."""
        return (self.nose(3) + self.scan(1) + self.nod(2) + self.shimmy(2)
                + self.shake(2))

    def play(self, name="routine", loops=1):
        """Run one routine by name, ``loops`` times, then stand still."""
        if name not in self.ROUTINES:
            raise ValueError("routine must be one of %s" % ", ".join(self.ROUTINES))
        loops = max(1, int(loops))
        self._apply(_flat(), {"pan": 0, "tilt": 0, "sonar": 0}, 0.4)
        self._hold(0.4)
        frames = sum((getattr(self, name)() for _ in range(loops)), [])
        for legs, seconds, *head in frames:
            need = self._apply(legs, head[0] if head else None, seconds * 0.7)
            self._hold(max(seconds, need))
        self._land()

    def close(self, release=False):
        """Put the feet down and stay powered; release only cuts the pulses."""
        self._land()
        if release:
            self.bank.close()

    def _nose_stance(self, lean=None):
        """Rear four with middle hips forward, body pitched ``lean`` nose-down."""
        lean = self.NOSE_LEAN if lean is None else lean
        return {name: (self.NOSE_MID if name[1] == "m" else self.BRACE[name],
                       self.CROUCH + (lean if name[1] == "m" else -lean))
                for name in REAR}

    def _land(self):
        self._apply(_flat(), {"pan": 0, "tilt": 0, "sonar": 0}, 0.3)
        self._settle(1.2)

    def _settle(self, timeout=1.2):
        """Pump until every joint has arrived, so the next frame starts clean."""
        end = time.monotonic() + timeout
        while self.bank.update(self.tick):
            if time.monotonic() >= end:
                return
            time.sleep(self.tick)

    def _apply(self, legs, head=None, duration=None, mode=SCURVE):
        """Send one pose and return the time the joints need for it."""
        offsets = {}
        for name, (hip, knee) in legs.items():
            offsets[LEGS[name]] = SIDE[name] * float(hip)
            offsets[LEGS[name] + 1] = SIDE[name] * float(knee)
        for channel, key in ((PAN, "pan"), (TILT, "tilt"), (SONAR, "sonar")):
            if head and key in head:
                offsets[channel] = float(head[key])
        if not offsets:
            return 0.0
        return self.bank.pose(offsets, duration=duration, mode=mode)

    def _hold(self, seconds):
        """Hold a pose for ``seconds``."""
        end = time.monotonic() + seconds
        while True:
            self.bank.update(self.tick)
            left = end - time.monotonic()
            if left <= 0.0:
                return
            time.sleep(min(self.tick, left))

def main(argv):
    arg = argv[1] if len(argv) > 1 else "routine"
    rest = argv[2:]
    robot = Routines.from_hardware()
    if len(rest) > 1 and rest[1].replace(".", "").isdigit():
        robot.BEAT = float(rest[1])
    try:
        robot.play(arg, int(rest[0]) if rest else 1)
    except KeyboardInterrupt:
        print("\nCtrl+C, feet down")
    finally:
        robot.close()


if __name__ == "__main__":
    main(sys.argv)
