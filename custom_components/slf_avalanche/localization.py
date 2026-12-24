"""Runtime string localization (device info, entry titles, danger/problem text).

Entity names, config flow texts, repair notices and error messages come from
Home Assistant's translation files (strings.json / translations/*.json).
Device names, the titles of new entries and the danger-level, trend and
avalanche-problem texts shown as sensor states are set by this integration's
Python code, so they are looked up here, keyed by hass.config.language, with
English as the fallback.

Danger-level and problem-type labels follow the official multilingual EAWS
(European Avalanche Warning Services) terminology used across Alpine avalanche
bulletins, matching how the SLF itself publishes its DE/FR/IT bulletins.
"""
from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

SUPPORTED_LANGUAGES = ("de", "en", "fr", "it")

STRINGS: dict[str, dict[str, str]] = {
    "device_name": {
        "de": "SLF Lawinenbulletin ({name})",
        "en": "Swiss Avalanche Bulletin ({name})",
        "fr": "Bulletin d'avalanches Suisse ({name})",
        "it": "Bollettino valanghe Svizzera ({name})",
    },
    "manufacturer": {
        "de": "WSL-Institut für Schnee- und Lawinenforschung SLF",
        "en": "WSL Institute for Snow and Avalanche Research SLF",
        "fr": "Institut pour l'étude de la neige et des avalanches SLF (WSL)",
        "it": "Istituto per lo studio della neve e delle valanghe SLF (WSL)",
    },
    "model": {
        "de": "Lawinenbulletin",
        "en": "Avalanche Bulletin",
        "fr": "Bulletin d'avalanches",
        "it": "Bollettino valanghe",
    },
    "trend_increasing": {"de": "Zunehmend", "en": "Increasing", "fr": "En hausse", "it": "In aumento"},
    "trend_steady": {"de": "Gleichbleibend", "en": "Steady", "fr": "Stable", "it": "Stabile"},
    "trend_decreasing": {"de": "Abnehmend", "en": "Decreasing", "fr": "En baisse", "it": "In diminuzione"},
    "imis_device_name": {
        "de": "IMIS-Station {name}",
        "en": "IMIS Station {name}",
        "fr": "Station IMIS {name}",
        "it": "Stazione IMIS {name}",
    },
    "imis_model": {
        "de": "IMIS-Messstation",
        "en": "IMIS Measuring Station",
        "fr": "Station de mesure IMIS",
        "it": "Stazione di misura IMIS",
    },
    "study_plot_entry_title": {
        "de": "Messfeld",
        "en": "Study plot",
        "fr": "Champ de mesure",
        "it": "Campo di misura",
    },
    "sp_device_name": {
        "de": "SLF-Messfeld {name}",
        "en": "SLF Study Plot {name}",
        "fr": "Champ de mesure SLF {name}",
        "it": "Campo di misura SLF {name}",
    },
    "sp_model": {
        "de": "Manuelles Messfeld (Vergleichsstation)",
        "en": "Manual Study Plot",
        "fr": "Champ de mesure manuel",
        "it": "Campo di misura manuale",
    },
}

# CAAML dangerRating mainValue -> localized EAWS danger-level text.
DANGER_LEVEL_TEXT: dict[str, dict[str, str]] = {
    "de": {
        "low": "Gering",
        "moderate": "Mässig",
        "considerable": "Erheblich",
        "high": "Gross",
        "very_high": "Sehr gross",
    },
    "en": {
        "low": "Low",
        "moderate": "Moderate",
        "considerable": "Considerable",
        "high": "High",
        "very_high": "Very High",
    },
    "fr": {
        "low": "Faible",
        "moderate": "Limité",
        "considerable": "Marqué",
        "high": "Fort",
        "very_high": "Très fort",
    },
    "it": {
        "low": "Debole",
        "moderate": "Moderato",
        "considerable": "Marcato",
        "high": "Forte",
        "very_high": "Molto forte",
    },
}

# CAAML avalancheProblem problemType -> localized EAWS avalanche-problem text.
PROBLEM_TYPE_TEXT: dict[str, dict[str, str]] = {
    "de": {
        "new_snow": "Neuschnee",
        "wind_slab": "Triebschnee",
        "persistent_weak_layers": "Altschnee",
        "wet_snow": "Nassschnee",
        "gliding_snow": "Gleitschnee",
        "favourable_situation": "Günstige Situation",
        "cornices": "Wechten",
        "no_distinct_problem": "Kein spezielles Problem",
    },
    "en": {
        "new_snow": "New Snow",
        "wind_slab": "Wind-Drifted Snow",
        "persistent_weak_layers": "Persistent Weak Layers",
        "wet_snow": "Wet Snow",
        "gliding_snow": "Gliding Snow",
        "favourable_situation": "Favourable Situation",
        "cornices": "Cornices",
        "no_distinct_problem": "No Distinct Avalanche Problem",
    },
    "fr": {
        "new_snow": "Neige fraîche",
        "wind_slab": "Neige soufflée",
        "persistent_weak_layers": "Couches fragiles persistantes",
        "wet_snow": "Neige mouillée",
        "gliding_snow": "Avalanches de glissement",
        "favourable_situation": "Situation favorable",
        "cornices": "Corniches",
        "no_distinct_problem": "Aucun problème d'avalanche distinct",
    },
    "it": {
        "new_snow": "Neve fresca",
        "wind_slab": "Neve ventata",
        "persistent_weak_layers": "Strati deboli persistenti",
        "wet_snow": "Neve bagnata",
        "gliding_snow": "Valanghe di slittamento",
        "favourable_situation": "Situazione favorevole",
        "cornices": "Cornici",
        "no_distinct_problem": "Nessun problema di valanghe particolare",
    },
}


def get_language(hass: HomeAssistant) -> str:
    lang = (hass.config.language or "en").lower().split("-")[0]
    return lang if lang in SUPPORTED_LANGUAGES else "en"


def t(key: str, hass: HomeAssistant, **kwargs: Any) -> str:
    """Look up a localized string by key, formatted with kwargs."""
    lang = get_language(hass)
    template = STRINGS.get(key, {}).get(lang) or STRINGS.get(key, {}).get("en") or key
    return template.format(**kwargs) if kwargs else template


def danger_level_text(main_value: str | None, hass: HomeAssistant) -> str | None:
    """Translate a raw CAAML dangerRating mainValue for display."""
    if not main_value:
        return None
    lang = get_language(hass)
    table = DANGER_LEVEL_TEXT.get(lang, DANGER_LEVEL_TEXT["en"])
    return table.get(main_value, main_value)


def problem_type_text(problem_type: str | None, hass: HomeAssistant) -> str | None:
    """Translate a raw CAAML avalancheProblem problemType for display."""
    if not problem_type:
        return None
    lang = get_language(hass)
    table = PROBLEM_TYPE_TEXT.get(lang, PROBLEM_TYPE_TEXT["en"])
    return table.get(problem_type, problem_type)
