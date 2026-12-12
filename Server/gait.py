#!/usr/bin/env python3
# File name   : gait.py
# Website     : www.Adeept.com
# Author      : Adeept
import math
from Motion.profile import LINEAR

# Behaviour, not machine data: at speed 0 the stride does not collapse to zero.
SLOW_SCALE = 0.35

class Leg:
    """One leg: two channels and the mirror sign of the side it is mounted on."""
    __slots__ = ("name", "side", "swing", "lift")

    def __init__(self, name, side, swing, lift):
        self.name = name
        self.side = side
        self.swing = swing
        self.lift = lift

    def __repr__(self):
        return "Leg(%s, side=%+d, swing=%d, lift=%d)" % (self.name, self.side, self.swing, self.lift)


class Gait:
    """
    Continuous gait on top of a ``ServoBank``.

    The bank is retargeted every tick: each joint gets the offset of the
    current phase, and the bank's own ramps turn that into smooth motion.

    :param bank: ServoBank holding the leg channels
    :param legs: the body, one ``Leg`` per foot
    :param gaits: name -> {"duty": float, "phase": {leg name: offset}}
        ``duty`` is the share of the cycle a foot stands on, so ``1 - duty``
        is how long it spends in the air; ``phase`` delays a leg by that share
        of the cycle, so the leg with 0 lifts first and only the differences
        between the values matter.
    :param name: starting gait, first of ``gaits`` when omitted
    :param tuning: name -> {"stride": deg, "lift": deg, "period": s} for that
        gait; ``speed`` may be added to give a gait its own start speed.  Each
        gait carries its own numbers because a foot that is off the ground for
        a sixth of the cycle needs a slower cycle than one that is off for half.
    :param speed: 0..1, scales stride and cadence
    """

    def __init__(self, bank, legs, gaits, *, name=None, tuning, speed=1.0):
        """``tuning`` is machine tuning, so it has no default here: the body
        supplies its own and ``runtime.yml`` overrides it in the field."""
        if not legs or not gaits:
            raise ValueError("a gait needs at least one leg and one algorithm")
        self.bank = bank
        self.legs = tuple(legs)
        self.gaits = dict(gaits)
        self.tuning = {str(k).lower(): dict(v or {}) for k, v in (tuning or {}).items()}
        missing = [name_ for name_ in self.gaits if name_ not in self.tuning]
        if missing:
            raise ValueError("no tuning for %s" % ", ".join(missing))
        self.stride = self.lift = 0.0
        self.period = 0.05
        self.speed = min(1.0, max(0.0, float(speed)))
        self.name = name or next(iter(self.gaits))

        self._phase = 0.0
        self._fore = 0.0
        self._sway = 0.0
        self._moving = False
        self._trim = {}

    @property
    def name(self):
        return self._name

    @name.setter
    def name(self, value):
        value = str(value).lower()
        if value not in self.gaits:
            raise ValueError("gait must be one of %s, got %r" % (", ".join(self.gaits), value))
        self._check_table(value)
        self._name = value
        self._apply_tuning(value)

    def _apply_tuning(self, name):
        tune = self.tuning[name]
        self.stride = float(tune.get("stride", self.stride))
        self.lift = float(tune.get("lift", self.lift))
        self.period = max(0.05, float(tune.get("period", self.period)))
        if "speed" in tune:
            self.speed = min(1.0, max(0.0, float(tune["speed"])))
        if self.stride < 0.0 or self.lift < 0.0:
            raise ValueError("stride and lift must not be negative")

    @property
    def moving(self):
        return self._moving

    @property
    def fore(self):
        return self._fore

    @property
    def sway(self):
        return self._sway

    def _check_table(self, name):
        table = self.gaits[name]
        phase = table.get("phase") or {}
        known = {leg.name for leg in self.legs}
        missing = [leg.name for leg in self.legs if leg.name not in phase]
        if missing:
            raise ValueError("gait %r has no phase for %s" % (name, ", ".join(missing)))
        unknown = sorted(set(phase) - known)
        if unknown:
            raise ValueError("gait %r names legs this body has not: %s" % (name, ", ".join(unknown)))
        if not 0.0 < float(table.get("duty", 0.0)) <= 1.0:
            raise ValueError("gait %r needs a duty in (0, 1]" % name)

    def walk(self, fore=0.0, sway=0.0, speed=None):
        """
        Walk: ``fore`` is the advance (-1 back .. +1 forward), ``sway`` turns
        the body (-1 left .. +1 right); a zero command plants the feet.
        """
        fore, sway = float(fore), float(sway)
        span = abs(fore) + abs(sway)
        if span > 1.0:
            fore, sway = fore / span, sway / span
        if speed is not None:
            self.speed = min(1.0, max(0.0, float(speed)))
        self._fore, self._sway = fore, sway
        if fore or sway:
            self._moving = True
        else:
            self.stand()

    def stand(self, duration=0.35):
        self._moving = False
        self._fore = self._sway = 0.0
        self._phase = 0.0
        self._write(self._level(), duration)

    def stop(self):
        self.stand()

    def set_trim(self, offsets=None, duration=0.1):
        """Per-leg lift trim: positive raises that corner, negative lowers it.
        """
        known = {leg.name for leg in self.legs}
        self._trim = {name: float(value) for name, value in (offsets or {}).items()
                      if name in known}
        if not self._moving:
            self._write(self._level(), duration)

    # clock
    def update(self, dt):
        if not self._moving or dt <= 0.0:
            return False
        self._phase = (self._phase + dt / self._period_now()) % 1.0
        self._write(self._targets(), max(dt, 0.02))
        return True

    def _period_now(self):
        return self.period * (1.35 - 0.55 * self.speed)

    def _scale(self):
        return SLOW_SCALE + (1.0 - SLOW_SCALE) * self.speed

    # pose
    def _level(self):
        targets = {}
        for leg in self.legs:
            targets[leg.swing] = 0.0
            targets[leg.lift] = self._lift(leg, 0.0)
        return targets

    def _lift(self, leg, up):
        return leg.side * (up * self.lift * self._scale() - self._trim.get(leg.name, 0.0))

    def _targets(self):
        table = self.gaits[self._name]
        duty = float(table["duty"])
        air = 1.0 - duty
        stride = self.stride * self._scale()

        targets = {}
        for leg in self.legs:
            local = (self._phase - table["phase"][leg.name]) % 1.0
            if local < air:
                step = 2.0 * local / air - 1.0          # through the air, rear to front
                up = math.sin(math.pi * local / air)
            else:
                step = 1.0 - 2.0 * (local - air) / duty  # planted, carrying the body
                up = 0.0
            direction = leg.side * self._fore + self._sway
            targets[leg.swing] = direction * stride * step
            targets[leg.lift] = self._lift(leg, up)
        return targets

    def _write(self, targets, duration):
        self.bank.pose(targets, duration=duration, mode=LINEAR)


