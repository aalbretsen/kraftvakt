"""Scenario tests for repeating the command for the current state."""

from datetime import timedelta

from .configs import appliance, charger, make_config
from .scenario import (
    DECISION_INTERVAL,
    Scenario,
    activate,
    current,
    deactivate,
    off,
    on,
)

REPEAT_INTERVAL = timedelta(minutes=30)


def test_command_is_repeated_when_the_interval_has_passed() -> None:
    """Every start turns everything off, so the interval counts from the start."""
    scenario = Scenario(make_config("a", "b", chargers=(charger("c"),)))

    assert scenario.repeat(REPEAT_INTERVAL - timedelta(seconds=1)) == []
    assert scenario.repeat(timedelta(seconds=1)) == off("a", "b") + deactivate("c")
    assert scenario.repeat(REPEAT_INTERVAL - timedelta(seconds=1)) == []


def test_a_command_starts_the_interval_again() -> None:
    """A gets its command again 30 minutes after it was turned on, as its
    current variant does it."""
    scenario = Scenario(
        make_config(
            appliance("a", variants=("morning",)),
            "b",
            priority=("a:morning", "a", "b"),
            wait_at_limit_s=0,
        )
    )
    assert scenario.decide(9000, true=("morning",)) == on("a:morning")
    assert scenario.decide(9950, true=("morning",)) == []

    assert scenario.repeat(REPEAT_INTERVAL - 2 * DECISION_INTERVAL) == off("b")
    assert scenario.repeat(DECISION_INTERVAL) == on("a:morning")


def test_repeat_leaves_the_waiting_alone() -> None:
    """A repeat is not a switch, so the waiting time goes on."""
    scenario = Scenario(make_config("a", "b"))
    scenario.decide(9000)
    waiting = scenario.engine.waiting
    assert waiting is not None

    assert scenario.repeat(REPEAT_INTERVAL) == off("a", "b")
    assert scenario.engine.waiting == waiting


def test_charger_gets_its_current_while_activated_and_off_while_deactivated() -> None:
    """C1 charges at 8 A, and C2 waits since only one may charge at a time."""
    scenario = Scenario(
        make_config(
            chargers=(charger("c1", max_a=8), charger("c2", max_a=8)),
            wait_at_limit_s=0,
        )
    )
    scenario.draw("c1")
    assert scenario.decide(2000) == activate("c1")
    scenario.charge("c1", 8, average_w=2000)

    assert scenario.repeat(REPEAT_INTERVAL - 2 * DECISION_INTERVAL) == deactivate("c2")
    assert scenario.repeat(2 * DECISION_INTERVAL) == current("c1", 8)


def test_charger_with_a_fault_is_kept_deactivated() -> None:
    scenario = Scenario(make_config(chargers=(charger("c1"),), wait_at_limit_s=0))
    scenario.draw("c1")
    assert scenario.decide(2000) == activate("c1")
    scenario.set_charger("c1", fault=True)
    assert scenario.decide(2000) == deactivate("c1")

    assert scenario.repeat(REPEAT_INTERVAL) == deactivate("c1")


def test_excluded_appliances_and_chargers_are_left_alone() -> None:
    scenario = Scenario(make_config("a", "b", chargers=(charger("c1"), charger("c2"))))
    scenario.exclude("a")
    scenario.set_charger("c1", excluded=True)

    assert scenario.repeat(REPEAT_INTERVAL) == off("b") + deactivate("c2")


def test_safe_state_repeats_off() -> None:
    scenario = Scenario(make_config("a", wait_at_limit_s=0))
    scenario.turn_on("a")
    assert scenario.decide(None, sensor_valid=False, sensor_lost=True) == off("a")

    assert scenario.repeat(REPEAT_INTERVAL) == off("a")


def test_nothing_is_repeated_while_stopped() -> None:
    scenario = Scenario(make_config("a", chargers=(charger("c"),)))
    scenario.engine.stop()

    assert scenario.repeat(REPEAT_INTERVAL) == []


def test_cloud_controlled_charger_gets_no_repeated_commands_while_no_car_is_connected() -> None:
    """Only with evidence that no car is connected; the local charger is deactivated again."""
    scenario = Scenario(make_config(chargers=(charger("cloud", cloud_controlled=True), charger("local"))))
    scenario.set_charger("cloud", car_connected=False, car_disconnected=True)
    scenario.set_charger("local", car_connected=False, car_disconnected=True)

    assert scenario.repeat(REPEAT_INTERVAL) == deactivate("local")

    scenario.set_charger("cloud", car_disconnected=False)
    assert scenario.repeat(REPEAT_INTERVAL) == deactivate("cloud") + deactivate("local")


