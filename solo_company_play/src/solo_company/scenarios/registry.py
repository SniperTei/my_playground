"""Scenario registry: @register("id") + get_scenario(id)."""

from __future__ import annotations

from typing import Type

_REGISTRY: dict[str, type] = {}


def register(scenario_id: str):
    def deco(cls):
        cls.id = scenario_id
        _REGISTRY[scenario_id] = cls
        return cls

    return deco


def get_scenario(scenario_id: str) -> Type:
    # make sure builtin plugins are loaded
    from . import content, direction, stock  # noqa: F401

    if scenario_id not in _REGISTRY:
        raise KeyError(f"unknown scenario '{scenario_id}', available: {sorted(_REGISTRY)}")
    return _REGISTRY[scenario_id]


def available_scenarios() -> list[str]:
    from . import content, direction, stock  # noqa: F401

    return sorted(_REGISTRY)
