"""Unit tests for how a start finds the appliances from what can be read and the priority list."""

import pytest

from custom_components.kraftvakt.regulation.model import ApplianceStepKey
from custom_components.kraftvakt.regulation.start import GroupPlace, moved_appliances, places, places_on

from .configs import appliance, charger, make_config


def keys(*texts: str) -> list[ApplianceStepKey | GroupPlace]:
    """Return the places written as ``"a"`` for an appliance and ``"@g"`` for a charger group."""
    return [GroupPlace(text[1:]) if text.startswith("@") else ApplianceStepKey(text) for text in texts]


def test_places_are_the_current_variants_and_the_groups_without_the_essential_appliances() -> None:
    config = make_config(
        appliance("freezer", essential=True),
        appliance("heater", variants=("morning",)),
        "b",
        chargers=(charger("c1"),),
        priority=("freezer", "heater:morning", "b", "ev", "heater"),
    )

    assert places(config, {"heater": "morning"}) == keys("heater", "b", "@ev")
    assert places(config, {}) == keys("b", "@ev", "heater")


@pytest.mark.parametrize(
    ("found", "on"),
    [
        ({"a": True, "b": None, "c": True, "d": False}, {"a", "b", "c"}),
        ({"a": True, "b": None, "c": False, "d": None}, {"a", "b"}),
        ({"a": None, "b": None, "c": False, "d": True}, {"a", "b", "d"}),
        ({"a": None, "b": None, "c": None, "d": None}, set()),
        ({"a": False, "b": None, "c": None, "d": False}, set()),
    ],
)
def test_a_place_that_cannot_be_read_is_on_below_one_that_is_on_or_above_one_found_on(found: dict[str, bool | None], on: set[str]) -> None:
    order = keys("a", "b", "c", "d")

    assert places_on(order, {ApplianceStepKey(key): value for key, value in found.items()}) == set(keys(*on))


@pytest.mark.parametrize(("charging", "on"), [(True, {"a", "@ev", "b"}), (False, set())])
def test_a_charger_group_found_charging_counts_as_on(charging: bool, on: set[str]) -> None:
    order = keys("a", "@ev", "b")

    assert places_on(order, {GroupPlace("ev"): charging, ApplianceStepKey("a"): None, ApplianceStepKey("b"): None}) == set(keys(*on))


@pytest.mark.parametrize(
    ("previous", "new", "moved"),
    [
        (("a", "b", "c", "d", "e"), ("a", "e", "b", "c", "d"), {"e"}),
        (("a", "b", "c", "d"), ("b", "c", "d", "a"), {"a"}),
        (("a", "@ev", "b"), ("a", "b", "@ev"), {"b"}),
        (("a", "b"), ("a", "new", "b"), {"new"}),
        (("a", "b"), ("a", "b"), set()),
    ],
)
def test_only_the_appliances_outside_the_common_order_have_moved(previous: tuple[str, ...], new: tuple[str, ...], moved: set[str]) -> None:
    assert moved_appliances(keys(*previous), keys(*new)) == moved
