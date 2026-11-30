"""Scenario plugins. Importing this package registers builtins."""

from . import content, direction, stock  # noqa: F401  (registration side effect)
from .registry import available_scenarios, get_scenario, register  # noqa: F401
