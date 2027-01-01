"""Sensors for the SLF Swiss avalanche bulletin.

Data source: WSL Institute for Snow and Avalanche Research SLF (aws.slf.ch),
licensed under CC BY 4.0 — https://www.slf.ch/en/services-and-products/slf-data-service/
Attribution is required when using/displaying this data.
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    DEGREE,
    PERCENTAGE,
    UnitOfLength,
    UnitOfPrecipitationDepth,
    UnitOfSpeed,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.typing import StateType
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from . import RuntimeData
from .bulletin import hours_ahead
from .const import CONF_NAME, DOMAIN, MAX_PROBLEM_SENSORS, VERSION
from .coordinator import ImisCoordinator, SlfAvalancheCoordinator, StudyPlotCoordinator
from .device import device_info
from .localization import danger_level_text, problem_type_text, t

# The coordinators fetch; the entities only read their data.
PARALLEL_UPDATES = 0

ATTRIBUTION = "Data: WSL Institute for Snow and Avalanche Research SLF (CC BY 4.0)"

# Sensor key -> (unit, device_class, state_class); names and icons come from the translation key
IMIS_SENSOR_TYPES: dict[str, tuple[Any, ...]] = {
    "snow_height": (UnitOfLength.CENTIMETERS, None, SensorStateClass.MEASUREMENT),
    "new_snow_1d": (UnitOfLength.CENTIMETERS, None, SensorStateClass.MEASUREMENT),
    "air_temperature": (UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE, SensorStateClass.MEASUREMENT),
    "snow_surface_temperature": (UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE, SensorStateClass.MEASUREMENT),
    "humidity": (PERCENTAGE, SensorDeviceClass.HUMIDITY, SensorStateClass.MEASUREMENT),
    "wind_speed": (UnitOfSpeed.METERS_PER_SECOND, SensorDeviceClass.WIND_SPEED, SensorStateClass.MEASUREMENT),
    "wind_gust": (UnitOfSpeed.METERS_PER_SECOND, SensorDeviceClass.WIND_SPEED, SensorStateClass.MEASUREMENT),
    "wind_direction": (DEGREE, None, SensorStateClass.MEASUREMENT),
}

# Study plots: one manual reading a day.
STUDY_PLOT_SENSOR_TYPES: dict[str, tuple[Any, ...]] = {
    "snow_height": (UnitOfLength.CENTIMETERS, None, SensorStateClass.MEASUREMENT),
    "new_snow_1d": (UnitOfLength.CENTIMETERS, None, SensorStateClass.MEASUREMENT),
    "new_snow_water_equivalent": (
        UnitOfPrecipitationDepth.MILLIMETERS,
        SensorDeviceClass.PRECIPITATION,
        SensorStateClass.MEASUREMENT,
    ),
}


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    data: RuntimeData = entry.runtime_data

    if data.bulletin is not None:
        coordinator = data.bulletin
        entities: list[SensorEntity] = [
            SlfDangerLevelSensor(hass, coordinator, entry),
            SlfRegionSensor(hass, coordinator, entry),
        ]
        for i in range(MAX_PROBLEM_SENSORS):
            entities.append(SlfProblemSensor(hass, coordinator, entry, i))
        entities.extend(SlfBulletinValueSensor(hass, coordinator, entry, d) for d in BULLETIN_VALUE_SENSORS)
        async_add_entities(entities)

    if data.imis is not None:
        _async_setup_station_sensors(
            hass, entry, data.imis, async_add_entities, ImisMeasurementSensor
        )

    if data.study_plot is not None:
        _async_setup_station_sensors(
            hass, entry, data.study_plot, async_add_entities, StudyPlotSensor
        )


@callback
def _async_setup_station_sensors(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: ImisCoordinator | StudyPlotCoordinator,
    async_add_entities: AddEntitiesCallback,
    sensor_cls: type[_StationSensor],
) -> None:
    """Create the station sensors and keep adding new ones as stations report them.

    Policy: a station gets a sensor for every field it has delivered at least
    once. Sensors already in the entity registry from an earlier run are
    created right away, so a station that is unreachable at startup shows its
    sensors as unavailable instead of not at all; fields present in the
    current data are added at setup and after every refresh, so a station
    that only answers later gets its sensors without a reload. A field the
    station stops delivering keeps its entity and reads unknown - entities
    are only removed together with their station (see
    _cleanup_stale_station_devices in __init__.py).
    """
    registered = _registered_station_sensors(hass, entry, coordinator.stations, sensor_cls)
    created: set[tuple[str, str]] = set()

    @callback
    def _add_new_sensors() -> None:
        new: list[SensorEntity] = []
        for station in coordinator.stations:
            code = station["code"]
            delivered = sensor_cls.delivered_fields(coordinator, code)
            for key in sensor_cls.SENSOR_TYPES:
                if (code, key) in created:
                    continue
                if key not in delivered and (code, key) not in registered:
                    continue
                created.add((code, key))
                new.append(sensor_cls(hass, coordinator, entry, station, key))
        if new:
            async_add_entities(new)

    _add_new_sensors()
    entry.async_on_unload(coordinator.async_add_listener(_add_new_sensors))


def _registered_station_sensors(
    hass: HomeAssistant, entry: ConfigEntry, stations: list[dict[str, Any]], sensor_cls: type[_StationSensor]
) -> set[tuple[str, str]]:
    """(station code, sensor key) of the station sensors already in the entity registry."""
    registry = er.async_get(hass)
    return {
        (station["code"], key)
        for station in stations
        for key in sensor_cls.SENSOR_TYPES
        if registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}_{sensor_cls.KIND}_{station['code']}_{key}"
        )
    }


def _slug(entry: ConfigEntry) -> str:
    name = entry.data.get(CONF_NAME) or entry.entry_id
    return slugify(name)


def _entry_suffix(entry: ConfigEntry) -> str:
    """Last four characters of the entry id, keeping suggested entity ids apart per entry."""
    return entry.entry_id[-4:].lower()


class SlfDangerLevelSensor(CoordinatorEntity[SlfAvalancheCoordinator], SensorEntity):
    """Current avalanche danger level (1-5) for the configured region."""

    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION
    _attr_translation_key = "danger_level"
    # The bulletin texts change once a day and would fill the recorder.
    _unrecorded_attributes = frozenset(
        {"core_zone", "tendency", "snowpack", "weather_review", "weather_forecast", "danger_ratings_raw"}
    )

    def __init__(
        self, hass: HomeAssistant, coordinator: SlfAvalancheCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_danger_level"
        self._attr_device_info = device_info(hass, entry)
        self.entity_id = f"sensor.slf_avalanche_danger_level_{_slug(entry)}_{_entry_suffix(entry)}"

    @property
    def native_value(self) -> StateType:
        return self.coordinator.data.get("danger_level")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self.coordinator.data
        return {
            "active": d.get("active"),
            "danger_text": danger_level_text(d.get("danger_main_value"), self.hass),
            "danger_level_detail": d.get("danger_level_detail"),
            "subdivision": d.get("subdivision"),
            "core_zone": d.get("core_zone"),
            "tendency": d.get("tendency"),
            "snowpack": d.get("snowpack"),
            "weather_review": d.get("weather_review"),
            "weather_forecast": d.get("weather_forecast"),
            "region": d.get("sector_name"),
            "valid_from": d.get("valid_from"),
            "valid_to": d.get("valid_to"),
            "next_update": d.get("next_update"),
            "publication_time": d.get("publication_time"),
            "unscheduled": d.get("unscheduled"),
            "danger_ratings_raw": d.get("danger_ratings_raw"),
        }


class SlfRegionSensor(CoordinatorEntity[SlfAvalancheCoordinator], SensorEntity):
    """Shows the SLF warning region determined for the configured coordinates."""

    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION
    _attr_translation_key = "region"

    def __init__(
        self, hass: HomeAssistant, coordinator: SlfAvalancheCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_region"
        self._attr_device_info = device_info(hass, entry)
        self.entity_id = f"sensor.slf_avalanche_region_{_slug(entry)}_{_entry_suffix(entry)}"

    @property
    def native_value(self) -> StateType:
        return self.coordinator.data.get("sector_name")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"sector_id": self.coordinator.data.get("sector_id")}


class SlfProblemSensor(CoordinatorEntity[SlfAvalancheCoordinator], SensorEntity):
    """One of up to 3 currently reported avalanche problems (empty if fewer are reported that day)."""

    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION
    _attr_translation_key = "problem"
    _unrecorded_attributes = frozenset({"core_zone", "comment"})

    def __init__(
        self, hass: HomeAssistant, coordinator: SlfAvalancheCoordinator, entry: ConfigEntry, index: int
    ) -> None:
        super().__init__(coordinator)
        self._index = index
        self._attr_translation_placeholders = {"n": str(index + 1)}
        self._attr_unique_id = f"{entry.entry_id}_problem_{index + 1}"
        self._attr_device_info = device_info(hass, entry)
        self.entity_id = (
            f"sensor.slf_avalanche_problem_{index + 1}_{_slug(entry)}_{_entry_suffix(entry)}"
        )

    def _problem(self) -> dict[str, Any] | None:
        problems = self.coordinator.data.get("avalanche_problems") or []
        if self._index < len(problems):
            result: dict[str, Any] | None = problems[self._index]
            return result
        return None

    @property
    def native_value(self) -> StateType:
        p = self._problem()
        if not p:
            return None
        return problem_type_text(p.get("problemType"), self.hass)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        p = self._problem()
        if not p:
            return {}
        elevation = p.get("elevation") or {}
        return {
            "danger_level": p.get("dangerRatingValue"),
            "elevation_from": elevation.get("lowerBound"),
            "elevation_to": elevation.get("upperBound"),
            "aspects": p.get("aspects"),
            "core_zone": p.get("core_zone"),
            "comment": p.get("comment"),
        }


def _tomorrow(hass: HomeAssistant, d: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    return d.get("danger_level_tomorrow"), {
        "danger_text": danger_level_text(d.get("danger_main_value_tomorrow"), hass),
        "danger_level_detail": d.get("danger_level_tomorrow_detail"),
        "date": d.get("tomorrow_date"),
        "region": d.get("sector_name"),
    }


def _trend(hass: HomeAssistant, d: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    trend = d.get("trend")
    return (t(f"trend_{trend}", hass) if trend else None), {
        "trend": trend,
        "today": d.get("danger_level_detail"),
        "tomorrow": d.get("danger_level_tomorrow_detail"),
        "comment": d.get("tendency"),
    }


def _snow(key: str) -> Callable[[HomeAssistant, dict[str, Any]], tuple[Any, dict[str, Any]]]:
    def value(hass: HomeAssistant, d: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
        snow = d.get(key) or {}
        return snow.get("cm"), {"elevation_m": snow.get("elevation_m"), "by_elevation": snow.get("by_elevation")}
    return value


def _snowfall_limit(hass: HomeAssistant, d: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    limit = d.get("snowfall_limit") or {}
    return limit.get("min_m"), {"max_m": limit.get("max_m"), "below_region": limit.get("below_region")}


def _wind(hass: HomeAssistant, d: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    return d.get("wind_speed_forecast"), {"direction": d.get("wind_direction_forecast")}


def _temperature(hass: HomeAssistant, d: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    return d.get("temperature_max"), {"elevation_m": d.get("temperature_elevation_m")}


def _ahead(d: dict[str, Any], key: str) -> tuple[list[dict[str, Any]], list[Any], dict[str, Any]]:
    """The hours from now on, their values, and the attributes both sensors of the running hour have."""
    hours = hours_ahead(d, dt_util.utcnow())
    return hours, [hour[key] for hour in hours if hour[key] is not None], {
        "until": hours[-1]["time"] if hours else None,
        "hourly": [{"time": hour["time"], "value": hour[key]} for hour in d.get("hourly") or []],
    }


def _snowfall_limit_now(hass: HomeAssistant, d: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    hours, limits, common = _ahead(d, "snowfall_limit_m")
    return (hours[0]["snowfall_limit_m"] if hours else None), {
        "below_region": hours[0]["below_region"] if hours else None,
        "below_region_expected": any(hour["below_region"] for hour in hours) if hours else None,
        "min_m": min(limits, default=None),
        "max_m": max(limits, default=None),
        **common,
    }


def _temperature_now(hass: HomeAssistant, d: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    hours, temperatures, common = _ahead(d, "temperature_c")
    return (hours[0]["temperature_c"] if hours else None), {
        "elevation_m": d.get("temperature_elevation_m"),
        "min": min(temperatures, default=None),
        "max": max(temperatures, default=None),
        **common,
    }


# key (also the translation key), unit, device class, value function, enabled by default
BULLETIN_VALUE_SENSORS: tuple[tuple[Any, ...], ...] = (
    ("danger_level_tomorrow", None, None, _tomorrow, True),
    ("trend", None, None, _trend, True),
    ("new_snow_forecast", UnitOfLength.CENTIMETERS, None, _snow("new_snow_forecast"), True),
    ("new_snow_last_24h", UnitOfLength.CENTIMETERS, None, _snow("new_snow_last_24h"), True),
    ("snowfall_limit", UnitOfLength.METERS, None, _snowfall_limit, True),
    ("wind_forecast", UnitOfSpeed.KILOMETERS_PER_HOUR, SensorDeviceClass.WIND_SPEED, _wind, False),
    ("temperature_forecast", UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE, _temperature, False),
    ("snowfall_limit_now", UnitOfLength.METERS, None, _snowfall_limit_now, True),
    ("temperature_now", UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE, _temperature_now, False),
)
# These change with the hour, not only with the bulletin.
HOURLY_SENSORS = frozenset({"snowfall_limit_now", "temperature_now"})


class SlfBulletinValueSensor(CoordinatorEntity[SlfAvalancheCoordinator], SensorEntity):
    """A value the bulletin gives for the region: the level of the next day,
    the trend, new snow, snowfall limit, wind and temperature. Like the other
    bulletin sensors they report nothing outside the season."""

    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION
    _unrecorded_attributes = frozenset({"comment", "by_elevation", "hourly"})

    def __init__(
        self, hass: HomeAssistant, coordinator: SlfAvalancheCoordinator, entry: ConfigEntry, description: tuple[Any, ...]
    ) -> None:
        super().__init__(coordinator)
        key, unit, device_class, value, enabled = description
        self._value = value
        self._changes_hourly = key in HOURLY_SENSORS
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = device_info(hass, entry)
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = device_class
        self._attr_entity_registry_enabled_default = enabled
        self.entity_id = f"sensor.slf_avalanche_{key}_{_slug(entry)}_{_entry_suffix(entry)}"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self._changes_hourly:
            self.async_on_remove(async_track_time_change(self.hass, self._new_hour, minute=0, second=0))

    @callback
    def _new_hour(self, now: datetime) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> StateType:
        result: StateType = self._value(self.hass, self.coordinator.data)[0]
        return result

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if not self.coordinator.data.get("active"):
            return {}
        result: dict[str, Any] = self._value(self.hass, self.coordinator.data)[1]
        return result


class _StationSensor(CoordinatorEntity[ImisCoordinator | StudyPlotCoordinator], SensorEntity):
    """One measured value of a station of the SLF measurement API."""

    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION

    # Set by the subclasses. KIND goes into unique ids and device
    # identifiers (<entry_id>_<KIND>_<code>), ENTITY_PREFIX into the
    # suggested entity id, the keys into the localized device names.
    SENSOR_TYPES: dict[str, tuple[Any, ...]]
    KIND: str
    ENTITY_PREFIX: str
    DEVICE_NAME_KEY: str
    MODEL_KEY: str

    def __init__(
        self,
        hass: HomeAssistant,
        coordinator: ImisCoordinator | StudyPlotCoordinator,
        entry: ConfigEntry,
        station: dict[str, Any],
        key: str,
    ) -> None:
        super().__init__(coordinator)
        self._station = station
        self._key = key
        code = station["code"]
        unit, device_class, state_class = self.SENSOR_TYPES[key]
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = device_class
        self._attr_state_class = state_class
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{self.KIND}_{code}_{key}"
        # The bundled card and the dashboard strategy find a station's sensors
        # by this pattern, sensor.<prefix>_<station slug>_<key>. The station
        # slug carries the entry suffix so the ids of two entries can never
        # collide. Only a suggestion: entities that already exist keep their
        # registered id.
        self.entity_id = f"sensor.{self.ENTITY_PREFIX}_{slugify(code)}_{_entry_suffix(entry)}_{key}"
        label = station.get("label") or code
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_{self.KIND}_{code}")},
            sw_version=VERSION,
            name=t(self.DEVICE_NAME_KEY, hass, name=f"{label} ({code})"),
            manufacturer=t("manufacturer", hass),
            model=t(self.MODEL_KEY, hass),
            entry_type=DeviceEntryType.SERVICE,
        )

    @classmethod
    def delivered_fields(cls, coordinator: ImisCoordinator | StudyPlotCoordinator, code: str) -> set[str]:
        """Sensor keys a station has data for."""
        station_data = (coordinator.data or {}).get(code) or {}
        return set(station_data.get("fields") or [])

    def _station_data(self) -> dict[str, Any]:
        return (self.coordinator.data or {}).get(self._station["code"]) or {}

    @property
    def available(self) -> bool:
        # A station the coordinator could not fetch is missing from its data.
        return super().available and self._station["code"] in (self.coordinator.data or {})

    @property
    def native_value(self) -> StateType:
        return (self._station_data().get("values") or {}).get(self._key)

    def _measured(self) -> str | None:
        """Timestamp of the record the shown value was taken from."""
        return (self._station_data().get("dates") or {}).get(self._key)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "station_code": self._station["code"],
            "station_name": self._station.get("label"),
            "elevation": self._station.get("elevation"),
            "distance_km": self._station.get("distance_km"),
            # Timestamp of the record the shown value was taken from; the
            # station's newest record when there is no current value.
            "measure_date": self._measured() or self._station_data().get("measure_date"),
        }


class ImisMeasurementSensor(_StationSensor):
    """One measured value of an IMIS station (official SLF measurement API)."""

    SENSOR_TYPES = IMIS_SENSOR_TYPES
    KIND = "imis"
    ENTITY_PREFIX = "slf_imis"
    DEVICE_NAME_KEY = "imis_device_name"
    MODEL_KEY = "imis_model"

    @classmethod
    def delivered_fields(cls, coordinator: ImisCoordinator | StudyPlotCoordinator, code: str) -> set[str]:
        """Sensor keys a station has data for (new snow comes with the snow depth)."""
        fields = super().delivered_fields(coordinator, code)
        station_data = (coordinator.data or {}).get(code) or {}
        if station_data.get("new_snow_1d") is not None or "snow_height" in fields:
            fields.add("new_snow_1d")
        return fields

    @property
    def native_value(self) -> StateType:
        if self._key == "new_snow_1d":
            return self._station_data().get("new_snow_1d")
        return super().native_value

    def _measured(self) -> str | None:
        if self._key == "new_snow_1d":
            return self._station_data().get("daily_measure_date")
        return super()._measured()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attrs = super().extra_state_attributes
        if self._key == "snow_height":
            attrs["daily_snow_height"] = self._station_data().get("daily_snow_height")
        return attrs


class StudyPlotSensor(_StationSensor):
    """One daily reading of a study plot (manual measuring field)."""

    SENSOR_TYPES = STUDY_PLOT_SENSOR_TYPES
    KIND = "sp"
    ENTITY_PREFIX = "slf_studyplot"
    DEVICE_NAME_KEY = "sp_device_name"
    MODEL_KEY = "sp_model"
