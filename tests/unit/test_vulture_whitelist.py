"""
Guard against stale entries in vulture_whitelist.py.

Vulture only parses the whitelist, so an entry for a class or attribute that
no longer exists is silently accepted and keeps "hiding" nothing. Importing
the module resolves every name it lists, so a deleted or renamed symbol fails
here instead of rotting.
"""

import importlib

import pytest

pytestmark = [pytest.mark.unit, pytest.mark.architecture]


def test_whitelist_only_names_symbols_that_exist():
    # ImportError / AttributeError here means the whitelist names something
    # that was deleted or renamed: remove or update the entry.
    importlib.import_module("vulture_whitelist")
