"""The tool for a voice assistant with a language model: the danger of every
warning region, the own places only where a sensor of them is exposed, and the
errors the model gets to read. Everything goes through Home Assistant's
Assist API, where a conversation agent finds the tools."""
from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import llm
from homeassistant.setup import async_setup_component

from custom_components.slf_avalanche.const import DOMAIN
from custom_components.slf_avalanche.llm import match_regions

from .test_bulletin import RATED, UNRATED
from .test_bulletin_swiss import SWISS
from .test_sensor import _setup

TOOL = f"{DOMAIN}__get_avalanche_danger"
FETCH = "custom_components.slf_avalanche.llm.async_get_bulletin"
NAMES = {"1": "Davos", "2": "Jungfrau - Schilthorn", "3": "Nördliches Prättigau", "4": "Südliches Prättigau", "5": "St. Moritz"}


def _renamed(feature: dict, region: str, name: str) -> dict:
    return {"properties": {**feature["properties"], "regions": [{"regionID": region, "name": name}]}}


BULLETIN = {"features": [
    RATED, UNRATED, {"properties": {}},
    *(_renamed(UNRATED, f"CH-{number}", f"Tal {number}") for number in range(5)),
]}


@pytest.fixture
async def entry(hass: HomeAssistant, enable_custom_integrations):
    for component in ("homeassistant", "llm"):
        assert await async_setup_component(hass, component, {})
    return await _setup(hass, {"features": [SWISS]}, "5123")


def _expose(hass: HomeAssistant, entry, exposed: bool) -> None:
    for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        async_expose_entity(hass, "conversation", entity.entity_id, exposed)


async def _instance(hass: HomeAssistant, assistant: str | None = "conversation") -> llm.APIInstance:
    context = llm.LLMContext(platform="test", context=Context(), language="de", assistant=assistant, device_id=None)
    return await llm.async_get_api(hass, llm.LLM_API_ASSIST, context)


async def _call(hass: HomeAssistant, **args) -> llm.ToolResult:
    instance = await _instance(hass)
    chosen = next(tool for tool in instance.tools if tool.name == TOOL)
    return await chosen.async_call(hass, llm.ToolInput(TOOL, args), instance.llm_context)


def test_regions_by_name() -> None:
    assert match_regions(NAMES, "davos") == ["1"]
    assert match_regions(NAMES, "Schilthorn") == ["2"]
    assert match_regions(NAMES, "Prättigau") == ["3", "4"]
    assert match_regions(NAMES, "St Moritz") == ["5"]
    assert match_regions(NAMES, "Atlantis") == match_regions(NAMES, "?") == []


async def test_the_tool_is_offered_while_something_is_set_up(hass: HomeAssistant, entry) -> None:
    tools = [tool for tool in (await _instance(hass)).tools if tool.name.startswith(DOMAIN)]
    assert [tool.name for tool in tools] == [TOOL] and tools[0].annotations.read_only
    await hass.config_entries.async_unload(entry.entry_id)
    assert not [tool for tool in (await _instance(hass)).tools if tool.name.startswith(DOMAIN)]


async def test_the_own_place_only_where_it_is_exposed(hass: HomeAssistant, entry) -> None:
    _expose(hass, entry, False)
    prompt = (await _instance(hass)).api_prompt
    assert "slf_avalanche tool" in prompt and "own places" not in prompt
    result = await _call(hass)
    assert result.error and "Ask for a region" in result.data["error"]

    _expose(hass, entry, True)
    assert "The user's own places: Tour." in (await _instance(hass)).api_prompt
    assert "own places" not in (await _instance(hass, assistant=None)).api_prompt
    for args in ({}, {"region": "tour"}):
        [report] = (await _call(hass, **args)).data["regions"]
        assert (report["place"], report["region"], report["danger_level"], report["danger"]) == ("Tour", "Davos", "3=", "Erheblich")
        assert report["next_day"] == {"date": "2026-11-25", "danger_level": "3-", "danger": "Erheblich", "trend": "decreasing"}
        assert (report["new_snow_expected_cm"], report["new_snow_last_24h_cm"]) == (6, 16)


async def test_any_region_of_the_bulletin(hass: HomeAssistant, entry) -> None:
    with patch(FETCH, return_value=BULLETIN) as fetch:
        [report] = (await _call(hass, region="Davos")).data["regions"]
        assert fetch.call_args.args[1] == "de"
        assert report["danger_level"] == "3-" and "place" not in report
        assert [problem["core_zone"] for problem in report["problems"]][1] == 'Danger level "considerable" (3-) above 2200 m.'
        assert report["outlook"].startswith("Dry avalanches") and "next_day" not in report

        [report] = (await _call(hass, region="Basel")).data["regions"]
        assert "no danger level" in report["note"] and "danger_level" not in report

        result = await _call(hass, region="Atlantis")
        assert result.error and "Davos" in result.data["regions"]
        result = await _call(hass, region="Tal")
        assert result.error and len(result.data["regions"]) == 5
    with patch(FETCH, side_effect=TimeoutError("slow")), pytest.raises(HomeAssistantError, match="slow"):
        await _call(hass, region="Davos")
