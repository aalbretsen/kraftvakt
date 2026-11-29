"""Scenario tests for a start that keeps the appliances and chargers as they were found, and for what leaves the regulation at a restart."""

from custom_components.kraftvakt.regulation.charging import ChargerState
from custom_components.kraftvakt.regulation.model import StartState

from .configs import appliance, charger, make_config
from .scenario import Scenario, current, deactivate, off, on


def test_start_keeps_the_appliances_found_on_with_their_variant() -> None:
    """Each appliance gets the command for how it is kept, the essential ones on and the excluded ones off."""
    config = make_config(appliance("freezer", essential=True), appliance("heater", variants=("morning",)), "b", "c", "d")
    found = StartState(appliances_on=frozenset({"heater", "b", "d"}), current_variants={"heater": "morning"})

    scenario = Scenario(config, excluded=("d",), found=found)

    assert scenario.start_commands == [*on("freezer", "heater:morning", "b"), *off("c", "d")]
    assert scenario.engine.appliances_on == {"freezer", "heater", "b"}
    assert scenario.engine.current_variants == {"freezer": None, "heater": "morning", "b": None, "c": None, "d": None}


def test_kept_appliances_are_regulated_from_the_first_decision() -> None:
    """Above the limit the lowest one that is kept on is switched off, and below it the next one is turned on."""
    above = Scenario(make_config("a", "b", "c", wait_at_limit_s=0), found=StartState(appliances_on=frozenset({"a", "b"})))
    below = Scenario(make_config("a", "b", "c", wait_at_limit_s=0), found=StartState(appliances_on=frozenset({"a", "b"})))

    assert above.decide(10_500) == off("b")
    assert below.decide(1000) == on("c")


def test_kept_charger_gets_its_minimum_current_without_being_activated_again() -> None:
    """It is not starting, so the steps below it are turned on at once, and its car may get more current."""
    config = make_config("a", chargers=(charger("c1", start_delay_s=180),), priority=("ev", "a"), wait_at_limit_s=0)

    scenario = Scenario(config, found=StartState(chargers_kept=frozenset({"c1"})))
    scenario.draw("c1")

    assert scenario.start_commands == [*off("a"), *current("c1", 6)]
    assert scenario.decide(1000) == current("c1", 7)
    assert scenario.engine.chargers["c1"].state is ChargerState.CHARGING
    assert scenario.engine.chargers["c1"].starting_until is None


def test_kept_charger_whose_car_does_not_draw_is_held_at_its_minimum() -> None:
    config = make_config("a", chargers=(charger("c1"),), priority=("ev", "a"), wait_at_limit_s=0)
    scenario = Scenario(config, found=StartState(chargers_kept=frozenset({"c1"})))

    assert scenario.decide(1000) == on("a")
    assert scenario.engine.chargers["c1"].current_a == 6


def test_moved_appliance_that_was_on_stays_on_when_the_step_above_is_on() -> None:
    """It gets no command, since the start sent it the turn-on of its variant."""
    found = StartState(appliances_on=frozenset({"a", "b"}), moved=frozenset({"b"}))
    scenario = Scenario(make_config("a", "b", "c", wait_at_limit_s=0), found=found)

    assert scenario.decide(1000) == on("c")


def test_moved_appliance_that_was_on_below_a_step_that_is_off_is_switched_off() -> None:
    found = StartState(appliances_on=frozenset({"a", "c"}), moved=frozenset({"c"}))
    scenario = Scenario(make_config("a", "b", "c", wait_at_limit_s=0), found=found)

    assert scenario.decide(1000) == [*off("c"), *on("b")]


def test_moved_appliance_that_was_off_above_steps_that_are_on_gets_room_from_the_lowest() -> None:
    found = StartState(appliances_on=frozenset({"a", "c", "d"}), moved=frozenset({"b"}))
    scenario = Scenario(make_config("a", "b", "c", "d", wait_at_limit_s=0), found=found)

    assert scenario.decide(9950) == off("d")
    assert scenario.decide(8000) == on("b")


def test_moved_essential_appliance_is_kept_on() -> None:
    found = StartState(moved=frozenset({"freezer"}))
    scenario = Scenario(make_config(appliance("freezer", essential=True), "a", wait_at_limit_s=0), found=found)

    assert scenario.start_commands == [*on("freezer"), *off("a")]
    assert scenario.decide(1000) == on("a")


def test_appliances_and_chargers_that_leave_get_the_commands_of_a_stop() -> None:
    """The essential appliances are kept on, as a stop keeps them."""
    config = make_config(appliance("freezer", essential=True), appliance("heater", variants=("morning",)), "b", chargers=(charger("c1"),))
    scenario = Scenario(config, found=StartState(appliances_on=frozenset({"heater", "b"}), current_variants={"heater": "morning"}))

    assert scenario.engine.release({"freezer", "heater"}, {"c1"}) == [*on("freezer"), *off("heater:morning"), *deactivate("c1")]
