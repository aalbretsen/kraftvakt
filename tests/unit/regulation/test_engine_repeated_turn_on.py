"""Scenario tests for increasing waiting time on repeated turn-on."""

from datetime import timedelta

from .configs import make_config
from .scenario import Scenario, off, on

ABOVE_LIMIT = 10_500
NO_LOAD = 0


def minutes_until_on(scenario: Scenario, appliance_id: str) -> float:
    """Decide without load until the appliance is on and return the waiting time.

    Without load, the waiting time from the curve is 0, so only persistent
    repeated turn-on makes the regulation wait.
    """
    assert scenario.decide(NO_LOAD) in ([], on(appliance_id))
    waiting_started = scenario.now
    while appliance_id not in scenario.engine.appliances_on:
        assert scenario.decide(NO_LOAD) in ([], on(appliance_id))
    return (scenario.now - waiting_started) / timedelta(minutes=1)


def cycle(scenario: Scenario, appliance_id: str) -> float:
    """Switch the appliance off above the limit and return the wait to turn it on."""
    assert scenario.decide(ABOVE_LIMIT) == off(appliance_id)
    return minutes_until_on(scenario, appliance_id)


def test_waiting_time_grows_on_repeated_turn_on() -> None:
    """From the second time on again: 5, 7.5, 10, 12.5 and then 15 minutes.

    Decisions come every minute, so half minutes are turned on at the next.
    After waiting 15 minutes, the appliance has been off for longer than the
    longest waiting time, so it is turned on as the first time and the count
    starts again.
    """
    scenario = Scenario(make_config("a"))
    scenario.turn_on("a")

    waits = [cycle(scenario, "a") for _ in range(8)]

    assert waits == [0, 5, 8, 10, 13, 15, 0, 5]


def test_waiting_time_grows_with_the_configured_step_and_cap() -> None:
    """Steps of a quarter of 4 minutes, 3 steps: 4, 5, 6 and then 7 minutes, the cap."""
    scenario = Scenario(make_config("a", wait_at_limit_s=240, appliance_repeat=(0.25, 3)))
    scenario.turn_on("a")

    waits = [cycle(scenario, "a") for _ in range(6)]

    assert waits == [0, 4, 5, 6, 7, 0]


def test_switching_another_appliance_resets_the_increase() -> None:
    """The increase is reset as soon as another appliance is switched."""
    scenario = Scenario(make_config("a", "b"))
    scenario.turn_on("a", "b")
    assert [cycle(scenario, "b") for _ in range(3)] == [0, 5, 8]

    assert scenario.decide(ABOVE_LIMIT) == off("b")
    assert scenario.decide(ABOVE_LIMIT) == off("a")

    assert minutes_until_on(scenario, "a") == 0
    assert minutes_until_on(scenario, "b") == 0
    assert cycle(scenario, "b") == 0
    assert cycle(scenario, "b") == 5


def test_appliance_waiting_the_longest_waiting_time_waits_it_all() -> None:
    """It has been off for longer than the 15 minutes one decision before its waiting of 15 minutes ends, and still waits them all.

    Its count starts again when it is turned on.
    """
    scenario = Scenario(make_config("a"))
    scenario.turn_on("a")
    assert [cycle(scenario, "a") for _ in range(5)] == [0, 5, 8, 10, 13]
    assert scenario.decide(ABOVE_LIMIT) == off("a")
    assert scenario.decide(NO_LOAD) == []

    assert scenario.decide(NO_LOAD, after=timedelta(minutes=14, seconds=30)) == []
    assert scenario.decide(NO_LOAD, after=timedelta(seconds=30)) == on("a")
    assert cycle(scenario, "a") == 0


def test_appliance_on_for_longer_than_the_longest_waiting_time_is_turned_on_as_the_first_time() -> None:
    """The longest waiting time is 15 minutes, 5 minutes at the limit and 4 steps of 2.5 minutes."""
    scenario = Scenario(make_config("a"))
    scenario.turn_on("a")
    assert [cycle(scenario, "a") for _ in range(3)] == [0, 5, 8]

    assert scenario.decide_many(NO_LOAD, 15) == [[]] * 15

    assert cycle(scenario, "a") == 0
    assert cycle(scenario, "a") == 5


def test_restart_resets_the_increase() -> None:
    """The counters for increasing waiting time start again."""
    scenario = Scenario(make_config("a"))
    scenario.turn_on("a")
    assert [cycle(scenario, "a") for _ in range(3)] == [0, 5, 8]

    scenario.engine.start(scenario.now)

    assert minutes_until_on(scenario, "a") == 0
    assert cycle(scenario, "a") == 0
    assert cycle(scenario, "a") == 5


def test_repeated_turn_on_still_needs_room_under_the_limit() -> None:
    """The appliance still needs room under the limit while the waiting runs."""
    scenario = Scenario(make_config("a"))
    scenario.turn_on("a")
    assert [cycle(scenario, "a") for _ in range(2)] == [0, 5]
    assert scenario.decide(ABOVE_LIMIT) == off("a")

    assert scenario.decide_many(NO_LOAD, 4) == [[], [], [], []]
    assert scenario.decide(10000) == []
    assert scenario.decide_many(NO_LOAD, 8) == [[]] * 8
    assert scenario.decide(NO_LOAD) == on("a")
