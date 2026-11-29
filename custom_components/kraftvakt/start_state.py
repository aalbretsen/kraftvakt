"""Finds the appliances and chargers as they are when the regulation starts, so a start keeps them so."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant

from .actions import action_leaves_state
from .config_model import ActionKind, Appliance, Charger, KraftvaktConfig
from .decision_input import charger_reading, excluded_appliances, variant_conditions
from .regulation.model import ApplianceStepKey, StartState
from .regulation.priority import current_variant
from .regulation.start import GroupPlace, Place, moved_appliances, places, places_on
from .settings import Settings


@dataclass(frozen=True, slots=True)
class PreviousRegulation:
    """The regulation that ran before a restart: its configuration, and what it had set."""

    config: KraftvaktConfig
    appliances_on: frozenset[str]
    current_variants: Mapping[str, str | None]


def _appliance_identity(appliance: Appliance) -> str | None:
    """Return what Kraftvakt turns on and off for the appliance; another one makes it a new appliance."""
    return appliance.entity_id


def _charger_identity(charger: Charger) -> tuple[object, ...]:
    """Return what Kraftvakt controls for the charger; another one makes it a new charger."""
    return (charger.device_id, charger.switched_by, charger.controlled_entity)


def released_items(previous: KraftvaktConfig, config: KraftvaktConfig) -> tuple[frozenset[str], frozenset[str]]:
    """Return the appliances and chargers of the previous configuration that are removed, or control something else now."""
    appliances = {appliance.id: _appliance_identity(appliance) for appliance in config.appliances}
    chargers = {charger.id: _charger_identity(charger) for charger in config.chargers}
    return (
        frozenset(appliance.id for appliance in previous.appliances if appliances.get(appliance.id) != _appliance_identity(appliance)),
        frozenset(charger.id for charger in previous.chargers if chargers.get(charger.id) != _charger_identity(charger)),
    )


def read_start_state(hass: HomeAssistant, settings: Settings, previous: PreviousRegulation | None) -> StartState:
    """Return how the start finds the appliances and chargers of the active configuration.

    At a restart while the regulation runs, an appliance is as the previous
    regulation had set it; else it is read from its entity where its actions
    tell what on and off look like, and guessed from the priority list where
    they do not. A charger whose car charges is kept, so it is not switched off
    and on again. An appliance that moved at a restart, or switched variant
    meanwhile, is handled as moved.
    """
    config = settings.config
    conditions = variant_conditions(hass, config)
    variants = {appliance.id: current_variant(appliance, conditions) for appliance in config.appliances}
    excluded_chargers = {charger.id for charger in config.chargers if settings.charger_switches(charger.id).excluded}
    chargers_kept = frozenset(
        charger.id
        for charger in config.chargers
        if charger.id not in excluded_chargers and (reading := charger_reading(hass, settings, charger)).car_connected and reading.actively_charging
    )
    excluded = excluded_appliances(settings)
    order = [place for place in places(config, variants) if not (isinstance(place, ApplianceStepKey) and place.appliance_id in excluded)]
    known = _known_appliances(previous, config)
    found_on: dict[Place, bool | None] = {GroupPlace(group.id): any(charger.id in chargers_kept for charger in group.chargers) for group in config.charger_groups}
    for appliance in config.appliances:
        if appliance.id in known and previous is not None:
            found_on[ApplianceStepKey(appliance.id)] = appliance.id in previous.appliances_on
        else:
            found_on[ApplianceStepKey(appliance.id)] = _found_on(hass, appliance, variants[appliance.id])
    appliances_on = frozenset(place.appliance_id for place in places_on(order, found_on) if isinstance(place, ApplianceStepKey))
    return StartState(appliances_on, variants, chargers_kept, _moved(previous, known, variants, order))


def _known_appliances(previous: PreviousRegulation | None, config: KraftvaktConfig) -> set[str]:
    """Return the appliances the previous regulation set, that control the same entity in the configuration."""
    if previous is None:
        return set()
    released, _ = released_items(previous.config, config)
    return {appliance.id for appliance in previous.config.appliances if appliance.id not in released}


def _moved(previous: PreviousRegulation | None, known: set[str], variants: Mapping[str, str | None], order: list[Place]) -> frozenset[str]:
    if previous is None:
        return frozenset()
    previous_order = [place for place in places(previous.config, previous.current_variants) if not isinstance(place, ApplianceStepKey) or place.appliance_id in known]
    switched_variant = {appliance_id for appliance_id in known if previous.current_variants.get(appliance_id) != variants.get(appliance_id)}
    return moved_appliances(previous_order, order) | switched_variant


def _found_on(hass: HomeAssistant, appliance: Appliance, variant_id: str | None) -> bool | None:
    """Return whether the entity of the appliance shows it on, by what its actions of the variant leave, None when that cannot be told."""
    state = hass.states.get(appliance.entity_id) if appliance.entity_id else None
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return None
    left_on = action_leaves_state(appliance.action(variant_id, "turn_on"), ActionKind.TURN_ON, state.state)
    left_off = action_leaves_state(appliance.action(variant_id, "turn_off"), ActionKind.TURN_OFF, state.state)
    evidence_on = left_on is True or left_off is False
    evidence_off = left_off is True or left_on is False
    return None if evidence_on == evidence_off else evidence_on
