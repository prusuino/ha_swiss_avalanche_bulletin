"""The SLF avalanche bulletin: one shared download per language, and the
reading of one warning region out of it.

The bulletin covers all of Switzerland in one GeoJSON document. Every
bulletin entry needs the same document, so it is fetched once per language
and shared: entries that refresh at about the same time use the copy that is
already there, and a later refresh asks the server with the copy's ETag
whether anything changed (an unchanged bulletin then costs no download).
"""
from __future__ import annotations

import asyncio
import html
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from aiohttp import ClientTimeout

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import BULLETIN_URL, DANGER_LEVEL_NUMBERS, DOMAIN

# Several entries refreshing within this many seconds share one request.
SHARE_SECONDS = 300
# After a failed request the service is left alone this long: the entries and
# every open dashboard ask here, and would otherwise do so all the time.
RETRY_SECONDS = 60

# The Swiss bulletin refines the level by a subdivision of the level itself.
SUBDIVISION_SIGN = {"minus": "-", "neutral": "=", "plus": "+"}
SUBDIVISION_RANK = {"minus": -1, "neutral": 0, "plus": 1}

# How long a bulletin still counts as the current one after its validity has
# ended. The editions do not overlap: the evening bulletin (17:00) and the
# morning update (08:00) both end at 17:00, exactly when the next one is due.
# A next edition that is late is asked for every ten minutes for an hour and
# hourly after that, so a few hours bridge a delay without a gap in the
# values; beyond that the old bulletin describes a day that is over.
EXPIRED_AFTER = timedelta(hours=3)


@dataclass
class _Copy:
    """The last bulletin fetched in one language."""

    data: dict[str, Any] | None = None
    etag: str | None = None
    fetched: float = 0.0
    error: Exception | None = None  # of the last request, None if it succeeded
    failed: float = 0.0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


def _copies(hass: HomeAssistant) -> dict[str, _Copy]:
    result: dict[str, _Copy] = hass.data.setdefault(f"{DOMAIN}_bulletin", {})
    return result


async def async_get_bulletin(hass: HomeAssistant, language: str) -> dict[str, Any]:
    """The current bulletin in a language, shared between the entries.

    Raises aiohttp.ClientError, TimeoutError or ValueError when the service
    does not answer usefully; the coordinator turns that into UpdateFailed.
    """
    copy = _copies(hass).setdefault(language, _Copy())
    async with copy.lock:
        if copy.data is not None and time.monotonic() - copy.fetched < SHARE_SECONDS:
            return copy.data
        if copy.error is not None and time.monotonic() - copy.failed < RETRY_SECONDS:
            raise copy.error.with_traceback(None)
        try:
            data = await _async_download(hass, language, copy)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            copy.error, copy.failed = err, time.monotonic()
            raise
        copy.data, copy.error, copy.fetched = data, None, time.monotonic()
        return data


async def _async_download(hass: HomeAssistant, language: str, copy: _Copy) -> dict[str, Any]:
    """Ask the SLF for the bulletin; the copy is returned if it is still current."""
    headers = {"If-None-Match": copy.etag} if copy.etag and copy.data is not None else {}
    session = async_get_clientsession(hass)
    async with session.get(BULLETIN_URL.format(lang=language), headers=headers, timeout=ClientTimeout(total=25)) as resp:
        if resp.status == 304 and copy.data is not None:
            return copy.data
        resp.raise_for_status()
        data = await resp.json(content_type=None)
        # Without its list of regions it is no bulletin: every region would
        # look unrated, as in summer.
        if not isinstance(data, dict) or not isinstance(data.get("features"), list):
            raise ValueError("The answer of the SLF is not a bulletin")
        copy.etag = resp.headers.get("ETag")
        return data


