"""The structured Swiss part of the bulletin: the level of the next day, the
trend, and the weather (new snow, snowfall limit, wind, temperature)."""
from __future__ import annotations

from datetime import datetime

import pytest

from custom_components.slf_avalanche import bulletin as b

# The structured part of a Swiss bulletin feature (2026-11-23, trimmed).
SWISS = {
    "properties": {
        "regions": [{"regionID": "CH-5123", "name": "Davos"}],
        "validTime": {"startTime": "2026-11-23T16:00:00Z", "endTime": "2026-11-24T16:00:00Z"},
        "dangerRatings": [{"mainValue": "considerable", "customData": {"CH": {"subdivision": "neutral"}}}],
        "avalancheProblems": [],
        "customData": {"CH": {
            "dangerRatingEvolution": [
                {"date": "2026-11-24", "dangerRating": {"mainValue": "considerable", "customData": {"CH": {"subdivision": "neutral"}}}},
                {"date": "2026-11-25", "dangerRating": {"mainValue": "considerable", "customData": {"CH": {"subdivision": "minus"}}}},
                {"date": "2026-11-23", "dangerRating": {"mainValue": "considerable", "customData": {"CH": {"subdivision": "plus"}}}},
            ],
            "weather": [
                {"period": {"start": "2026-11-23T16:00:00.000Z", "end": "2026-11-24T16:00:00.000Z"},
                 "wind": {"speedKmh": 20, "direction": "NW"},
                 "newSnow": [{"snowCm": 4, "elevationM": 1500}, {"snowCm": 6, "elevationM": 2500}],
                 "timeSeries": {
                     "temperatures": [{"valueC": -4.7, "elevationM": 2000}, {"valueC": -0.3, "elevationM": 2000}],
                     "snowfallLimit": [{"elevationM": None, "reasonForNull": "BELOW_REGION"}],
                 }},
                {"period": {"start": "2026-11-21T16:00:00.000Z", "end": "2026-11-22T16:00:00.000Z"},
                 "newSnow": [{"snowCm": 1, "elevationM": 1500}, {"snowCm": 3, "elevationM": 2500}]},
                {"period": {"start": "2026-11-22T16:00:00.000Z", "end": "2026-11-23T16:00:00.000Z"},
                 "newSnow": [{"snowCm": 12, "elevationM": 1500}, {"snowCm": 16, "elevationM": 2500}],
                 "timeSeries": {"snowfallLimit": [{"elevationM": 1070}, {"elevationM": 1430}]}},
            ],
        }},
    }
}


def test_next_day_and_trend():
    report = b.region_report(SWISS)
    assert report["danger_level_tomorrow"] == 3
    assert report["danger_level_tomorrow_detail"] == "3-"
    assert report["tomorrow_date"] == "2026-11-25"
    assert report["trend"] == "decreasing"  # 3= today, 3- tomorrow


@pytest.mark.parametrize(("tomorrow", "trend"), [
    ({"mainValue": "high"}, "increasing"),
    ({"mainValue": "considerable", "customData": {"CH": {"subdivision": "plus"}}}, "increasing"),
    ({"mainValue": "considerable", "customData": {"CH": {"subdivision": "neutral"}}}, "steady"),
    ({"mainValue": "moderate", "customData": {"CH": {"subdivision": "plus"}}}, "decreasing"),
])
def test_trend_compares_level_and_subdivision(tomorrow, trend):
    feature = {"properties": {**SWISS["properties"], "customData": {"CH": {
        "dangerRatingEvolution": [{"date": "2026-11-25", "dangerRating": tomorrow}]}}}}
    assert b.region_report(feature)["trend"] == trend


def test_no_next_day_without_evolution():
    report = b.region_report({"properties": {**SWISS["properties"], "customData": {}}})
    assert "danger_level_tomorrow" not in report
    assert "trend" not in report


def test_weather_of_the_forecast_and_the_day_before():
    report = b.region_report(SWISS)
    assert report["new_snow_forecast"] == {"cm": 6, "elevation_m": 2500, "by_elevation": {"1500": 4, "2500": 6}}
    # the period right before the forecast, not the oldest one
    assert report["new_snow_last_24h"] == {"cm": 16, "elevation_m": 2500, "by_elevation": {"1500": 12, "2500": 16}}
    assert report["wind_speed_forecast"] == 20
    assert report["wind_direction_forecast"] == "NW"
    assert report["snowfall_limit"] == {"min_m": None, "max_m": None, "below_region": True}
    assert report["temperature_max"] == -0.3
    assert report["temperature_elevation_m"] == 2000


