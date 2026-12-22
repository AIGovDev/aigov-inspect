"""Inspect's setuptools discovery entry point."""
from .approval import wrapped_tools_only
from .fixture import inspect_fixture_update

__all__ = ["wrapped_tools_only", "inspect_fixture_update"]
