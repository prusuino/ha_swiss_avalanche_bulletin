"""The bulletin sensors of one location, set up end to end with the SLF
service patched: today's level, tomorrow's, the trend and the weather."""
from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.slf_avalanche.const import CONF_LATITUDE, CONF_LONGITUDE, CONF_MODE, CONF_NAME, DOMAIN, MODE_BULLETIN
from custom_components.slf_avalanche.coordinator import next_refresh

from .test_bulletin import UNRATED
from .test_bulletin_swiss import SWISS, with_hours

COORD = "custom_components.slf_avalanche.coordinator."


async def _setup(hass: HomeAssistant, bulletin: dict, region: str) -> MockConfigEntry:
    hass.config.language = "de"
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_MODE: MODE_BULLETIN, CONF_NAME: "Tour", CONF_LATITUDE: 46.8, CONF_LONGITUDE: 9.83},
        title="Tour",
        unique_id="46.8_9.83",
    )
    entry.add_to_hass(hass)
    with (
        patch(COORD + "async_resolve_sector", return_value={"sector_id": region, "sector_name": "Davos"}),
        patch(COORD + "async_get_bulletin", return_value=bulletin) as fetch,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert fetch.call_args.args[1] == "de"  # the bulletin in Home Assistant's language
    return entry


def _id(hass: HomeAssistant, entry: MockConfigEntry, key: str) -> str:
    return er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{key}")


async def test_rated_location(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = await _setup(hass, {"features": [SWISS]}, "5123")
    level = hass.states.get(_id(hass, entry, "danger_level"))
    assert level.state == "3"
    assert level.attributes["danger_level_detail"] == "3="
    assert level.attributes["active"] is True

    tomorrow = hass.states.get(_id(hass, entry, "danger_level_tomorrow"))
    assert tomorrow.state == "3"
    assert tomorrow.attributes["danger_level_detail"] == "3-"
    assert tomorrow.attributes["danger_text"] == "Erheblich"

    trend = hass.states.get(_id(hass, entry, "trend"))
    assert trend.state == "Abnehmend"
    assert trend.attributes["trend"] == "decreasing"

    snow = hass.states.get(_id(hass, entry, "new_snow_forecast"))
    assert snow.state == "6"
    assert snow.attributes["unit_of_measurement"] == "cm"
    assert hass.states.get(_id(hass, entry, "new_snow_last_24h")).state == "16"
    limit = hass.states.get(_id(hass, entry, "snowfall_limit"))
    assert limit.state == "unknown"
    assert limit.attributes["below_region"] is True

    # wind and temperature exist but are disabled by default
    registry = er.async_get(hass)
    for key in ("wind_forecast", "temperature_forecast", "temperature_now"):
        assert registry.async_get(_id(hass, entry, key)).disabled_by is er.RegistryEntryDisabler.INTEGRATION


async def test_unrated_location_reports_nothing(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = await _setup(hass, {"features": [UNRATED]}, "8226")
    level = hass.states.get(_id(hass, entry, "danger_level"))
    assert level.state == "unknown"
    assert level.attributes["active"] is False
    for key in ("danger_level_tomorrow", "trend", "new_snow_forecast", "snowfall_limit"):
        state = hass.states.get(_id(hass, entry, key))
        assert state.state == "unknown"
        assert "trend" not in state.attributes


async def test_the_running_hour(hass: HomeAssistant, freezer, enable_custom_integrations) -> None:
    freezer.move_to("2026-11-24T11:30:00+00:00")
    entry = await _setup(hass, {"features": [with_hours()]}, "5123")
    entity_id = _id(hass, entry, "snowfall_limit_now")
    limit = hass.states.get(entity_id)
    assert limit.state == "1500"
    assert (limit.attributes["min_m"], limit.attributes["max_m"]) == (1100, 1500)
    assert limit.attributes["below_region"] is False and limit.attributes["below_region_expected"] is True
    assert limit.attributes["until"] == "2026-11-24T16:00:00+00:00"
    assert limit.attributes["hourly"][1] == {"time": "2026-11-24T13:00:00+00:00", "value": 1200}

    # it moves on with the hour, without a new bulletin
    with patch(COORD + "async_get_bulletin", side_effect=TimeoutError):
        for hour, state, below in ((12, "1200", False), (13, "unknown", False), (14, "unknown", True), (15, "1100", False)):
            freezer.move_to(f"2026-11-24T{hour}:00:00+00:00")
            entry.runtime_data.bulletin.last_update_success = True
            async_fire_time_changed(hass, dt_util.utcnow())
            await hass.async_block_till_done()
            entry.runtime_data.bulletin.last_update_success = True
            entry.runtime_data.bulletin.async_update_listeners()
            limit = hass.states.get(entity_id)
            assert (limit.state, limit.attributes["below_region"]) == (state, below)


def test_the_next_bulletin_is_asked_for_when_it_is_due() -> None:
    now = dt_util.parse_datetime("2026-11-24T15:30:00+00:00")
    hour = timedelta(hours=1)
    assert next_refresh(None, now) == next_refresh("nonsense", now) == next_refresh("2026-11-24T18:00:00Z", now) == hour
    assert timedelta(minutes=31) <= next_refresh("2026-11-24T16:00:00Z", now) <= timedelta(minutes=35)
    assert next_refresh("2026-11-24T15:20:00Z", now) == timedelta(minutes=10)  # it is late
    assert next_refresh("2026-11-24T14:00:00Z", now) == hour


async def test_an_expired_bulletin_reports_nothing(hass: HomeAssistant, freezer, enable_custom_integrations) -> None:
    """The source keeps serving yesterday's bulletin: no value rather than a stale one."""
    freezer.move_to("2026-11-24T15:30:00+00:00")
    entry = await _setup(hass, {"features": [SWISS]}, "5123")  # valid until 16:00
    coordinator = entry.runtime_data.bulletin
    with patch(COORD + "async_get_bulletin", return_value={"features": [SWISS]}):
        # the next edition is a little late: the old one stands in for it
        freezer.move_to("2026-11-24T18:30:00+00:00")
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(_id(hass, entry, "danger_level")).state == "3"
        assert hass.states.get(_id(hass, entry, "trend")).state == "Abnehmend"

        freezer.move_to("2026-11-25T07:00:00+00:00")  # the next morning, still the old bulletin
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        level = hass.states.get(_id(hass, entry, "danger_level"))
        assert level.state == "unknown" and level.attributes["active"] is False
        assert level.attributes["valid_to"] is None
        for key in ("danger_level_tomorrow", "trend", "new_snow_forecast", "new_snow_last_24h", "snowfall_limit"):
            state = hass.states.get(_id(hass, entry, key))
            assert state.state == "unknown", key
            assert "trend" not in state.attributes and "by_elevation" not in state.attributes
        assert hass.states.get(_id(hass, entry, "region")).state == "Davos"  # the region itself stays

    # the new edition arrives: the values are back
    fresh = {"properties": {**SWISS["properties"], "validTime": {"startTime": "2026-11-25T07:00:00Z", "endTime": "2026-11-25T16:00:00Z"}}}
    with patch(COORD + "async_get_bulletin", return_value={"features": [fresh]}):
        await coordinator.async_refresh()
        await hass.async_block_till_done()
    assert hass.states.get(_id(hass, entry, "danger_level")).state == "3"


async def test_a_problem_with_an_empty_elevation(hass: HomeAssistant, freezer, enable_custom_integrations) -> None:
    """The bulletin may list a problem with "elevation": null."""
    freezer.move_to("2026-11-24T09:00:00+00:00")
    problem = {"problemType": "wind_slab", "dangerRatingValue": "considerable", "elevation": None, "aspects": ["N", "NE"]}
    feature = {"properties": {**SWISS["properties"], "avalancheProblems": [problem]}}
    entry = await _setup(hass, {"features": [feature]}, "5123")
    state = hass.states.get(_id(hass, entry, "problem_1"))
    assert state.state not in ("unknown", "unavailable")
    assert state.attributes["aspects"] == ["N", "NE"]
    assert state.attributes["elevation_from"] is None and state.attributes["elevation_to"] is None
