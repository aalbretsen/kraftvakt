"""End-to-end tests of a start that keeps the appliances as they are, and of a restart with a new configuration."""

from datetime import timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, ServiceCall
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.kraftvakt.config_reader import read_config
from custom_components.kraftvakt.const import DOMAIN
from custom_components.kraftvakt.storage import STORAGE_KEY, STORAGE_VERSION

POWER_SENSOR = "sensor.han_power"
WINDOW = timedelta(seconds=60)
DEFAULT = {"mode": "default"}
CUSTOM_ON = {"mode": "custom", "action": [{"action": "light.turn_on", "target": {"entity_id": "{{ entity_id }}"}}]}


def appliance(appliance_id: str, domain: str = "light", **settings: Any) -> dict[str, Any]:
    return {"id": appliance_id, "entity_id": f"{domain}.{appliance_id}", "turn_on": DEFAULT, "turn_off": DEFAULT, **settings}


def hvac_mode(mode: str) -> dict[str, Any]:
    return {"mode": "domain", "domain_action": "climate_hvac_mode", "data": {"hvac_mode": mode}}


def temperature(value: float) -> dict[str, Any]:
    return {"mode": "domain", "domain_action": "climate_temperature", "data": {"temperature": value}}


def config_data(*appliances: dict[str, Any]) -> dict[str, Any]:
    return {
        "general": {"power_sensor": POWER_SENSOR, "power_limit_w": 10000, "regulation_window_s": 60, "wait_at_limit_s": 0},
        "appliances": list(appliances),
        "priority": [{"type": "appliance", "appliance_id": item["id"], "variant_id": None} for item in appliances],
    }


@pytest.fixture
def actions(hass: HomeAssistant) -> list[str]:
    """Record the actions that reach the lights and thermostats, in order."""
    recorded: list[str] = []

    def record(call: ServiceCall) -> None:
        detail = call.data.get("hvac_mode") or call.data.get("temperature")
        for entity_id in call.data["entity_id"]:
            recorded.append(" ".join(str(part) for part in (call.service.removeprefix("turn_"), entity_id, detail) if part is not None))

    for domain, service in (("light", "turn_on"), ("light", "turn_off"), ("climate", "set_hvac_mode"), ("climate", "set_temperature")):
        hass.services.async_register(domain, service, record)
    return recorded


async def setup_kraftvakt(hass: HomeAssistant, hass_storage: dict[str, Any], data: dict[str, Any]) -> MockConfigEntry:
    hass_storage[STORAGE_KEY] = {"version": STORAGE_VERSION, "minor_version": 1, "key": STORAGE_KEY, "data": data}
    hass.states.async_set(POWER_SENSOR, "1000", {ATTR_UNIT_OF_MEASUREMENT: "W"})
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry


async def advance(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(WINDOW)
    state = hass.states.get(POWER_SENSOR)
    assert state is not None
    hass.states.async_set(POWER_SENSOR, state.state, state.attributes)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_appliances_are_kept_as_their_entities_show_them(hass: HomeAssistant, hass_storage: dict[str, Any], actions: list[str]) -> None:
    """A light is on when it is on, and a thermostat in the HVAC mode its turn-on action sets."""
    hass.states.async_set("light.a", STATE_ON)
    hass.states.async_set("climate.b", "heat")
    hass.states.async_set("climate.c", STATE_OFF)
    hass.states.async_set("light.d", STATE_OFF)
    thermostat = {"turn_on": hvac_mode("heat"), "turn_off": hvac_mode("off")}

    await setup_kraftvakt(hass, hass_storage, config_data(appliance("a"), appliance("b", "climate", **thermostat), appliance("c", "climate", **thermostat), appliance("d")))

    assert actions == ["on light.a", "set_hvac_mode climate.b heat", "set_hvac_mode climate.c off", "off light.d"]


@pytest.mark.parametrize(
    ("states", "kept_on"),
    [
        ((STATE_ON, "heat", STATE_ON), ["a", "b", "c"]),
        ((STATE_ON, "heat", STATE_OFF), ["a", "b"]),
        ((STATE_OFF, "heat", STATE_ON), ["b", "c"]),
        ((STATE_OFF, STATE_UNAVAILABLE, STATE_OFF), []),
    ],
)
async def test_an_appliance_that_cannot_be_read_follows_the_priority_list(
    hass: HomeAssistant, hass_storage: dict[str, Any], actions: list[str], states: tuple[str, str, str], kept_on: list[str]
) -> None:
    """On when one below it is on, else as the one above it.

    A thermostat whose actions only set the temperature is heating either way,
    and a custom action does not tell what it leaves.
    """
    for entity_id, state in zip(("light.a", "climate.b", "light.c"), states, strict=True):
        hass.states.async_set(entity_id, state)
    by_temperature = appliance("b", "climate", turn_on=temperature(22), turn_off=temperature(8))

    entry = await setup_kraftvakt(hass, hass_storage, config_data(appliance("a"), by_temperature, appliance("c", turn_on=CUSTOM_ON)))

    assert sorted(entry.runtime_data.appliances_on) == kept_on


async def test_the_actions_of_the_current_variant_tell_how_it_is_found(hass: HomeAssistant, hass_storage: dict[str, Any], actions: list[str]) -> None:
    """In the variant «Cool» the thermostat is on in the mode cool, and it gets the turn-on of the variant."""
    hass.states.async_set("input_boolean.cool", STATE_ON)
    hass.states.async_set("climate.a", "cool")
    data = config_data(appliance("a", "climate", turn_on=hvac_mode("heat"), turn_off=hvac_mode("off")))
    data["appliances"][0]["variants"] = [{"id": "cool", "label": "Cool", "condition": {"type": "entity", "value": "input_boolean.cool"}, "actions": {"turn_on": hvac_mode("cool")}}]
    data["priority"].insert(0, {"type": "appliance", "appliance_id": "a", "variant_id": "cool"})

    entry = await setup_kraftvakt(hass, hass_storage, data)

    assert actions == ["set_hvac_mode climate.a cool"]
    assert entry.runtime_data.current_variants == {"a": "cool"}


async def test_restart_keeps_what_the_regulation_had_set_and_turns_off_what_is_removed(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer: FrozenDateTimeFactory, actions: list[str]
) -> None:
    """Removed appliances get the turn-off of the old configuration, and a new appliance at the top gets room from the lowest one that is on."""
    data = config_data(appliance("a"), appliance("b"), appliance("c"))
    entry = await setup_kraftvakt(hass, hass_storage, data)
    runtime = entry.runtime_data
    for _ in range(4):
        await advance(hass, freezer)
    assert runtime.appliances_on == {"a", "b", "c"}
    hass.states.async_set("light.new", STATE_OFF)
    changed = config_data(appliance("new"), appliance("a"), appliance("c"))
    await runtime.async_save_config(read_config(changed))
    actions.clear()

    runtime.async_restart_regulation()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert actions == ["off light.b", "off light.new", "on light.a", "on light.c"]
    actions.clear()
    hass.states.async_set(POWER_SENSOR, "9950", {ATTR_UNIT_OF_MEASUREMENT: "W"})
    while not actions:
        await advance(hass, freezer)
    assert actions == ["off light.c"]
