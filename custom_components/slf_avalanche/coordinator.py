"""DataUpdateCoordinator for the SLF Swiss avalanche bulletin."""
from __future__ import annotations

import asyncio
import logging
import random
from datetime import datetime, timedelta
from typing import Any

from aiohttp import ClientTimeout

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .bulletin import async_get_bulletin, find_feature, region_report
from .const import (
    BULLETIN_HOST,
    DOMAIN,
    IMIS_UPDATE_INTERVAL_MINUTES,
    MEASUREMENT_HOST,
    SECTOR_URL,
    STUDY_PLOT_UPDATE_INTERVAL_MINUTES,
    UPDATE_INTERVAL_MINUTES,
)
from .imis import async_fetch_daily_snow, async_fetch_station_measurements
from .issues import IssueReporter
from .localization import get_language
from .study_plot import async_fetch_study_plot_measurements

_LOGGER = logging.getLogger(__name__)

REGULAR_INTERVAL = timedelta(minutes=UPDATE_INTERVAL_MINUTES)
# A bulletin says when the next one appears. It is asked for shortly after,
# spread over some minutes so that not every installation asks at once, and
# again at this interval while it is late - but not for longer than that.
NEW_BULLETIN_DELAY = (60, 300)  # seconds
LATE_INTERVAL = timedelta(minutes=10)
LATE_MAX = timedelta(hours=1)

# The SLF service could not be reached, did not answer in time, answered with
# an error status or with something that is not JSON. Anything else is a bug
# in this integration and is left to surface as such.
API_ERRORS = (aiohttp.ClientError, TimeoutError, ValueError)


def describe_error(err: BaseException) -> str:
    """What went wrong with a request, in a few words. Not str(err): aiohttp
    writes the address of the request into some of its messages, and that
    holds the coordinates of the entry, which has no business in a log."""
    if isinstance(err, aiohttp.ClientResponseError):
        return f"HTTP {err.status} {err.message or ''}".rstrip()
    if isinstance(err, TimeoutError):
        return "timeout"
    return str(err) or type(err).__name__


def _answered(err: BaseException) -> bool:
    """Whether the service answered for this station: with a client error
    status or with something that is not JSON. Not reaching it in time, and a
    server error (5xx: the service itself is down), count as no answer."""
    if isinstance(err, aiohttp.ClientResponseError):
        return err.status < 500
    return isinstance(err, ValueError)


async def async_resolve_sector(hass: HomeAssistant, lat: float, lon: float) -> dict[str, Any]:
    """Determine the SLF warning region (sector) for a coordinate."""
    session = async_get_clientsession(hass)
    params: dict[str, str | float] = {"lat": lat, "lon": lon, "date": dt_util.now().date().isoformat()}
    async with session.get(SECTOR_URL, params=params, timeout=ClientTimeout(total=25)) as resp:
        if resp.status == 404:
            raise UpdateFailed(
                "No SLF warning region found for these coordinates",
                translation_domain=DOMAIN,
                translation_key="no_region",
            )
        resp.raise_for_status()
        data = await resp.json(content_type=None)
    return {"sector_id": data["sector_id"], "sector_name": data["sector_name"]}


def next_refresh(next_update: str | None, now: datetime) -> timedelta:
    """How long to wait before asking for the bulletin again."""
    due = dt_util.parse_datetime(next_update) if next_update else None
    if due is None or due.tzinfo is None:
        return REGULAR_INTERVAL
    if due > now:
        return min(REGULAR_INTERVAL, due - now + timedelta(seconds=random.randint(*NEW_BULLETIN_DELAY)))
    return LATE_INTERVAL if now - due < LATE_MAX else REGULAR_INTERVAL


class SlfAvalancheCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Fetches the sector assignment (once) and the bulletin (hourly).

    The bulletin itself is shared between all bulletin entries and read in
    Home Assistant's language (German, French, Italian or English).
    """

    def __init__(
        self,
        hass: HomeAssistant,
        latitude: float,
        longitude: float,
        name: str,
        entry_id: str | None = None,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            # The entry label in the name tells the log lines of several
            # bulletin entries apart.
            name=f"{DOMAIN} {name}",
            update_interval=REGULAR_INTERVAL,
        )
        self._latitude = latitude
        self._longitude = longitude
        self._sector: dict[str, Any] | None = None
        self.issues = IssueReporter(hass, entry_id) if entry_id else None

    async def _async_update_data(self) -> dict[str, Any]:
        if self._sector is None:
            try:
                self._sector = await async_resolve_sector(self.hass, self._latitude, self._longitude)
            except UpdateFailed:
                # The service knows no warning region for the coordinates:
                # that does not fix itself, say so under Repairs at once.
                if self.issues:
                    self.issues.raise_now("region_unknown")
                raise
            except API_ERRORS as err:
                if self.issues:
                    self.issues.unreachable(BULLETIN_HOST)
                raise UpdateFailed(
                    f"Could not determine the SLF warning region: {describe_error(err)}",
                    translation_domain=DOMAIN,
                    translation_key="region_lookup_failed",
                    translation_placeholders={"error": describe_error(err)},
                ) from err
            if self.issues:
                self.issues.clear("region_unknown")

        try:
            bulletin = await async_get_bulletin(self.hass, get_language(self.hass))
        except API_ERRORS as err:
            if self.issues:
                self.issues.unreachable(BULLETIN_HOST)
            raise UpdateFailed(
                f"SLF bulletin unreachable: {describe_error(err)}",
                translation_domain=DOMAIN,
                translation_key="bulletin_unreachable",
                translation_placeholders={"error": describe_error(err)},
            ) from err
        if self.issues:
            self.issues.reachable(BULLETIN_HOST)

        region_id = f"CH-{self._sector['sector_id']}"
        now = dt_util.utcnow()
        report = region_report(find_feature(bulletin, region_id), now)
        self.update_interval = next_refresh(report.get("next_update"), now)
        return {
            "sector_id": self._sector["sector_id"],
            "sector_name": self._sector["sector_name"],
            **report,
        }


class _StationCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Fetches the current values of the selected stations, all at once.

    Data: dict keyed by station code with {"values", "dates", "fields",
    "measure_date"} plus what a subclass adds. A station that could not be
    fetched is absent from the dict, which is what its sensors use to report
    themselves unavailable.
    """

    # Set by the subclasses: name in log lines, repair issue raised for a
    # station that keeps failing and after how many refreshes in a row.
    _kind: str
    _station_issue: str
    _station_issue_after: int

    def __init__(
        self,
        hass: HomeAssistant,
        stations: list[dict[str, Any]],
        name: str,
        entry_id: str | None,
        update_interval: timedelta,
    ) -> None:
        super().__init__(hass, _LOGGER, name=name, update_interval=update_interval)
        self.issues = IssueReporter(hass, entry_id) if entry_id else None
        # Station metadata dicts as stored in the config entry
        # (code, label, elevation, lat, lon, type, distance_km).
        self.stations = stations
        # Stations whose last fetch failed: logged once when they fail and
        # once when they are back, not on every refresh in between.
        self._failed: set[str] = set()

    async def _async_fetch_measurements(self, code: str) -> dict[str, Any]:
        raise NotImplementedError

    async def _fetch_station(self, code: str) -> dict[str, Any] | Exception:
        """Measurements of one station, or the error when it cannot be fetched."""
        try:
            data = await self._async_fetch_measurements(code)
        except API_ERRORS as err:
            if code in self._failed:
                _LOGGER.debug("%s %s still unreachable: %s", self._kind, code, err)
            else:
                _LOGGER.warning("%s %s unreachable: %s", self._kind, code, err)
                self._failed.add(code)
            return err
        if code in self._failed:
            self._failed.discard(code)
            _LOGGER.info("%s %s reachable again", self._kind, code)
        return data

    def _station_failed(self, station: dict[str, Any]) -> None:
        if self.issues:
            code = station["code"]
            self.issues.failure(
                self._station_issue,
                {"station": station.get("label") or code, "code": code},
                after=self._station_issue_after,
                suffix=code,
            )

    async def _async_fetch_all(self) -> dict[str, dict[str, Any]]:
        """Every selected station that answered, by code."""
        # All stations at once rather than one after the other, so the first
        # refresh at entry setup does not wait for N sequential requests.
        fetched = await asyncio.gather(
            *(self._fetch_station(station["code"]) for station in self.stations)
        )
        result: dict[str, dict[str, Any]] = {}
        errors: list[tuple[dict[str, Any], Exception]] = []
        for station, data in zip(self.stations, fetched):
            if isinstance(data, Exception):
                errors.append((station, data))
            else:
                result[station["code"]] = data
                if self.issues:
                    self.issues.clear(self._station_issue, suffix=station["code"])
        # When no station answered and the service itself could not be
        # reached (no internet, SLF down), that is one problem of the host,
        # not one of every station: the shared "unreachable" issue says it,
        # and the stations' own counts stay where they were. A station that
        # fails while the service answers is a problem of that station.
        offline = not result and any(not _answered(err) for _, err in errors)
        for station, err in errors:
            if not offline or _answered(err):
                self._station_failed(station)
        if self.issues:
            if offline:
                self.issues.unreachable(MEASUREMENT_HOST)
            elif self.stations:
                self.issues.reachable(MEASUREMENT_HOST)
        if self.stations and not result:
            raise UpdateFailed(
                f"No {self._kind} reachable",
                translation_domain=DOMAIN,
                translation_key="no_station_reachable",
            )
        return result

    async def _async_update_data(self) -> dict[str, Any]:
        return await self._async_fetch_all()