#: Factory tuning, one entry per gait: stride and lift in degrees, period in
#: seconds at full speed.  A foot that stands on 5/6 of the cycle is airborne
#: only 1/6 of it, so ``ripple`` needs twice the cycle of a tripod to reach the
#: same stride and lift.  runtime.yml overrides any entry, field by field.
TUNING = {
    "tripod": {"stride": 30.0, "lift": 12.0, "period": 0.9},
    "ripple": {"stride": 30.0, "lift": 24.0, "period": 1.6},
    "tetrapod": {"stride": 30.0, "lift": 24.0, "period": 2.5},
}

#: name -> duty factor and phase offset of every leg (lf/lm/lb, rf/rm/rb).
GAITS = {
    # alternating tripods: lf+rm+lb against rf+lm+rb
    "tripod": {
        "duty": 0.5,
        "phase": {"lf": 0.0, "lm": 0.5, "lb": 0.0,
                  "rf": 0.5, "rm": 0.0, "rb": 0.5},
    },
    # wave from the rear, one leg in the air at a time
    "ripple": {
        "duty": 5.0 / 6.0,
        "phase": {"lf": 4.0 / 6.0, "lm": 2.0 / 6.0, "lb": 0.0,
                  "rf": 5.0 / 6.0, "rm": 3.0 / 6.0, "rb": 1.0 / 6.0},
    },
    # two legs in the air, diagonally staggered: one front leg at a time
    "tetrapod": {
        "duty": 2.0 / 3.0,
        "phase": {"lf": 0.0, "lm": 1.0 / 3.0, "lb": 2.0 / 3.0,
                  "rf": 2.0 / 3.0, "rm": 1.0 / 3.0, "rb": 0.0},
    },
}


if __name__ == "__main__":
    for name, table in GAITS.items():
        feet = round(len(table["phase"]) * table["duty"])
        tune = TUNING[name]
        print("%-9s duty %.2f (%d feet down, %.0f%% in the air, period %.2fs)"
              "  stride %.0f lift %.0f"
              % (name, table["duty"], feet, 100.0 * (1.0 - table["duty"]),
                 tune["period"], tune["stride"], tune["lift"]))
