"""Avalanche questions for a voice assistant that uses a language model.

Home Assistant (2026.10 and newer) asks this platform for its tools when a
conversation agent with access to Assist handles a request. The model can
then answer "how is the avalanche danger in Davos tomorrow?" for every
warning region of the SLF bulletin, not only for the places set up. The tool
only reads; the bulletin is the copy all entries share.

A place that is set up is named to the model only where a sensor of it is
exposed to the assistant.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, override

import probatio

from homeassistant.components.homeassistant import async_should_expose
from homeassistant.components.llm import LLMTools
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.llm import (
    LLM_API_ASSIST,
    LLMContext,
    Tool,
    ToolAnnotations,
    ToolInput,
    ToolResult,
)
from homeassistant.util import dt as dt_util

from . import SlfAvalancheConfigEntry
from .bulletin import async_get_bulletin, find_feature, hours_ahead, region_report
from .const import CONF_NAME, DOMAIN
from .coordinator import API_ERRORS
from .localization import danger_level_text, get_language, problem_type_text

# A name that fits more regions than this is asked back.
MAX_REGIONS = 4

PROMPT = (
    "For questions about avalanches or the danger level in the Swiss Alps use the slf_avalanche tool (bulletin of the "
    "SLF). Levels: 1 low, 2 moderate, 3 considerable, 4 high, 5 very high; a sign behind the level refines it. Tell the "
    "level with the aspects and the elevation it applies to, never call a slope safe, and refer to the full bulletin on "
    "slf.ch when someone plans a tour."
)


def _plain(text: Any) -> str:
    folded = unicodedata.normalize("NFKD", str(text or "").casefold())
    letters = "".join(char for char in folded if not unicodedata.combining(char))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", letters).split())


def _name(entry: SlfAvalancheConfigEntry) -> str:
    return entry.data.get(CONF_NAME) or entry.title


@callback
def _own(hass: HomeAssistant, assistant: str | None) -> dict[str, dict[str, Any]]:
    """The reports of the places of which the assistant may see a sensor."""
    if assistant is None:
        return {}
    registry = er.async_get(hass)
    entries: list[SlfAvalancheConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    return {
        _name(entry): entry.runtime_data.bulletin.data
        for entry in entries
        if entry.runtime_data.bulletin is not None
        and entry.runtime_data.bulletin.last_update_success
        and any(
            entity.domain == "sensor" and async_should_expose(hass, assistant, entity.entity_id)
            for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
        )
    }


def region_names(bulletin: dict[str, Any]) -> dict[str, str]:
    """Every warning region of the bulletin, {id: name}."""
    return {
        region["regionID"]: region["name"]
        for feature in bulletin.get("features") or []
        for region in (feature.get("properties") or {}).get("regions") or []
        if region.get("regionID") and region.get("name")
    }


def match_regions(names: dict[str, str], query: str) -> list[str]:
    """The ids of the regions a name means: the whole name, one of its parts
    ("Jungfrau - Schilthorn"), or its words."""
    wanted = _plain(query)
    if not wanted:
        return []
    if whole := [region for region, name in names.items() if _plain(name) == wanted]:
        return whole
    if parts := [region for region, name in names.items() if wanted in [_plain(part) for part in name.split(" - ")]]:
        return parts
    words = wanted.split()
    return [
        region
        for region, name in names.items()
        if all(any(part.startswith(word) for part in _plain(name).split()) for word in words)
    ]


def _filled(**values: Any) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value not in (None, "", [], {})}


def _problem(hass: HomeAssistant, problem: dict[str, Any]) -> dict[str, Any]:
    elevation = problem.get("elevation") or {}
    return _filled(
        problem=problem_type_text(problem.get("problemType"), hass),
        danger=danger_level_text(problem.get("dangerRatingValue"), hass),
        aspects=problem.get("aspects"),
        above_m=elevation.get("lowerBound"),
        below_m=elevation.get("upperBound"),
        core_zone=problem.get("core_zone"),
        comment=problem.get("comment"),
    )


def _report(hass: HomeAssistant, region: str, report: dict[str, Any]) -> dict[str, Any]:
    """What an answer needs of a region's report."""
    if not report.get("active"):
        return {"region": region, "note": "The bulletin gives no danger level for this region at the moment."}
    snow, past = report.get("new_snow_forecast") or {}, report.get("new_snow_last_24h") or {}
    hours = hours_ahead(report, dt_util.utcnow())
    limits = [hour["snowfall_limit_m"] for hour in hours if hour["snowfall_limit_m"] is not None]
    return _filled(
        region=region,
        danger_level=report.get("danger_level_detail"),
        danger=danger_level_text(report.get("danger_main_value"), hass),
        valid_from=report.get("valid_from"),
        valid_to=report.get("valid_to"),
        problems=[_problem(hass, problem) for problem in report.get("avalanche_problems") or []],
        next_day=_filled(
            date=report.get("tomorrow_date"),
            danger_level=report.get("danger_level_tomorrow_detail"),
            danger=danger_level_text(report.get("danger_main_value_tomorrow"), hass),
            trend=report.get("trend"),
        ),
        outlook=report.get("tendency"),
        new_snow_expected_cm=snow.get("cm"),
        new_snow_last_24h_cm=past.get("cm"),
        snowfall_limit=_filled(
            now_m=hours[0]["snowfall_limit_m"] if hours else None,
            lowest_m=min(limits, default=None),
            highest_m=max(limits, default=None),
            below_region_at_times=any(hour["below_region"] for hour in hours) or None,
            until=hours[-1]["time"] if limits else None,
        ),
    )


