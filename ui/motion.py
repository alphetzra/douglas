"""Spring motion: every change keeps its momentum, so animations can be interrupted."""

import math
from dataclasses import dataclass


@dataclass
class Spring:
    """A damped spring. ``response`` is roughly its duration, ``damping`` 1 means no overshoot."""

    value: float
    target: float
    response: float = 0.42
    damping: float = 0.82
    velocity: float = 0.0

    @classmethod
    def at(cls, value: float, response: float = 0.42, damping: float = 0.82) -> "Spring":
        return cls(value, value, response, damping)

    def step(self, dt: float) -> float:
        """Advance by ``dt`` seconds. Exact in small slices, so a slow frame cannot explode."""
        omega = 2 * math.pi / self.response
        left = min(dt, 0.1)
        while left > 1e-6:
            slice_s = min(left, 1 / 240)
            pull = omega * omega * (self.target - self.value)
            drag = 2 * self.damping * omega * self.velocity
            self.velocity += (pull - drag) * slice_s
            self.value += self.velocity * slice_s
            left -= slice_s
        return self.value

    def snap(self) -> None:
        self.value, self.velocity = self.target, 0.0

    def settled(self, tolerance: float = 0.05) -> bool:
        return abs(self.target - self.value) < tolerance and abs(self.velocity) < tolerance * 8


def ease(progress: float) -> float:
    """Smooth start and end for plain fades."""
    x = min(max(progress, 0.0), 1.0)
    return x * x * (3 - 2 * x)