def test_activated_cloud_controlled_charger_gets_no_current_after_the_car_has_left() -> None:
    scenario = Scenario(make_config(chargers=(charger("c", cloud_controlled=True),), wait_at_limit_s=0))
    scenario.draw("c")
    scenario.charge("c", 8)
    scenario.draw("c", drawing=False)
    scenario.set_charger("c", car_connected=False, car_disconnected=True)
    assert scenario.decide(0) == current("c", 6)

    assert scenario.repeat(REPEAT_INTERVAL) == []


def test_repeats_are_due_an_interval_after_the_last_command() -> None:
    """A was turned on at the first decision; B is excluded, and the cloud-controlled charger has no car."""
    scenario = Scenario(make_config("a", "b", chargers=(charger("cloud", cloud_controlled=True), charger("local")), wait_at_limit_s=0), excluded=("b",))
    started = scenario.now
    scenario.set_charger("cloud", car_connected=False, car_disconnected=True)
    assert scenario.decide(0) == on("a")

    due = scenario.engine.repeats_due_at(scenario.excluded_appliances, frozenset(), frozenset({"cloud"}))

    assert due.appliances == {"a": scenario.now + REPEAT_INTERVAL}
    assert due.chargers == {"local": started + REPEAT_INTERVAL}


def test_no_repeats_are_due_while_stopped() -> None:
    scenario = Scenario(make_config("a", chargers=(charger("c"),)))
    scenario.engine.stop()

    due = scenario.engine.repeats_due_at(frozenset(), frozenset(), frozenset())

    assert (due.appliances, due.chargers) == ({}, {})


def test_deactivation_is_repeated_after_a_minute_while_the_charger_still_charges() -> None:
    """C charges although the start deactivated it. Without a start delay it gets the deactivation again
    a minute after its last command, four times, and then at the repeat interval."""
    scenario = Scenario(make_config(chargers=(charger("c"),)))
    scenario.set_charger("c", actively_charging=True)
    assert scenario.decide(20000) == []

    assert scenario.repeat(timedelta(0)) == deactivate("c")
    for _ in range(3):
        assert scenario.repeat(timedelta(seconds=59)) == []
        assert scenario.repeat(timedelta(seconds=1)) == deactivate("c")
    assert scenario.engine.chargers_still_charging == {"c": 4}
    assert scenario.repeat(REPEAT_INTERVAL - timedelta(seconds=1)) == []
    assert scenario.repeat(timedelta(seconds=1)) == deactivate("c")


def test_deactivation_is_repeated_after_the_start_delay_while_the_charger_still_charges() -> None:
    scenario = Scenario(make_config(chargers=(charger("c", start_delay_s=180),)))
    scenario.set_charger("c", actively_charging=True)
    assert scenario.decide(20000) == []

    assert scenario.repeat(timedelta(seconds=119)) == []
    assert scenario.repeat(timedelta(seconds=1)) == deactivate("c")


def test_a_charger_still_charging_is_followed_from_the_decision_after_its_deactivation_until_it_stops() -> None:
    """The decision that deactivates C reads it from before the command, so its charging does not count."""
    scenario = Scenario(make_config(chargers=(charger("c"),), wait_at_limit_s=0))
    scenario.draw("c")
    assert scenario.decide(2000) == activate("c")
    assert scenario.decide(20000) == deactivate("c")
    assert scenario.repeat(DECISION_INTERVAL) == []

    scenario.draw("c", drawing=False)
    scenario.set_charger("c", actively_charging=True)
    assert scenario.decide(20000) == []
    assert scenario.repeat(timedelta(0)) == deactivate("c")

    scenario.set_charger("c", actively_charging=False)
    assert scenario.decide(20000) == []
    assert scenario.repeat(timedelta(0)) == []
    assert scenario.engine.chargers_still_charging == {}


def test_a_charger_activated_again_is_no_longer_followed_as_still_charging() -> None:
    scenario = Scenario(make_config(chargers=(charger("c"),), wait_at_limit_s=0))
    scenario.set_charger("c", actively_charging=True)
    assert scenario.decide(20000) == []
    assert scenario.engine.chargers_still_charging == {"c": 0}

    assert scenario.decide(2000) == activate("c")
    assert scenario.engine.chargers_still_charging == {}
