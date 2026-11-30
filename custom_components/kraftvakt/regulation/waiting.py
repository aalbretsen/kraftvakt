"""Waiting time before a step is turned on."""

from __future__ import annotations

import math
from collections.abc import Hashable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

GROWTH_FROM_REPEAT: Final = 2
WAITING_STARTS_AT_UTILIZATION: Final = 0.5
SHARE_AT_PIVOT: Final = 0.8
PIVOT_CAP_FACTOR: Final = 0.999


@dataclass(frozen=True, slots=True)
class RepeatedTurnOnGrowth:
    increment: timedelta
    cap: timedelta

    @classmethod
    def from_waiting_at_limit(cls, wait_at_limit_s: float, increment_factor: float, increments: int) -> RepeatedTurnOnGrowth:
        """Return the growth, with the increment a share of the waiting at the limit."""
        increment = timedelta(seconds=wait_at_limit_s * increment_factor)
        return cls(
            increment=increment,
            cap=timedelta(seconds=wait_at_limit_s) + increment * increments,
        )


@dataclass(frozen=True, slots=True)
class WaitingCurve:
    """The share of the waiting time at the limit, by utilization of the limit.

    A normalized Hill function: no waiting up to half the limit, then a slow
    start through 80 % at the pivot, and the whole waiting time at the limit.
    """

    steepness: float
    shape: float

    @classmethod
    def from_settings(cls, steepness: float, pivot_percent: int) -> WaitingCurve:
        """Return the curve that passes through 80 % at the pivot."""
        pivot = _above_start(pivot_percent / 100)
        # A pivot the curve cannot reach at this steepness is capped silently.
        pivot = min(pivot, SHARE_AT_PIVOT ** (1 / steepness) * PIVOT_CAP_FACTOR)
        pivot_power = pivot**steepness
        shape = pivot_power * (1 - SHARE_AT_PIVOT) / (SHARE_AT_PIVOT - pivot_power)
        return cls(steepness, shape)

    def share(self, utilization: float) -> float:
        """Return the share, 0 to 1, for an average as a share of the limit."""
        power: float = _above_start(utilization) ** self.steepness
        if power == 0:
            return 0.0
        return power * (1 + self.shape) / (power + self.shape)


def _above_start(utilization: float) -> float:
    span = 1 - WAITING_STARTS_AT_UTILIZATION
    return min(1.0, max(0.0, (utilization - WAITING_STARTS_AT_UTILIZATION) / span))


def repeated_turn_on_waiting_time(repeat: int, wait_at_limit: timedelta, growth: RepeatedTurnOnGrowth) -> timedelta:
    return _whole_seconds(min(growth.cap, wait_at_limit + growth.increment * (repeat - GROWTH_FROM_REPEAT)))


def curve_waiting_time(average_w: float, limit_w: float, wait_at_limit: timedelta, curve: WaitingCurve) -> timedelta:
    return _whole_seconds(wait_at_limit * curve.share(average_w / limit_w))


def _whole_seconds(duration: timedelta) -> timedelta:
    return timedelta(seconds=math.floor(duration.total_seconds() + 0.5))


def waiting_time(
    average_w: float,
    limit_w: float,
    wait_at_limit: timedelta,
    curve: WaitingCurve,
    repeat: int,
    growth: RepeatedTurnOnGrowth,
) -> timedelta:
    """Return the waiting time before a step is turned on.

    `repeat` is the count from `RepeatedTurnOnCounter.upcoming_repeat()`.
    """
    if repeat >= GROWTH_FROM_REPEAT:
        return repeated_turn_on_waiting_time(repeat, wait_at_limit, growth)
    return curve_waiting_time(average_w, limit_w, wait_at_limit, curve)


class RepeatedTurnOnCounter:
    """Counts how many times the same step is turned on again.

    Every command the regulation sends for another step, forced or not, ends
    the count, and so does the step staying on or off for longer than
    `forgotten_after`, the longest an appliance can wait.
    """

    def __init__(self, forgotten_after: timedelta) -> None:
        self._forgotten_after = forgotten_after
        self._last_key: Hashable | None = None
        self._repeats = 0
        self._changed_at: datetime | None = None

    def record(self, key: Hashable, turned_on: bool, now: datetime) -> None:
        if key != self._last_key or self._forgotten(now):
            self._last_key = key
            self._repeats = 0
        elif turned_on:
            self._repeats += 1
        self._changed_at = now

    def upcoming_repeat(self, key: Hashable, now: datetime) -> int:
        """Return the count the step gets if it is turned on next, 0 if not again."""
        return self._repeats + 1 if key == self._last_key and not self._forgotten(now) else 0

    def reset(self, key: Hashable) -> None:
        if key == self._last_key:
            self._last_key = None
            self._repeats = 0

    def _forgotten(self, now: datetime) -> bool:
        return self._changed_at is not None and now - self._changed_at > self._forgotten_after

    def diagnostics(self) -> dict[str, Any]:
        return {"forgotten_after": self._forgotten_after, "last_key": self._last_key, "repeats": self._repeats, "changed_at": self._changed_at}


@dataclass(frozen=True, slots=True)
class _Activations:
    repeats: int
    activated: bool
    changed_at: datetime


class RepeatedActivationCounter:
    """Counts how many times each charger is activated again, the charger as one unit.

    Only its activations and deactivations count, and nothing else ends the
    count but `forget`, or the charger staying activated or deactivated for
    longer than `forgotten_after`, the longest a charger can wait.
    """

    def __init__(self, forgotten_after: timedelta) -> None:
        self._forgotten_after = forgotten_after
        self._chargers: dict[str, _Activations] = {}

    def record(self, charger_id: str, activated: bool, now: datetime) -> None:
        before = self._remembered(charger_id, now)
        if before is None:
            repeats = 0
        elif activated:
            repeats = 0 if before.activated else before.repeats + 1
        else:
            repeats = before.repeats
        self._chargers[charger_id] = _Activations(repeats, activated, now)

    def upcoming_repeat(self, charger_id: str, now: datetime) -> int:
        """Return the count the charger gets if it is activated next, 0 if not again."""
        activations = self._remembered(charger_id, now)
        return 0 if activations is None or activations.activated else activations.repeats + 1

    def forget(self, charger_id: str) -> None:
        self._chargers.pop(charger_id, None)

    def _remembered(self, charger_id: str, now: datetime) -> _Activations | None:
        activations = self._chargers.get(charger_id)
        if activations is None or now - activations.changed_at > self._forgotten_after:
            return None
        return activations

    def diagnostics(self) -> dict[str, Any]:
        return {"forgotten_after": self._forgotten_after, "chargers": self._chargers}
