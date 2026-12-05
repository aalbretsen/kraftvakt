"""Data passed in and out of the regulation engine."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime, tzinfo
from enum import StrEnum
from typing import Any

from .charging import ChargerReading, ChargingState
from .penalty import PenaltyState, RegulationAverage
from .waiting import RepeatedActivationCounter, RepeatedTurnOnCounter


@dataclass(frozen=True, slots=True)
class DecisionInput:
    """Snapshot of what a decision is based on.

    `now` is when the regulation window of the decision closed, and
    `window_start` when it started. `regulation_averages` are those of the
    windows closed since the previous decision. `power_sensor_lost` tells
    whether the power sensor was invalid when each of the last two windows
    closed. A variant missing from `variant_conditions` counts as false, and
    so does a charger group missing from `one_at_a_time_conditions`, which
    holds the groups whose one at a time is an expression.
    """

    now: datetime
    window_start: datetime
    regulation_average_w: float | None
    tariff_average_w: float | None
    regulation_averages: Sequence[RegulationAverage]
    power_sensor_valid: bool
    power_sensor_lost: bool
    variant_conditions: Mapping[str, bool] = field(default_factory=dict)
    one_at_a_time_conditions: Mapping[str, bool] = field(default_factory=dict)
    chargers: Mapping[str, ChargerReading] = field(default_factory=dict)
    excluded_appliances: frozenset[str] = frozenset()
    time_zone: tzinfo = UTC


@dataclass(frozen=True, slots=True)
class StartState:
    """How a start finds the appliances and chargers, so it keeps them as they are.

    `appliances_on` holds the appliances kept on, `current_variants` the
    current variant of each appliance, and `chargers_kept` the chargers kept
    activated at their minimum current. `moved` holds the appliances whose place
    in the priority list changed at a restart, handled at the first decision as
    if they had switched variant.
    """

    appliances_on: frozenset[str] = frozenset()
    current_variants: Mapping[str, str | None] = field(default_factory=dict)
    chargers_kept: frozenset[str] = frozenset()
    moved: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class TurnOnAppliance:
    """Run the action that turns the appliance on, as its variant does it."""

    appliance_id: str
    variant_id: str | None = None


@dataclass(frozen=True, slots=True)
class TurnOffAppliance:
    """Run the action that turns the appliance off, as its variant does it."""

    appliance_id: str
    variant_id: str | None = None


@dataclass(frozen=True, slots=True)
class ActivateCharger:
    charger_id: str


@dataclass(frozen=True, slots=True)
class DeactivateCharger:
    charger_id: str


@dataclass(frozen=True, slots=True)
class SetChargingCurrent:
    charger_id: str
    current_a: int


type Command = TurnOnAppliance | TurnOffAppliance | ActivateCharger | DeactivateCharger | SetChargingCurrent


def command_dict(command: Command) -> dict[str, Any]:
    """Return the command with its kind, since some kinds have the same fields."""
    return {"command": type(command).__name__, **{command_field.name: getattr(command, command_field.name) for command_field in fields(command)}}


def without_superseded(commands: Sequence[Command]) -> list[Command]:
    """Keep only the commands that decide where each appliance and charger ends up, in their order.

    An appliance keeps its last command, since switching a device off and on at
    once wears its relays. A charger keeps its last activation or deactivation
    with the current set before it, and its last current after it.
    """
    kept: set[int] = set()
    for indexes in _indexes_per_item(commands).values():
        changes = [index for index in indexes if isinstance(commands[index], TurnOnAppliance | TurnOffAppliance | ActivateCharger | DeactivateCharger)]
        currents = [index for index in indexes if isinstance(commands[index], SetChargingCurrent)]
        if not changes:
            kept.update(currents[-1:])
            continue
        last_change = changes[-1]
        kept.add(last_change)
        kept.update([index for index in currents if index < last_change][-1:])
        kept.update([index for index in currents if index > last_change][-1:])
    return [command for index, command in enumerate(commands) if index in kept]


def _indexes_per_item(commands: Sequence[Command]) -> dict[tuple[str, str], list[int]]:
    indexes: dict[tuple[str, str], list[int]] = {}
    for index, command in enumerate(commands):
        match command:
            case TurnOnAppliance(appliance_id) | TurnOffAppliance(appliance_id):
                item = ("appliance", appliance_id)
            case ActivateCharger(charger_id) | DeactivateCharger(charger_id) | SetChargingCurrent(charger_id):
                item = ("charger", charger_id)
        indexes.setdefault(item, []).append(index)
    return indexes


@dataclass(frozen=True, slots=True)
class ApplianceStepKey:
    """Identifies the step of an appliance, whichever variant is current."""

    appliance_id: str


@dataclass(frozen=True, slots=True)
class AmpereStepKey:
    """Identifies an ampere step of a charger, counted from 0."""

    charger_id: str
    index: int


type StepKey = ApplianceStepKey | AmpereStepKey


@dataclass(frozen=True, slots=True)
class Step:
    """A place in the order the regulation turns things on and off."""

    key: StepKey
    is_on: bool
    power_reserve_w: float | None
    can_turn_on: bool = True
    can_turn_off: bool = True
    holds_reserve: bool = False
    group_id: str | None = None


class WaitingReason(StrEnum):
    """Why the next step waits."""

    WAITING_TIME = "waiting_time"
    DAMPING = "damping"
    START_DELAY = "start_delay"


@dataclass(frozen=True, slots=True)
class Waiting:
    """What holds back the next step until `until`: its waiting time or its damping, or the start delay of the charger of `key`.

    The step is turned on at the first decision at or after `until`.
    """

    key: StepKey
    started_at: datetime
    until: datetime
    reason: WaitingReason = WaitingReason.WAITING_TIME


@dataclass(frozen=True, slots=True)
class PowerToFree:
    """How far the regulation average must drop before the next step may be turned on."""

    key: StepKey
    power_w: float


@dataclass(slots=True)
class RegulationState:
    """What the regulation keeps track of while it runs.

    `appliances_commanded_at` and `chargers_commanded_at` hold when each
    appliance and charger was last sent a command. `settling_since` holds when
    each settling step was turned on, and `damped_since` when each ampere step
    was taken back for power. `repeats` counts the steps turned on again, and
    `activations` the chargers activated again. `moved` holds the appliances
    whose place changed at a restart, until the first decision handles them.
    `still_charging` holds the chargers that were deactivated before the last
    decision and still were, but actively charging, with how many times their
    deactivation has been repeated since.
    """

    started_at: datetime | None = None
    appliances_on: set[str] = field(default_factory=set)
    current_variants: dict[str, str | None] = field(default_factory=dict)
    moved: frozenset[str] = frozenset()
    excluded_appliances: frozenset[str] = frozenset()
    waiting: Waiting | None = None
    power_to_free: PowerToFree | None = None
    settling_since: dict[StepKey, datetime] = field(default_factory=dict)
    damped_since: dict[AmpereStepKey, datetime] = field(default_factory=dict)
    repeats: RepeatedTurnOnCounter = field(kw_only=True)
    activations: RepeatedActivationCounter = field(kw_only=True)
    penalty: PenaltyState = field(default_factory=PenaltyState)
    safe_state: bool = False
    charging_groups: dict[str, ChargingState] = field(default_factory=dict)
    appliances_commanded_at: dict[str, datetime] = field(default_factory=dict)
    chargers_commanded_at: dict[str, datetime] = field(default_factory=dict)
    still_charging: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RepeatsDue:
    """When the command for each appliance and charger is repeated, by their ids."""

    appliances: dict[str, datetime]
    chargers: dict[str, datetime]


@dataclass(slots=True)
class OverrideChanges:
    """The chargers whose window override arms or ends at a decision."""

    armed: list[str] = field(default_factory=list)
    ended: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ChargedInWindowChanges:
    """The chargers that start or stop counting as charged in their charging window at a decision."""

    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class DecisionResult:
    """The commands of a decision, the window overrides that arm or end, and the chargers that start or stop counting as charged in their window."""

    commands: list[Command]
    overrides: OverrideChanges = field(default_factory=OverrideChanges)
    charged_in_window: ChargedInWindowChanges = field(default_factory=ChargedInWindowChanges)
