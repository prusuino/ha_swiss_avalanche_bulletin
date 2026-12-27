"""What happens when things go wrong or are unusual: the SLF does not answer,
a station disappears, a favourite is removed - plus the repair notices, the
diagnostics download and the names the entities get from the translations."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import aiohttp
import pytest
from multidict import CIMultiDict, CIMultiDictProxy
from yarl import URL
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er, issue_registry as ir
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.slf_avalanche import sensor
from custom_components.slf_avalanche.config_flow import _selected_stations, _station_title
from custom_components.slf_avalanche.const import (
    CONF_IMIS_STATIONS,
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_MODE,
    CONF_NAME,
    CONF_STUDY_PLOTS,
    DOMAIN,
    MODE_BULLETIN,
    MODE_IMIS,
    MODE_STUDY_PLOT,
)
from custom_components.slf_avalanche.coordinator import (
    ImisCoordinator,
    StudyPlotCoordinator,
    _StationCoordinator,
    async_resolve_sector,
)
from custom_components.slf_avalanche.diagnostics import (
    MAX_ITEMS,
    REDACTED,
    _compact,
    async_get_config_entry_diagnostics,
)
from custom_components.slf_avalanche.imis import async_fetch_daily_snow, async_fetch_stations, merge_records
from custom_components.slf_avalanche.issues import IssueReporter, async_clear_entry_issues
from custom_components.slf_avalanche.localization import danger_level_text, problem_type_text, t
from custom_components.slf_avalanche.study_plot import async_fetch_study_plot_stations

from .test_bulletin import RATED
from .test_logic import _Response, _Session

COORD = "custom_components.slf_avalanche.coordinator."
FLOW = "custom_components.slf_avalanche.config_flow."
BULLETIN_DATA = {CONF_MODE: MODE_BULLETIN, CONF_NAME: "Tour", CONF_LATITUDE: 46.8, CONF_LONGITUDE: 9.83}
WFJ = {"code": "WFJ2", "label": "Weissfluhjoch", "elevation": 2536}
KLO = {"code": "KLO2", "label": "Klosters", "elevation": 2147}


def _reading(**values) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    return {"values": values, "dates": {key: now for key in values}, "fields": set(values), "measure_date": now}


def _bulletin_entry() -> MockConfigEntry:
    return MockConfigEntry(domain=DOMAIN, data=BULLETIN_DATA, title="Tour", unique_id="46.8_9.83")


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> bool:
    entry.add_to_hass(hass)
    result = await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return result


def _issues(hass: HomeAssistant) -> set[str]:
    return {issue_id for domain, issue_id in ir.async_get(hass).issues if domain == DOMAIN}


# ------------------------------------------------------------------ bulletin


class _Status(_Response):
    def __init__(self, payload, status: int) -> None:
        super().__init__(payload)
        self.status = status


class _StatusSession:
    def __init__(self, payload, status: int = 200) -> None:
        self._response = _Status(payload, status)

    def get(self, url, **kwargs):
        return self._response


async def test_region_lookup(hass: HomeAssistant) -> None:
    found = _StatusSession({"sector_id": 5123, "sector_name": "Davos", "more": 1})
    with patch(COORD + "async_get_clientsession", return_value=found):
        assert await async_resolve_sector(hass, 46.8, 9.83) == {"sector_id": 5123, "sector_name": "Davos"}
    with (
        patch(COORD + "async_get_clientsession", return_value=_StatusSession(None, 404)),
        pytest.raises(UpdateFailed) as failure,
    ):
        await async_resolve_sector(hass, 47.5, 7.6)
    assert failure.value.translation_key == "no_region"
    assert failure.value.translation_domain == DOMAIN


async def test_location_without_region_raises_a_repair_notice(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = _bulletin_entry()
    with patch(COORD + "async_resolve_sector", side_effect=UpdateFailed("no region")):
        assert not await _setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert _issues(hass) == {f"region_unknown_{entry.entry_id}"}


async def test_unreachable_service_is_reported_with_a_translated_error(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = _bulletin_entry()
    with patch(COORD + "async_resolve_sector", side_effect=TimeoutError("slow")):
        assert not await _setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY

    other = MockConfigEntry(domain=DOMAIN, data={**BULLETIN_DATA, CONF_NAME: "Other"}, title="Other", unique_id="46.9_9.9")
    sector = patch(COORD + "async_resolve_sector", return_value={"sector_id": "5123", "sector_name": "Davos"})
    with sector, patch(COORD + "async_get_bulletin", return_value={"features": [RATED]}):
        assert await _setup(hass, other)
    coordinator = other.runtime_data.bulletin
    with patch(COORD + "async_get_bulletin", side_effect=TimeoutError("slow")):
        for _ in range(3):
            await coordinator.async_refresh()
    assert coordinator.last_exception.translation_key == "bulletin_unreachable"
    assert coordinator.last_exception.translation_placeholders == {"error": "timeout"}
    # three failures in a row: worth a notice, which the next good answer withdraws
    assert "unreachable_aws.slf.ch" in _issues(hass)
    with patch(COORD + "async_get_bulletin", return_value={"features": [RATED]}):
        await coordinator.async_refresh()
    assert "unreachable_aws.slf.ch" not in _issues(hass)


async def test_bulletin_entities_are_named_by_the_translations(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = _bulletin_entry()
    with (
        patch(COORD + "async_resolve_sector", return_value={"sector_id": "5123", "sector_name": "Davos"}),
        patch(COORD + "async_get_bulletin", return_value={"features": [RATED]}),
    ):
        assert await _setup(hass, entry)
    registry = er.async_get(hass)

    def state(key: str):
        return hass.states.get(registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{key}"))

    # device name, then the entity name of the translation key
    assert state("danger_level").name == "Swiss Avalanche Bulletin (Tour) Danger Level"
    assert state("region").name == "Swiss Avalanche Bulletin (Tour) Warning Region"
    assert state("problem_2").name == "Swiss Avalanche Bulletin (Tour) Avalanche Problem 2"
    assert state("trend").name == "Swiss Avalanche Bulletin (Tour) Danger Trend"
    # the icons come from icons.json, not from the entity
    assert "icon" not in state("danger_level").attributes

    problem = state("problem_1")
    assert problem.state == "Persistent Weak Layers"
    assert problem.attributes["danger_level"] == "moderate"
    assert problem.attributes["comment"] == "Old snow."
    assert state("problem_3").state == "unknown"  # the bulletin names two problems
    assert "danger_level" not in state("problem_3").attributes


def test_disabled_bulletin_values() -> None:
    data = {"wind_speed_forecast": 40, "wind_direction_forecast": "NW", "temperature_max": -3, "temperature_elevation_m": 2000}
    assert sensor._wind(None, data) == (40, {"direction": "NW"})
    assert sensor._temperature(None, data) == (-3, {"elevation_m": 2000})


# ------------------------------------------------------------------ stations


async def test_station_that_stops_answering(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = MockConfigEntry(domain=DOMAIN, title="IMIS", data={CONF_MODE: MODE_IMIS, CONF_IMIS_STATIONS: [WFJ, KLO]})
    down: set[str] = set()

    async def fetch(hass, code):
        if code in down:
            raise TimeoutError
        return _reading(snow_height=80.0)

    with (
        patch(COORD + "async_fetch_station_measurements", side_effect=fetch),
        # the daily values are an extra: without them the stations still report
        patch(COORD + "async_fetch_daily_snow", side_effect=TimeoutError),
    ):
        assert await _setup(hass, entry)
        coordinator = entry.runtime_data.imis
        klosters = "sensor.slf_imis_klo2_" + entry.entry_id[-4:].lower() + "_snow_height"
        assert hass.states.get(klosters).state == "80.0"
        assert hass.states.get(klosters).name == "IMIS Station Klosters (KLO2) Snow Depth"

        down.add("KLO2")
        for _ in range(12):
            await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(klosters).state == "unavailable"
        assert coordinator.last_update_success  # the other station still answers
        assert _issues(hass) == {f"imis_station_unavailable_KLO2_{entry.entry_id}"}

        down.clear()
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(klosters).state == "80.0"
        assert _issues(hass) == set()

        down.update({"WFJ2", "KLO2"})
        for _ in range(3):
            await coordinator.async_refresh()
        assert coordinator.last_exception.translation_key == "no_station_reachable"
        assert "unreachable_measurement-api.slf.ch" in _issues(hass)

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert _issues(hass) == set()  # unloading withdraws the entry's notices


async def test_an_outage_raises_one_notice_per_host(hass: HomeAssistant, enable_custom_integrations) -> None:
    """No internet for a night: every entry fails, one notice per SLF host,
    none per station or per entry."""
    sector = {"sector_id": "5123", "sector_name": "Davos"}
    bulletins = [
        _bulletin_entry(),
        MockConfigEntry(domain=DOMAIN, data={**BULLETIN_DATA, CONF_NAME: "Other"}, title="Other", unique_id="46.9_9.9"),
    ]
    imis = [
        MockConfigEntry(domain=DOMAIN, title="IMIS", data={CONF_MODE: MODE_IMIS, CONF_IMIS_STATIONS: [WFJ, KLO]}),
        MockConfigEntry(domain=DOMAIN, title="IMIS 2", data={CONF_MODE: MODE_IMIS, CONF_IMIS_STATIONS: [KLO]}),
    ]
    with (
        patch(COORD + "async_resolve_sector", return_value=sector),
        patch(COORD + "async_get_bulletin", return_value={"features": [RATED]}),
        patch(COORD + "async_fetch_station_measurements", return_value=_reading(snow_height=80.0)),
        patch(COORD + "async_fetch_daily_snow", return_value={}),
    ):
        for entry in bulletins + imis:
            assert await _setup(hass, entry)
    coordinators = [e.runtime_data.bulletin for e in bulletins] + [e.runtime_data.imis for e in imis]

    offline = aiohttp.ClientConnectorError(None, OSError("no route to host"))
    with (
        patch(COORD + "async_get_bulletin", side_effect=offline),
        patch(COORD + "async_fetch_station_measurements", side_effect=TimeoutError),
        patch(COORD + "async_fetch_daily_snow", side_effect=TimeoutError),
    ):
        for _ in range(24):  # longer than a station takes to raise its own notice
            for coordinator in coordinators:
                await coordinator.async_refresh()
    assert _issues(hass) == {"unreachable_aws.slf.ch", "unreachable_measurement-api.slf.ch"}

    # back online: the notice stays until every entry that held it is through
    with patch(COORD + "async_get_bulletin", return_value={"features": [RATED]}):
        await coordinators[0].async_refresh()
        assert "unreachable_aws.slf.ch" in _issues(hass)
        await coordinators[1].async_refresh()
    assert _issues(hass) == {"unreachable_measurement-api.slf.ch"}
    # and unloading the entries that still hold one withdraws it
    for entry in imis:
        assert await hass.config_entries.async_unload(entry.entry_id)
    assert _issues(hass) == set()


async def test_stations_the_service_refuses_are_named(hass: HomeAssistant, enable_custom_integrations) -> None:
    """The service answers, but not for these stations: a notice per station."""
    entry = MockConfigEntry(domain=DOMAIN, title="IMIS", data={CONF_MODE: MODE_IMIS, CONF_IMIS_STATIONS: [WFJ, KLO]})
    with (
        patch(COORD + "async_fetch_station_measurements", return_value=_reading(snow_height=80.0)),
        patch(COORD + "async_fetch_daily_snow", return_value={}),
    ):
        assert await _setup(hass, entry)
    request = aiohttp.RequestInfo(URL("https://measurement-api.slf.ch/x"), "GET", CIMultiDictProxy(CIMultiDict()))
    gone = aiohttp.ClientResponseError(request, (), status=404)
    with (
        patch(COORD + "async_fetch_station_measurements", side_effect=gone),
        patch(COORD + "async_fetch_daily_snow", return_value={}),
    ):
        for _ in range(12):
            await entry.runtime_data.imis.async_refresh()
    assert _issues(hass) == {
        f"imis_station_unavailable_WFJ2_{entry.entry_id}",
        f"imis_station_unavailable_KLO2_{entry.entry_id}",
    }


async def test_a_service_that_is_down_raises_the_host_notice(hass: HomeAssistant, enable_custom_integrations) -> None:
    """A server error for every station is the service being down: the host
    notice, no notice per station."""
    entry = MockConfigEntry(domain=DOMAIN, title="IMIS", data={CONF_MODE: MODE_IMIS, CONF_IMIS_STATIONS: [WFJ, KLO]})
    with (
        patch(COORD + "async_fetch_station_measurements", return_value=_reading(snow_height=80.0)),
        patch(COORD + "async_fetch_daily_snow", return_value={}),
    ):
        assert await _setup(hass, entry)
    request = aiohttp.RequestInfo(URL("https://measurement-api.slf.ch/x"), "GET", CIMultiDictProxy(CIMultiDict()))
    down = aiohttp.ClientResponseError(request, (), status=503)
    with (
        patch(COORD + "async_fetch_station_measurements", side_effect=down),
        patch(COORD + "async_fetch_daily_snow", return_value={}),
    ):
        for _ in range(12):
            await entry.runtime_data.imis.async_refresh()
    assert _issues(hass) == {"unreachable_measurement-api.slf.ch"}


async def test_removed_favourite_loses_its_device(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = MockConfigEntry(domain=DOMAIN, title="IMIS", data={CONF_MODE: MODE_IMIS, CONF_IMIS_STATIONS: [WFJ, KLO]})
    with (
        patch(COORD + "async_fetch_station_measurements", return_value=_reading(snow_height=80.0)),
        patch(COORD + "async_fetch_daily_snow", return_value={}),
    ):
        assert await _setup(hass, entry)
        devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        assert len(devices) == 2
        # the options win over the data; saving them reloads the entry
        hass.config_entries.async_update_entry(entry, options={CONF_IMIS_STATIONS: [WFJ]})
        await hass.async_block_till_done()
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert [d.name for d in devices] == ["IMIS Station Weissfluhjoch (WFJ2)"]


async def test_station_coordinators(hass: HomeAssistant) -> None:
    with pytest.raises(NotImplementedError):
        await _StationCoordinator(hass, [WFJ], "x", None, timedelta(hours=1))._async_fetch_measurements("WFJ2")
    # without an entry id there is nothing to report under Repairs
    plots = StudyPlotCoordinator(hass, [{"code": "5SE0", "label": "Sedrun"}], "Sedrun")
    with patch(COORD + "async_fetch_study_plot_measurements", side_effect=TimeoutError), pytest.raises(UpdateFailed):
        await plots._async_update_data()
    imis = ImisCoordinator(hass, [], "none")
    with patch(COORD + "async_fetch_daily_snow", return_value={}):
        assert await imis._async_update_data() == {}


async def test_station_lists_and_daily_values(hass: HomeAssistant) -> None:
    stations = [{"code": "WFJ2"}]
    with patch("custom_components.slf_avalanche.imis.async_get_clientsession", return_value=_Session(stations)):
        assert await async_fetch_stations(hass) == stations
    with patch("custom_components.slf_avalanche.study_plot.async_get_clientsession", return_value=_Session(stations)):
        assert await async_fetch_study_plot_stations(hass) == stations
    daily = [{"station_code": "WFJ2", "HS": 80}, {"HS": 1}, "broken"]
    with patch("custom_components.slf_avalanche.imis.async_get_clientsession", return_value=_Session(daily)):
        assert await async_fetch_daily_snow(hass) == {"WFJ2": {"station_code": "WFJ2", "HS": 80}}


def test_records_that_are_not_usable() -> None:
    empty = {"values": {}, "dates": {}, "fields": set(), "measure_date": None}
    assert merge_records({"error": "x"}, {"HS": "snow_height"}, timedelta(hours=2)) == empty
    # a record without a usable time still tells which fields the station measures
    merged = merge_records([{"measure_date": None, "HS": 5}, {"measure_date": "soon", "HS": 6}], {"HS": "snow_height"}, timedelta(hours=2))
    assert merged["values"] == {} and merged["fields"] == {"snow_height"}


# --------------------------------------------------------------- config flow


def test_selection_helpers(hass: HomeAssistant) -> None:
    # a code that is no longer in the list is left out
    assert [s["code"] for s in _selected_stations([{**WFJ, "distance_km": 3.0}], ["GONE", "WFJ2"])] == ["WFJ2"]
    three = [WFJ, KLO, {"code": "DAV2", "label": "Davos"}]
    assert _station_title(hass, MODE_IMIS, three) == "IMIS Weissfluhjoch, Klosters +1"
    assert _station_title(hass, MODE_STUDY_PLOT, []) == "Study plot"


async def test_unexpected_error_in_the_bulletin_form(hass: HomeAssistant, enable_custom_integrations) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "bulletin"})
    with patch(FLOW + "async_resolve_sector", side_effect=KeyError("sector_id")):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_NAME: "Tour", CONF_LATITUDE: 46.8, CONF_LONGITUDE: 9.83}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "unknown"}


async def test_options_of_the_three_kinds_of_entry(hass: HomeAssistant, enable_custom_integrations) -> None:
    bulletin = _bulletin_entry()
    bulletin.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(bulletin.entry_id)
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "no_options"

    imis = MockConfigEntry(domain=DOMAIN, title="IMIS", data={CONF_MODE: MODE_IMIS, CONF_IMIS_STATIONS: [WFJ]})
    imis.add_to_hass(hass)
    with patch(FLOW + "async_fetch_stations", side_effect=TimeoutError):
        result = await hass.config_entries.options.async_init(imis.entry_id)
    assert result["reason"] == "imis_unavailable"
    with patch(FLOW + "async_fetch_stations", side_effect=KeyError("lat")):
        result = await hass.config_entries.options.async_init(imis.entry_id)
    assert result["reason"] == "unknown"

    plots = MockConfigEntry(domain=DOMAIN, title="Plots", data={CONF_MODE: MODE_STUDY_PLOT, CONF_STUDY_PLOTS: [{"code": "5SE0", "label": "Sedrun"}]})
    plots.add_to_hass(hass)
    with patch(FLOW + "async_fetch_study_plot_stations", side_effect=TimeoutError):
        result = await hass.config_entries.options.async_init(plots.entry_id)
    assert result["reason"] == "study_plot_unavailable"


# ------------------------------------------------------- repairs, diagnostics


async def test_issue_reporter(hass: HomeAssistant) -> None:
    reporter = IssueReporter(hass, "entry1")
    reporter.failure("unreachable", {"host": "aws.slf.ch"})
    reporter.failure("unreachable", {"host": "aws.slf.ch"})
    assert _issues(hass) == set()  # one hiccup is not worth a notice
    reporter.failure("unreachable", {"host": "aws.slf.ch"})
    assert _issues(hass) == {"unreachable_entry1"}
    reporter.clear("unreachable")
    reporter.clear("unreachable")  # nothing open: nothing to do
    assert _issues(hass) == set()

    # one notice per host, however many entries cannot reach it
    other = IssueReporter(hass, "entry2", after=1)
    for _ in range(3):
        reporter.unreachable("aws.slf.ch")
    other.unreachable("aws.slf.ch")
    assert _issues(hass) == {"unreachable_aws.slf.ch"}
    reporter.reachable("aws.slf.ch")
    assert _issues(hass) == {"unreachable_aws.slf.ch"}  # entry2 still fails
    other.reachable("aws.slf.ch")
    other.reachable("aws.slf.ch")  # nothing held: nothing to do
    assert _issues(hass) == set()
    other.unreachable("aws.slf.ch")
    async_clear_entry_issues(hass, "entry2")
    assert _issues(hass) == set()

    reporter.raise_now("imis_station_unavailable", {"station": "Klosters", "code": "KLO2"}, suffix="KLO2")
    IssueReporter(hass, "entry2").raise_now("region_unknown")
    assert _issues(hass) == {"imis_station_unavailable_KLO2_entry1", "region_unknown_entry2"}
    async_clear_entry_issues(hass, "entry1")
    assert _issues(hass) == {"region_unknown_entry2"}


@dataclass
class _Sample:
    latitude: float
    note: str


def test_diagnostics_values_are_compact_and_redacted() -> None:
    assert _compact({"latitude": 46.8, "Lon": 9.8, "lat": None, "name": "x"}) == {"latitude": REDACTED, "Lon": REDACTED, "lat": None, "name": "x"}
    assert _compact(_Sample(46.8, "ok")) == {"latitude": REDACTED, "note": "ok"}
    many = _compact(list(range(MAX_ITEMS + 5)))
    assert len(many) == MAX_ITEMS + 1 and many[-1] == f"… 5 more ({MAX_ITEMS + 5} total)"
    assert _compact({str(i): i for i in range(MAX_ITEMS + 2)})["…"] == f"2 more keys ({MAX_ITEMS + 2} total)"
    assert _compact("x" * 400).endswith("…") and len(_compact("x" * 400)) == 301
    assert _compact(datetime(2026, 11, 30, 6, tzinfo=timezone.utc)) == "2026-11-30T06:00:00+00:00"
    assert _compact(timedelta(minutes=30)) == 1800
    assert _compact({1, 1}) == [1]
    assert _compact(object) == "<class 'object'>"
    deep: dict = {}
    level = deep
    for _ in range(12):
        level["next"] = {}
        level = level["next"]
    assert "…" in str(_compact(deep))


async def test_diagnostics_download(hass: HomeAssistant, enable_custom_integrations) -> None:
    entry = _bulletin_entry()
    with (
        patch(COORD + "async_resolve_sector", return_value={"sector_id": "5123", "sector_name": "Davos"}),
        patch(COORD + "async_get_bulletin", return_value={"features": [RATED]}),
    ):
        assert await _setup(hass, entry)
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["entry"]["title"] == REDACTED and result["entry"]["unique_id"] == REDACTED
    assert result["entry"]["data"] == {CONF_MODE: MODE_BULLETIN, CONF_NAME: REDACTED, CONF_LATITUDE: REDACTED, CONF_LONGITUDE: REDACTED}
    info = result["coordinators"]["bulletin"]
    assert info["last_update_success"] is True and info["last_exception"] is None
    assert info["update_interval_seconds"] == 3600
    assert info["data"]["danger_level"] == 3
    assert set(result["coordinators"]) == {"bulletin"}
    levels = [e for e in result["entities"] if e["unique_id"].endswith("_danger_level")]
    assert levels[0]["state"] == "3" and levels[0]["disabled_by"] is None
    # a disabled entity has no state
    assert next(e for e in result["entities"] if e["unique_id"].endswith("_wind_forecast"))["state"] is None

    # an entry that is not loaded: the configuration, no coordinators
    other = MockConfigEntry(domain=DOMAIN, title="IMIS", data={CONF_MODE: MODE_IMIS, CONF_IMIS_STATIONS: [WFJ]})
    other.add_to_hass(hass)
    result = await async_get_config_entry_diagnostics(hass, other)
    assert result["coordinators"] == {} and result["entry"]["unique_id"] is None


# -------------------------------------------------------------- localization


def test_texts_follow_the_language_of_home_assistant(hass: HomeAssistant) -> None:
    hass.config.language = "fr-CH"
    assert problem_type_text("wind_slab", hass) == "Neige soufflée"
    assert problem_type_text("something_new", hass) == "something_new"
    assert problem_type_text(None, hass) is None
    assert danger_level_text(None, hass) is None
    hass.config.language = "nl"  # not offered: English
    assert danger_level_text("high", hass) == "High"
    assert t("imis_device_name", hass, name="X") == "IMIS Station X"
    assert t("no_such_key", hass) == "no_such_key"