class AvalancheTool(Tool):
    """The avalanche danger of a warning region."""

    name = f"{DOMAIN}__get_avalanche_danger"
    title = "Get the avalanche danger"
    description = (
        "Get the avalanche danger of a region in the Swiss Alps or the Jura from the SLF bulletin: level, avalanche "
        "problems with aspects and elevation, new snow, snowfall limit, and the level expected for the next day."
    )
    annotations = ToolAnnotations(read_only=True, destructive=False, idempotent=True, open_world=True)
    integration = DOMAIN
    parameters = probatio.Schema(
        {
            probatio.Optional(
                "region",
                description=(
                    "Warning region, usually named after a resort or valley, e.g. Davos. "
                    "Leave out for the user's own places."
                ),
            ): str,
        }
    )

    @override
    async def async_call(self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext) -> ToolResult:
        """Read the bulletin."""
        query = (self.parameters(tool_input.tool_args).get("region") or "").strip()
        own = {
            name: report
            for name, report in _own(hass, llm_context.assistant).items()
            if not query or _plain(name) == _plain(query)
        }
        if own:
            return ToolResult(
                data={"regions": [{"place": name, **_report(hass, data["sector_name"], data)} for name, data in own.items()]}
            )
        if not query:
            return ToolResult(data={"error": "The user's own place is not known here. Ask for a region."}, error=True)
        try:
            bulletin = await async_get_bulletin(hass, get_language(hass))
        except API_ERRORS as err:
            raise HomeAssistantError(f"The avalanche bulletin cannot be read right now: {err}") from err
        names = region_names(bulletin)
        found = match_regions(names, query)
        if not found:
            error = f"No warning region is called {query!r}. Ask again with the region the place lies in."
            everything: list[Any] = sorted(names.values())
            return ToolResult(data={"error": error, "regions": everything}, error=True)
        if len(found) > MAX_REGIONS:
            fitting: list[Any] = sorted(names[region] for region in found)
            return ToolResult(data={"error": "Several regions fit; ask which one", "regions": fitting}, error=True)
        return ToolResult(
            data={
                "regions": [
                    _report(hass, names[region], region_report(find_feature(bulletin, region), dt_util.utcnow()))
                    for region in found
                ]
            }
        )


@callback
def async_get_tools(hass: HomeAssistant, llm_context: LLMContext, api_id: str) -> LLMTools | None:
    """The avalanche tool, for Assist."""
    if api_id != LLM_API_ASSIST or not hass.config_entries.async_loaded_entries(DOMAIN):
        return None
    prompt = PROMPT
    if own := _own(hass, llm_context.assistant):
        prompt += f" The user's own places: {'; '.join(own)}."
    return LLMTools(tools=[AvalancheTool()], prompt=prompt)