def test_the_morning_bulletin_has_the_forecast_too():
    """It is valid from 08:00, within the period that began at 17:00 the day before."""
    props = {**SWISS["properties"], "validTime": {"startTime": "2026-11-24T07:00:00Z", "endTime": "2026-11-24T16:00:00Z"}}
    morning, evening = b.region_report({"properties": props}), b.region_report(SWISS)
    for key in ("new_snow_forecast", "new_snow_last_24h", "snowfall_limit", "wind_speed_forecast", "temperature_max"):
        assert morning[key] == evening[key]
    assert morning["new_snow_forecast"]["cm"] == 6
    # the last 24 h are a period that is over
    assert morning["new_snow_last_24h"]["cm"] == 16


HOURLY = {"temperatures": [{"timestamp": f"2026-11-24T{h:02}:00:00.000Z", "valueC": h - 10, "elevationM": 2000} for h in range(12, 17)],
          "snowfallLimit": [
              {"timestamp": "2026-11-24T12:00:00.000Z", "elevationM": 1500, "reasonForNull": None},
              {"timestamp": "2026-11-24T13:00:00.000Z", "elevationM": 1200, "reasonForNull": None},
              {"timestamp": "2026-11-24T14:00:00.000Z", "elevationM": None, "reasonForNull": "ERROR"},
              {"timestamp": "2026-11-24T15:00:00.000Z", "elevationM": None, "reasonForNull": "BELOW_REGION"},
              {"timestamp": "2026-11-24T16:00:00.000Z", "elevationM": 1100, "reasonForNull": None}]}


def with_hours() -> dict:
    """The Swiss feature with an hourly forecast."""
    weather = [{**p, "timeSeries": HOURLY} if p["period"]["start"].startswith("2026-11-23") else p
               for p in SWISS["properties"]["customData"]["CH"]["weather"]]
    custom = {"CH": {**SWISS["properties"]["customData"]["CH"], "weather": weather}}
    return {"properties": {**SWISS["properties"], "customData": custom}}


def test_hours_of_the_forecast():
    report = b.region_report(with_hours())
    assert [h["snowfall_limit_m"] for h in report["hourly"]] == [1500, 1200, None, None, 1100]
    # an hour the SLF has no value for is not one below the region
    assert [h["below_region"] for h in report["hourly"]] == [False, False, False, True, False]
    assert report["hourly"][0] == {
        "time": "2026-11-24T12:00:00+00:00", "snowfall_limit_m": 1500, "below_region": False, "temperature_c": 2}


@pytest.mark.parametrize(("now", "count"), [
    ("10:59:00", 0),   # before the first hour
    ("11:00:00", 5), ("11:59:59", 5),
    ("12:00:00", 4),   # the next hour begins on the hour
    ("15:59:59", 1),
    ("16:59:00", 1),   # the evening bulletin is not here yet
    ("17:00:00", 0),
])
def test_hours_ahead(now, count):
    report = b.region_report(with_hours())
    assert len(b.hours_ahead(report, datetime.fromisoformat(f"2026-11-24T{now}+00:00"))) == count
    assert b.hours_ahead({}, datetime.fromisoformat(f"2026-11-24T{now}+00:00")) == []


def test_periods_without_an_end_and_all_over():
    weather = [{**p, "period": {"start": p["period"]["start"]}} for p in SWISS["properties"]["customData"]["CH"]["weather"]]
    props = {**SWISS["properties"], "customData": {"CH": {"weather": weather}}}
    assert b.region_report({"properties": props})["new_snow_forecast"]["cm"] == 6
    props["validTime"] = {"startTime": "2026-11-24T16:00:00Z", "endTime": "2026-11-25T16:00:00Z"}
    late = b.region_report({"properties": props})
    assert late["new_snow_forecast"] is None
    assert late["new_snow_last_24h"]["cm"] == 6


def test_snowfall_limit_range_and_missing_weather():
    props = dict(SWISS["properties"])
    props["validTime"] = {"startTime": "2026-11-22T16:00:00Z", "endTime": "2026-11-23T16:00:00Z"}
    report = b.region_report({"properties": props})
    assert report["snowfall_limit"] == {"min_m": 1070, "max_m": 1430, "below_region": False}
    assert report["new_snow_last_24h"]["cm"] == 3
    bare = b.region_report({"properties": {**SWISS["properties"], "customData": {"CH": {"weather": []}}}})
    assert "new_snow_forecast" not in bare
