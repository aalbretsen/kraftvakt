"""Reading the stored and the received configuration into the model.

Home Assistant's editors may normalize the data from the panel, so missing
and empty values are tolerated and get defaults. A value of the wrong type is
an issue and is read as its default.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import Field, fields
from datetime import time
from enum import StrEnum
from typing import Any

from .config_model import (
    APPLIANCE_ACTION_KINDS,
    APPLIANCE_ACTION_MODES,
    CHARGER_ACTION_MODES,
    CHARGER_CONDITION_TYPES,
    EXPRESSION_TYPES,
    POWER_TYPES,
    TEMPERATURE_TYPES,
    ActionConfig,
    ActionMode,
    Appliance,
    Charger,
    ChargerGroup,
    ChargingWindow,
    Condition,
    ConditionType,
    ConfigValidationError,
    GeneralConfig,
    Issue,
    IssueLocation,
    ItemSwitches,
    KraftvaktConfig,
    PriorityEntry,
    PriorityEntryType,
    Variant,
    new_id,
)


def read_config(data: Mapping[str, Any]) -> KraftvaktConfig:
    """Read a configuration from JSON-friendly data.

    Missing settings get their default values and unknown keys are ignored.
    Raises ConfigValidationError if a value has the wrong type or format.
    """
    reader = ConfigReader()
    config = reader.config(data)
    if reader.issues:
        raise ConfigValidationError(reader.issues)
    return config


def read_switches[T: ItemSwitches](data: Mapping[str, Any], switch_type: type[T], section: str) -> dict[str, T]:
    """Read the switches of appliances or chargers by id from JSON-friendly data.

    Raises ConfigValidationError if a value has the wrong type.
    """
    reader = ConfigReader()
    switches = reader.switches(data, switch_type, section)
    if reader.issues:
        raise ConfigValidationError(reader.issues)
    return switches


class ConfigReader:
    """Reads JSON-friendly data into the model and collects type errors."""

    def __init__(self) -> None:
        self.issues: list[Issue] = []

    def config(self, data: Any) -> KraftvaktConfig:
        root = self._mapping(data, IssueLocation("general"), None)
        return KraftvaktConfig(
            general=self._general(root.get("general")),
            appliances=tuple(self._appliance(item) for item in self._list(root.get("appliances"), IssueLocation("appliances"))),
            priority=tuple(entry for item in self._list(root.get("priority"), IssueLocation("priority")) if (entry := self._priority_entry(item)) is not None),
            charger_groups=tuple(self._charger_group(item) for item in self._list(root.get("charger_groups"), IssueLocation("charger_groups"))),
        )

    def switches[T: ItemSwitches](self, data: Any, switch_type: type[T], section: str) -> dict[str, T]:
        switches = {}
        defaults = switch_type()
        for item_id, item in self._mapping(data, IssueLocation(section), None).items():
            location = IssueLocation(section, str(item_id))
            values = self._mapping(item, location, None)
            switches[str(item_id)] = switch_type(**{setting.name: self._bool(values, setting.name, getattr(defaults, setting.name), location) for setting in fields(switch_type)})
        return switches

    def _general(self, data: Any) -> GeneralConfig:
        location = IssueLocation("general")
        values = self._mapping(data, location, None)
        return GeneralConfig(**{setting.name: self._setting(values, setting, location) for setting in fields(GeneralConfig)})

    def _setting(self, values: Mapping[str, Any], setting: Field[Any], location: IssueLocation) -> Any:
        """Read a setting as text, a whole number or a number, as its type says."""
        kind = str(setting.type).split(" ")[0]
        if kind == "str":
            return self._text(values, setting.name, location)
        if kind == "int":
            return self._integer(values, setting.name, setting.default, location)
        return self._number(values, setting.name, setting.default, location)

    def _appliance(self, data: Any) -> Appliance:
        values = self._mapping(data, IssueLocation("appliances"), None)
        appliance_id = self._id(values, IssueLocation("appliances"))
        location = IssueLocation("appliances", appliance_id)
        return Appliance(
            id=appliance_id,
            entity_id=self._text(values, "entity_id", location),
            turn_on=self._action(values, "turn_on", location),
            turn_off=self._action(values, "turn_off", location),
            essential=self._bool(values, "essential", False, location),
            power_reserve_w=self._integer(values, "power_reserve_w", None, location),
            variants=tuple(self._variant(item, appliance_id) for item in self._list(values.get("variants"), location, "variants")),
            display_power=self._condition(values.get("display_power"), "display_power", location, POWER_TYPES),
            display_temperature=self._condition(values.get("display_temperature"), "display_temperature", location, TEMPERATURE_TYPES),
        )

    def _variant(self, data: Any, appliance_id: str) -> Variant:
        appliance_location = IssueLocation("appliances", appliance_id)
        values = self._mapping(data, appliance_location, "variants")
        variant_id = self._id(values, appliance_location)
        location = IssueLocation("appliances", appliance_id, f"variants.{variant_id}.")
        actions = self._mapping(values.get("actions"), location, "actions")
        return Variant(
            id=variant_id,
            label=self._text(values, "label", location) or "",
            condition=self._condition(values.get("condition"), "condition", location, EXPRESSION_TYPES) or Condition(ConditionType.TEMPLATE, ""),
            actions={name: self._action(actions, name, location) for name in APPLIANCE_ACTION_KINDS if name in actions},
        )

    def _priority_entry(self, data: Any) -> PriorityEntry | None:
        location = IssueLocation("priority")
        values = self._mapping(data, location, None)
        entry_type = values.get("type")
        if entry_type == PriorityEntryType.CHARGER_GROUP:
            group_id = self._text(values, "group_id", location)
            if group_id is None:
                self.issues.append(location.issue("invalid_type"))
                return None
            return PriorityEntry.for_charger_group(group_id)
        appliance_id = self._text(values, "appliance_id", location)
        if entry_type != PriorityEntryType.APPLIANCE or appliance_id is None:
            self.issues.append(location.issue("invalid_type"))
            return None
        return PriorityEntry.for_appliance(appliance_id, self._text(values, "variant_id", location))

    def _charger_group(self, data: Any) -> ChargerGroup:
        values = self._mapping(data, IssueLocation("charger_groups"), None)
        group_id = self._id(values, IssueLocation("charger_groups"))
        location = IssueLocation("charger_groups", group_id)
        defaults = ChargerGroup(id=group_id)
        return ChargerGroup(
            id=group_id,
            name=self._text(values, "name", location) or "",
            one_at_a_time=self._bool_or_expression(values, "one_at_a_time", defaults.one_at_a_time, location),
            dynamic_order=self._bool(values, "dynamic_order", defaults.dynamic_order, location),
            chargers=tuple(self._charger(item) for item in self._list(values.get("chargers"), location, "chargers")),
        )

    def _charger(self, data: Any) -> Charger:
        values = self._mapping(data, IssueLocation("chargers"), None)
        charger_id = self._id(values, IssueLocation("chargers"))
        location = IssueLocation("chargers", charger_id)
        defaults = Charger(id=charger_id)
        return Charger(
            id=charger_id,
            device_id=self._text(values, "device_id", location),
            switched_by=self._choice(values, "switched_by", defaults.switched_by, location),
            on_off_entity=self._text(values, "on_off_entity", location),
            activate=self._action(values, "activate", location, CHARGER_ACTION_MODES["activate"]),
            deactivate=self._action(values, "deactivate", location, CHARGER_ACTION_MODES["deactivate"]),
            set_current=self._action(values, "set_current", location, CHARGER_ACTION_MODES["set_current"]),
            min_current_a=self._integer(values, "min_current_a", defaults.min_current_a, location),
            max_current_a=self._integer(values, "max_current_a", defaults.max_current_a, location),
            min_current_power_w=self._integer(values, "min_current_power_w", defaults.min_current_power_w, location),
            car_connected=self._condition(values.get("car_connected"), "car_connected", location, CHARGER_CONDITION_TYPES),
            actively_charging=self._optional_condition(values.get("actively_charging"), "actively_charging", location, CHARGER_CONDITION_TYPES),
            charging_power=self._condition(values.get("charging_power"), "charging_power", location, POWER_TYPES),
            charging_window=self._charging_window(values, location),
            charge_until_disconnected=self._bool(values, "charge_until_disconnected", defaults.charge_until_disconnected, location),
            override_ends=self._choice(values, "override_ends", defaults.override_ends, location),
            cloud_controlled=self._bool(values, "cloud_controlled", defaults.cloud_controlled, location),
            start_delay_s=self._integer(values, "start_delay_s", defaults.start_delay_s, location),
            deactivate_on_fault=self._bool(values, "deactivate_on_fault", defaults.deactivate_on_fault, location),
            fault_flag=self._condition(values.get("fault_flag"), "fault_flag", location, CHARGER_CONDITION_TYPES),
        )

    def _action(
        self,
        values: Mapping[str, Any],
        key: str,
        location: IssueLocation,
        modes: tuple[ActionMode, ...] = APPLIANCE_ACTION_MODES,
    ) -> ActionConfig | None:
        action = values.get(key)
        if action is None:
            return None
        if isinstance(action, Mapping) and action.get("mode") in modes:
            if action.get("mode") == ActionMode.DEFAULT:
                return ActionConfig(ActionMode.DEFAULT)
            entity_id = action.get("entity_id") or None
            if action.get("mode") == ActionMode.ENTITY and (entity_id is None or isinstance(entity_id, str)):
                return ActionConfig(ActionMode.ENTITY, entity_id=entity_id)
            domain_action = action.get("domain_action")
            data = action.get("data", {})
            if action.get("mode") == ActionMode.DOMAIN and isinstance(domain_action, str) and isinstance(data, Mapping):
                return ActionConfig(ActionMode.DOMAIN, domain_action=domain_action, data=dict(data))
            if action.get("mode") == ActionMode.CUSTOM:
                steps = action.get("action") or []
                if isinstance(steps, Mapping):
                    steps = [steps]
                if isinstance(steps, list) and all(isinstance(step, Mapping) for step in steps):
                    return ActionConfig(ActionMode.CUSTOM, tuple(dict(step) for step in steps))
        self.issues.append(location.issue("invalid_type", key))
        return None

    def _condition(
        self,
        condition: Any,
        field_name: str,
        location: IssueLocation,
        allowed: tuple[ConditionType, ...],
    ) -> Condition | None:
        if condition is None:
            return None
        if not isinstance(condition, Mapping):
            self.issues.append(location.issue("invalid_type", field_name))
            return None
        condition_type = condition.get("type")
        value = condition.get("value", "")
        states = condition.get("states", [])
        states_are_true = condition.get("states_are_true", True)
        valid_states = isinstance(states, list) and all(isinstance(state, str) for state in states) and isinstance(states_are_true, bool)
        if condition_type not in allowed or not isinstance(value, str) or not valid_states:
            self.issues.append(location.issue("invalid_type", field_name))
            return None
        if condition_type != ConditionType.STATE:
            return Condition(ConditionType(condition_type), value)
        return Condition(ConditionType.STATE, value, tuple(states), states_are_true)

    def _optional_condition(
        self,
        condition: Any,
        field_name: str,
        location: IssueLocation,
        allowed: tuple[ConditionType, ...],
    ) -> Condition | None:
        """Read a condition that is not set as not given, since an optional condition left empty is not missing."""
        read = self._condition(condition, field_name, location, allowed)
        return read if read is not None and read.is_set else None

    def _charging_window(self, values: Mapping[str, Any], location: IssueLocation) -> ChargingWindow | None:
        data = values.get("charging_window")
        if data is None:
            return None
        window = self._mapping(data, location, "charging_window")
        start = self._time(window.get("start"))
        end = self._time(window.get("end"))
        if start is None or end is None:
            self.issues.append(location.issue("invalid_time", "charging_window"))
            return None
        return ChargingWindow(start, end)

    def _time(self, value: Any) -> time | None:
        if not isinstance(value, str):
            return None
        match = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", value)
        if match is None:
            return None
        hour, minute, second = (int(part or 0) for part in match.groups())
        if hour > 23 or minute > 59 or second > 59:
            return None
        return time(hour, minute, second)

    def _id(self, values: Mapping[str, Any], location: IssueLocation) -> str:
        return self._text(values, "id", location) or new_id()

    def _text(self, values: Mapping[str, Any], key: str, location: IssueLocation) -> str | None:
        value = values.get(key)
        if value is None or value == "":
            return None
        if not isinstance(value, str):
            self.issues.append(location.issue("invalid_type", key))
            return None
        return value

    def _choice[T: StrEnum](self, values: Mapping[str, Any], key: str, default: T, location: IssueLocation) -> T:
        value = values.get(key, default)
        if value not in tuple(type(default)):
            self.issues.append(location.issue("invalid_type", key))
            return default
        return type(default)(value)

    def _bool(
        self,
        values: Mapping[str, Any],
        key: str,
        default: bool,
        location: IssueLocation,
    ) -> bool:
        value = values.get(key, default)
        if not isinstance(value, bool):
            self.issues.append(location.issue("invalid_type", key))
            return default
        return value

    def _bool_or_expression(self, values: Mapping[str, Any], key: str, default: bool | Condition, location: IssueLocation) -> bool | Condition:
        value = values.get(key, default)
        if isinstance(value, bool):
            return value
        if isinstance(value, Mapping):
            return self._condition(value, key, location, EXPRESSION_TYPES) or default
        self.issues.append(location.issue("invalid_type", key))
        return default

    def _number[T: float | None](self, values: Mapping[str, Any], key: str, default: T, location: IssueLocation) -> float | T:
        value = values.get(key)
        if value is None:
            return default
        if isinstance(value, bool) or not isinstance(value, int | float):
            self.issues.append(location.issue("invalid_type", key))
            return default
        return float(value)

    def _integer[T: int | None](self, values: Mapping[str, Any], key: str, default: T, location: IssueLocation) -> int | T:
        value = self._number(values, key, None, location)
        if value is None:
            return default
        if not value.is_integer():
            self.issues.append(location.issue("not_integer", key))
            return default
        return int(value)

    def _mapping(self, data: Any, location: IssueLocation, key: str | None) -> Mapping[str, Any]:
        if data is None:
            return {}
        if not isinstance(data, Mapping):
            self.issues.append(location.issue("invalid_type", key))
            return {}
        return data

    def _list(self, data: Any, location: IssueLocation, key: str | None = None) -> list[Any]:
        if data is None:
            return []
        if not isinstance(data, list):
            self.issues.append(location.issue("invalid_type", key))
            return []
        return data