def plain_text(value: str | None) -> str | None:
    """The bulletin's small HTML fragments as plain text with line breaks.

    Headings and paragraphs become lines of their own, list items get a
    bullet, entities such as &nbsp; are resolved and other tags dropped.
    """
    if not value:
        return None
    text = re.sub(r"<br\s*/?>", "\n", value, flags=re.I)
    text = re.sub(r"<li[^>]*>", "\n• ", text, flags=re.I)
    text = re.sub(r"</(h\d|p|ul|ol|li|div)>|<(h\d|p|ul|ol|div)[^>]*>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    return "\n".join(line for line in lines if line) or None


def find_feature(bulletin: dict[str, Any], region_id: str) -> dict[str, Any] | None:
    """The bulletin feature that lists a warning region."""
    for feature in bulletin.get("features") or []:
        regions = (feature.get("properties") or {}).get("regions") or []
        if any(r.get("regionID") == region_id for r in regions):
            found: dict[str, Any] = feature
            return found
    return None


def worst_danger_rating(danger_ratings: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The highest reported danger level (when split by elevation or time)."""
    best = None
    best_level = -1
    for rating in danger_ratings:
        level = DANGER_LEVEL_NUMBERS.get(rating.get("mainValue", ""), 0)
        if level > best_level:
            best_level = level
            best = rating
    return best


def _subdivision(rating: dict[str, Any] | None) -> str | None:
    return (((rating or {}).get("customData") or {}).get("CH") or {}).get("subdivision")


def _core_zone(problem: dict[str, Any]) -> str | None:
    return plain_text((((problem.get("customData") or {}).get("CH")) or {}).get("coreZoneText"))


def _comments(value: Any) -> str | None:
    """The comment text of a bulletin section (an object or a list of them)."""
    items = value if isinstance(value, list) else [value]
    texts = [plain_text((item or {}).get("comment")) for item in items if isinstance(item, dict)]
    return "\n".join(t for t in texts if t) or None


def _level_detail(rating: dict[str, Any] | None) -> tuple[int | None, str | None]:
    """The level 1-5 of a rating and its Swiss form with subdivision (3+)."""
    level = DANGER_LEVEL_NUMBERS.get((rating or {}).get("mainValue") or "")
    if level is None:
        return None, None
    return level, f"{level}{SUBDIVISION_SIGN.get(_subdivision(rating) or '', '')}"


def _rank(rating: dict[str, Any] | None) -> tuple[int, int] | None:
    level = DANGER_LEVEL_NUMBERS.get((rating or {}).get("mainValue") or "")
    if level is None:
        return None
    return level, SUBDIVISION_RANK.get(_subdivision(rating) or "", 0)


def _parse_time(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None
    except (ValueError, AttributeError):  # not a time, or not text at all
        return None


def _expired(valid_to: Any, now: datetime) -> bool:
    """Whether a bulletin's validity ended more than EXPIRED_AFTER ago.

    An end that cannot be read is not held against the bulletin.
    """
    end = _parse_time(valid_to)
    return end is not None and end.tzinfo is not None and now - end > EXPIRED_AFTER


def _next_day(props: dict[str, Any], today_rating: dict[str, Any] | None) -> dict[str, Any]:
    """The level the SLF expects for the day after the bulletin's day.

    The Swiss bulletin lists the danger level per day under
    customData.CH.dangerRatingEvolution: past days, the bulletin's own day
    (the date its validity ends) and the next one. The trend compares the
    next day with today, subdivision included (3- < 3= < 3+).
    """
    end = _parse_time((props.get("validTime") or {}).get("endTime"))
    evolution = (((props.get("customData") or {}).get("CH")) or {}).get("dangerRatingEvolution") or []
    if end is None or not evolution:
        return {}
    tomorrow = (end.date() + timedelta(days=1)).isoformat()
    rating: dict[str, Any] = next((e.get("dangerRating") or {} for e in evolution if e.get("date") == tomorrow), {})
    level, detail = _level_detail(rating)
    if level is None:
        return {}
    trend = None
    now_rank, next_rank = _rank(today_rating), _rank(rating)
    if now_rank is not None and next_rank is not None:
        trend = "increasing" if next_rank > now_rank else "decreasing" if next_rank < now_rank else "steady"
    return {
        "danger_level_tomorrow": level,
        "danger_main_value_tomorrow": rating.get("mainValue"),
        "danger_level_tomorrow_detail": detail,
        "tomorrow_date": tomorrow,
        "trend": trend,
    }


def _new_snow(period: dict[str, Any] | None) -> dict[str, Any] | None:
    """New snow of a weather period: the value at the highest elevation the
    SLF gives, and all elevations as {elevation_m: cm}."""
    values = {}
    for item in (period or {}).get("newSnow") or []:
        if item.get("elevationM") is not None and item.get("snowCm") is not None:
            values[int(item["elevationM"])] = item["snowCm"]
    if not values:
        return None
    top = max(values)
    # string keys: the mapping also goes out as JSON (attributes, card API)
    return {"cm": values[top], "elevation_m": top, "by_elevation": {str(k): v for k, v in sorted(values.items())}}


def _hourly(period: dict[str, Any]) -> list[dict[str, Any]]:
    """Snowfall limit and temperature of a weather period, hour by hour.

    `time` is the end of the hour, as the SLF gives it. An hour without a
    snowfall limit is either below the region (`below_region`) or, where the
    SLF has none (reason "ERROR"), a gap.
    """
    hours: dict[datetime, dict[str, Any]] = {}
    series = period.get("timeSeries") or {}
    for name in ("snowfallLimit", "temperatures"):
        for item in series.get(name) or []:
            when = _parse_time(item.get("timestamp"))
            if when is None:
                continue
            hour = hours.setdefault(
                when, {"time": when.isoformat(), "snowfall_limit_m": None, "below_region": False, "temperature_c": None}
            )
            if name == "temperatures":
                hour["temperature_c"] = item.get("valueC")
            else:
                hour["snowfall_limit_m"] = item.get("elevationM")
                hour["below_region"] = item.get("elevationM") is None and item.get("reasonForNull") == "BELOW_REGION"
    return [hours[when] for when in sorted(hours)]


def hours_ahead(report: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    """The running hour of the weather forecast and those after it.

    The last hour stands in for up to an hour after its end: the evening
    bulletin that follows it needs a moment to arrive.
    """
    hours: list[dict[str, Any]] = report.get("hourly") or []
    if not hours:
        return []
    times = [datetime.fromisoformat(hour["time"]) for hour in hours]
    if now < times[0] - timedelta(hours=1):
        return []
    ahead = [hour for when, hour in zip(times, hours, strict=True) if when > now]
    return ahead or (hours[-1:] if now - times[-1] < timedelta(hours=1) else [])


def _weather(props: dict[str, Any]) -> dict[str, Any]:
    """The structured weather of the region: the forecast period and the one
    before it. The SLF's periods always run from 17:00 to 17:00. The evening
    bulletin starts with one; the morning bulletin (08:00) starts within the
    one that began the evening before. So the forecast is the first period
    that ends after the bulletin's validity has started."""
    periods = (((props.get("customData") or {}).get("CH")) or {}).get("weather") or []
    timed: list[tuple[datetime, datetime, dict[str, Any]]] = []
    for period in periods:
        span = (period.get("period") or {}) if isinstance(period, dict) else {}
        begins = _parse_time(span.get("start"))
        if begins is not None:
            timed.append((begins, _parse_time(span.get("end")) or begins + timedelta(days=1), period))
    if not timed:
        return {}
    timed.sort(key=lambda item: item[0])
    start = _parse_time((props.get("validTime") or {}).get("startTime"))
    forecast_begins, forecast = next(((b, p) for b, e, p in timed if start and e > start), (None, None))
    past = [p for b, _, p in timed if forecast_begins is None or b < forecast_begins]
    review = past[-1] if past else None

    out: dict[str, Any] = {"new_snow_forecast": _new_snow(forecast), "new_snow_last_24h": _new_snow(review)}
    if forecast:
        out["hourly"] = _hourly(forecast)
        wind = forecast.get("wind") or {}
        out["wind_speed_forecast"] = wind.get("speedKmh")
        out["wind_direction_forecast"] = wind.get("direction")
        series = forecast.get("timeSeries") or {}
        limits = [x.get("elevationM") for x in series.get("snowfallLimit") or [] if x.get("elevationM") is not None]
        reasons = {x.get("reasonForNull") for x in series.get("snowfallLimit") or [] if x.get("elevationM") is None}
        out["snowfall_limit"] = {
            "min_m": min(limits) if limits else None,
            "max_m": max(limits) if limits else None,
            # BELOW_REGION: the snow line stays below the region all day
            "below_region": not limits and "BELOW_REGION" in reasons,
        }
        temps = [x for x in series.get("temperatures") or [] if x.get("valueC") is not None]
        if temps:
            out["temperature_max"] = max(x["valueC"] for x in temps)
            out["temperature_elevation_m"] = temps[0].get("elevationM")
    return out


def region_report(feature: dict[str, Any] | None, now: datetime | None = None) -> dict[str, Any]:
    """What the bulletin says about one warning region.

    `active` is true only when the region carries a danger rating: in winter
    the lowlands (Mittelland, Jura, southern Ticino) are listed without one.
    With `now` given, a bulletin whose validity ended more than
    EXPIRED_AFTER ago is no current bulletin either: the source may go on
    serving the last one, and its level is not today's.
    """
    props = (feature or {}).get("properties") or {}
    ratings = props.get("dangerRatings") or []
    if not ratings:
        return {"active": False}
    valid = props.get("validTime") or {}
    if now is not None and _expired(valid.get("endTime"), now):
        return {"active": False}

    worst = worst_danger_rating(ratings)
    main_value = (worst or {}).get("mainValue")
    level = DANGER_LEVEL_NUMBERS.get(main_value or "")
    subdivision = _subdivision(worst)
    detail = None
    if level is not None:
        detail = f"{level}{SUBDIVISION_SIGN.get(subdivision or '', '')}"

    problems = []
    for problem in props.get("avalancheProblems") or []:
        problems.append({**problem, "comment": plain_text(problem.get("comment")), "core_zone": _core_zone(problem)})

    core_zone = next((p["core_zone"] for p in problems if p["core_zone"] and p.get("dangerRatingValue") == main_value), None)
    core_zone = core_zone or next((p["core_zone"] for p in problems if p["core_zone"]), None)

    return {
        "active": True,
        "danger_level": level,
        "danger_main_value": main_value,
        "danger_level_detail": detail,
        "subdivision": subdivision,
        "core_zone": core_zone,
        "danger_ratings_raw": ratings,
        "valid_from": valid.get("startTime"),
        "valid_to": valid.get("endTime"),
        "next_update": props.get("nextUpdate"),
        "publication_time": props.get("publicationTime"),
        "unscheduled": props.get("unscheduled"),
        "avalanche_problems": problems,
        "tendency": _comments(props.get("tendency")),
        "snowpack": _comments(props.get("snowpackStructure")),
        "weather_review": _comments(props.get("weatherReview")),
        "weather_forecast": _comments(props.get("weatherForecast")),
        **_next_day(props, worst),
        **_weather(props),
    }
