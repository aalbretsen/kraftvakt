"""How a start that keeps the appliances as they are finds them, from what can be read and the priority list."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher

from ..config_model import KraftvaktConfig, PriorityEntryType
from .model import ApplianceStepKey


@dataclass(frozen=True, slots=True)
class GroupPlace:
    """The place of a charger group in the priority list."""

    group_id: str


type Place = ApplianceStepKey | GroupPlace


def places(config: KraftvaktConfig, current_variants: Mapping[str, str | None]) -> list[Place]:
    """Return the appliances that are steps, at the entry of their current variant, and the charger groups, highest first."""
    essential = {appliance.id for appliance in config.appliances if appliance.essential}
    order: list[Place] = []
    for entry in config.priority:
        if entry.type is PriorityEntryType.CHARGER_GROUP:
            order.append(GroupPlace(entry.group_id or ""))
        elif entry.appliance_id not in essential and current_variants.get(entry.appliance_id or "") == entry.variant_id:
            order.append(ApplianceStepKey(entry.appliance_id or ""))
    return order


def places_on(order: Sequence[Place], found_on: Mapping[Place, bool | None]) -> set[Place]:
    """Return the places that are on, where one that cannot be read is guessed from the fixed order.

    A place that cannot be read is on when a place below it is found on, since
    everything above a step that is on is on, and else as the place above it.
    """
    on: set[Place] = set()
    above = False
    for index, place in enumerate(order):
        found = found_on.get(place)
        is_on = found if found is not None else above or any(found_on.get(below) is True for below in order[index + 1 :])
        if is_on:
            on.add(place)
        above = is_on
    return on


def moved_appliances(previous_order: Sequence[Place], order: Sequence[Place]) -> frozenset[str]:
    """Return the appliances outside the longest order the previous and the new priority list have in common.

    So moving one appliance moves only that one, not every entry it passed.
    """
    matcher = SequenceMatcher(a=list(previous_order), b=list(order), autojunk=False)
    kept = {order[block.b + offset] for block in matcher.get_matching_blocks() for offset in range(block.size)}
    return frozenset(place.appliance_id for place in order if isinstance(place, ApplianceStepKey) and place not in kept)
