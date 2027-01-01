"""Shared notes for the Swiss Avalanche Bulletin tests.

Tests that need a Home Assistant instance request `hass` and
`enable_custom_integrations`; the SLF and IMIS reads are patched per test.
"""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def bulletin_day(freezer):
    """The clock stands in the day the sample bulletins are valid for
    (2026-11-23 17:00 to 2026-11-24 17:00 local time): a bulletin that
    expired long ago reports nothing. A test moves on with `freezer`."""
    freezer.move_to("2026-11-24T09:00:00+00:00")
    return freezer
