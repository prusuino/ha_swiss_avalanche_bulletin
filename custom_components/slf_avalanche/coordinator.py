"""DataUpdateCoordinator for the SLF Swiss avalanche bulletin."""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .bulletin import async_get_bulletin, find_feature, region_report
from .const import (
    DOMAIN,
    IMIS_UPDATE_INTERVAL_MINUTES,
    SECTOR_URL,
    STUDY_PLOT_UPDATE_INTERVAL_MINUTES,
    UPDATE_INTERVAL_MINUTES,
)
from .imis import async_fetch_daily_snow, async_fetch_station_measurements
from .issues import IssueReporter
from .localization import get_language
from .study_plot import async_fetch_study_plot_measurements

_LOGGER = logging.getLogger(__name__)

# The SLF service could not be reached, did not answer in time, answered with
# an error status or with something that is not JSON. Anything else is a bug
# in this integration and is left to surface as such.
API_ERRORS = (aiohttp.ClientError, TimeoutError, ValueError)


async def async_resolve_sector(hass: HomeAssistant, lat: float, lon: float) -> dict:
    """Determine the SLF warning region (sector) for a coordinate."""
    session = async_get_clientsession(hass)
    params = {"lat": lat, "lon": lon, "date": dt_util.now().date().isoformat()}
    async with session.get(SECTOR_URL, params=params, timeout=25) as resp:
        if resp.status == 404:
            raise UpdateFailed(
                "No SLF warning region found for these coordinates",
                translation_domain=DOMAIN,
                translation_key="no_region",
            )
        resp.raise_for_status()
        data = await resp.json(content_type=None)
    return {"sector_id": data["sector_id"], "sector_name": data["sector_name"]}


class SlfAvalancheCoordinator(DataUpdateCoordinator[dict]):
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
            update_interval=timedelta(minutes=UPDATE_INTERVAL_MINUTES),
        )
        self._latitude = latitude
        self._longitude = longitude
        self._sector: dict | None = None
        self.issues = IssueReporter(hass, entry_id) if entry_id else None

    async def _async_update_data(self) -> dict:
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
                    self.issues.failure("unreachable", {"host": "aws.slf.ch"})
                raise UpdateFailed(
                    f"Could not determine the SLF warning region: {err}",
                    translation_domain=DOMAIN,
                    translation_key="region_lookup_failed",
                    translation_placeholders={"error": str(err)},
                ) from err
            if self.issues:
                self.issues.clear("region_unknown")

        try:
            bulletin = await async_get_bulletin(self.hass, get_language(self.hass))
        except API_ERRORS as err:
            if self.issues:
                self.issues.failure("unreachable", {"host": "aws.slf.ch"})
            raise UpdateFailed(
                f"SLF bulletin unreachable: {err}",
                translation_domain=DOMAIN,
                translation_key="bulletin_unreachable",
                translation_placeholders={"error": str(err)},
            ) from err
        if self.issues:
            self.issues.clear("unreachable")

        region_id = f"CH-{self._sector['sector_id']}"
        return {
            "sector_id": self._sector["sector_id"],
            "sector_name": self._sector["sector_name"],
            **region_report(find_feature(bulletin, region_id)),
        }


class _StationCoordinator(DataUpdateCoordinator[dict]):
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
        stations: list[dict],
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

    async def _async_fetch_measurements(self, code: str) -> dict:
        raise NotImplementedError

    async def _fetch_station(self, code: str) -> dict | None:
        """Measurements of one station, or None when it cannot be fetched."""
        try:
            data = await self._async_fetch_measurements(code)
        except API_ERRORS as err:
            if code in self._failed:
                _LOGGER.debug("%s %s still unreachable: %s", self._kind, code, err)
            else:
                _LOGGER.warning("%s %s unreachable: %s", self._kind, code, err)
                self._failed.add(code)
            if self.issues:
                label = next((s.get("label") for s in self.stations if s["code"] == code), None) or code
                self.issues.failure(
                    self._station_issue,
                    {"station": label, "code": code},
                    after=self._station_issue_after,
                    suffix=code,
                )
            return None
        if code in self._failed:
            self._failed.discard(code)
            _LOGGER.info("%s %s reachable again", self._kind, code)
        if self.issues:
            self.issues.clear(self._station_issue, suffix=code)
        return data

    async def _async_fetch_all(self) -> dict[str, dict]:
        """Every selected station that answered, by code."""
        # All stations at once rather than one after the other, so the first
        # refresh at entry setup does not wait for N sequential requests.
        fetched = await asyncio.gather(
            *(self._fetch_station(station["code"]) for station in self.stations)
        )
        result = {
            station["code"]: data
            for station, data in zip(self.stations, fetched)
            if data is not None
        }
        if self.stations and not result:
            if self.issues:
                self.issues.failure("unreachable", {"host": "measurement-api.slf.ch"})
            raise UpdateFailed(
                f"No {self._kind} reachable",
                translation_domain=DOMAIN,
                translation_key="no_station_reachable",
            )
        if self.issues:
            self.issues.clear("unreachable")
        return result

    async def _async_update_data(self) -> dict:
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
        self, hass: HomeAssistant, stations: list[dict], name: str, entry_id: str | None = None
    ) -> None:
        super().__init__(
            hass,
            stations,
            f"{DOMAIN}_imis {name}",
            entry_id,
            timedelta(minutes=IMIS_UPDATE_INTERVAL_MINUTES),
        )

    async def _async_fetch_measurements(self, code: str) -> dict:
        return await async_fetch_station_measurements(self.hass, code)

    async def _async_update_data(self) -> dict:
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
        self, hass: HomeAssistant, stations: list[dict], name: str, entry_id: str | None = None
    ) -> None:
        super().__init__(
            hass,
            stations,
            f"{DOMAIN}_study_plot {name}",
            entry_id,
            timedelta(minutes=STUDY_PLOT_UPDATE_INTERVAL_MINUTES),
        )

    async def _async_fetch_measurements(self, code: str) -> dict:
        return await async_fetch_study_plot_measurements(self.hass, code)