class ImisCoordinator(_StationCoordinator):
    """Fetches the latest IMIS measurements for the selected stations.

    Adds "new_snow_1d", "daily_snow_height" and "daily_measure_date" from
    the daily-snow endpoint to each station's data.
    """

    _kind = "IMIS station"
    # Six hours of failures (twelve half-hourly refreshes): the station is
    # most likely out of service, say so under Repairs.
    _station_issue = "imis_station_unavailable"
    _station_issue_after = 12

    def __init__(
        self, hass: HomeAssistant, stations: list[dict[str, Any]], name: str, entry_id: str | None = None
    ) -> None:
        super().__init__(
            hass,
            stations,
            f"{DOMAIN}_imis {name}",
            entry_id,
            timedelta(minutes=IMIS_UPDATE_INTERVAL_MINUTES),
        )

    async def _async_fetch_measurements(self, code: str) -> dict[str, Any]:
        return await async_fetch_station_measurements(self.hass, code)

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            daily = await async_fetch_daily_snow(self.hass)
        except Exception as err:  # noqa: BLE001 - daily snow is an optional extra
            _LOGGER.debug("IMIS daily-snow unavailable: %s", err)
            daily = {}

        result = await self._async_fetch_all()
        for code, data in result.items():
            daily_record = daily.get(code) or {}
            data["new_snow_1d"] = daily_record.get("HN_1D")
            data["daily_snow_height"] = daily_record.get("HS")
            data["daily_measure_date"] = daily_record.get("measure_date")
        return result


class StudyPlotCoordinator(_StationCoordinator):
    """Fetches the latest readings of the selected study plots."""

    _kind = "Study plot"
    # Twelve hours of failures (twelve hourly refreshes). A day without a
    # reading is not a failure: the plot answers and its values read unknown.
    _station_issue = "study_plot_unavailable"
    _station_issue_after = 12

    def __init__(
        self, hass: HomeAssistant, stations: list[dict[str, Any]], name: str, entry_id: str | None = None
    ) -> None:
        super().__init__(
            hass,
            stations,
            f"{DOMAIN}_study_plot {name}",
            entry_id,
            timedelta(minutes=STUDY_PLOT_UPDATE_INTERVAL_MINUTES),
        )

    async def _async_fetch_measurements(self, code: str) -> dict[str, Any]:
        return await async_fetch_study_plot_measurements(self.hass, code)
