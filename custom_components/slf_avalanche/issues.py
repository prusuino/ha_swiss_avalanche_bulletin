"""Repair issues: a notice under Settings → Repairs when something needs the
user, or when a problem has lasted long enough to be worth a word.

Two kinds are raised here. A transport failure (the service does not
answer) becomes an issue only after several refreshes in a row, since one
network hiccup is not worth a notice, and it disappears on its own with the
next successful refresh. It is one issue per host, shared by every entry
that talks to that host: when the internet connection is down, all entries
fail together, and one notice says so instead of one per entry. A configuration that no longer matches the data (a
station or region that is gone) is raised at once and stays until the entry
is reconfigured or the item is back. Issues are not persistent: a restart
clears them, and the next refresh raises them again if the problem is
still there.
"""
from __future__ import annotations

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN


# Per host: the entries whose failures currently hold its shared
# "unreachable" issue open. The issue goes once the last of them is through.
_UNREACHABLE: HassKey[dict[str, set[str]]] = HassKey(f"{DOMAIN}_unreachable")


def _unreachable_id(host: str) -> str:
    return f"unreachable_{host}"


@callback
def _release_host(hass: HomeAssistant, host: str, entry_id: str) -> None:
    """Take an entry off a host's issue; withdraw it when no entry is left."""
    holders = hass.data.get(_UNREACHABLE, {})
    entries = holders.get(host)
    if not entries or entry_id not in entries:
        return
    entries.discard(entry_id)
    if not entries:
        del holders[host]
        ir.async_delete_issue(hass, DOMAIN, _unreachable_id(host))


class IssueReporter:
    """Raises and clears the repair issues of one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str, after: int = 3) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._after = after
        self._counts: dict[str, int] = {}
        self._open: set[str] = set()

    def _issue_id(self, key: str, suffix: str | None) -> str:
        return f"{key}_{suffix}_{self._entry_id}" if suffix else f"{key}_{self._entry_id}"

    @callback
    def failure(
        self,
        key: str,
        placeholders: dict[str, str] | None = None,
        *,
        after: int | None = None,
        suffix: str | None = None,
    ) -> None:
        """Count a failure; raise the issue once it has happened `after`
        times in a row."""
        issue_id = self._issue_id(key, suffix)
        count = self._counts.get(issue_id, 0) + 1
        self._counts[issue_id] = count
        if count >= (after or self._after):
            self.raise_now(key, placeholders, suffix=suffix)

    @callback
    def raise_now(
        self, key: str, placeholders: dict[str, str] | None = None, *, suffix: str | None = None
    ) -> None:
        issue_id = self._issue_id(key, suffix)
        ir.async_create_issue(
            self._hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=key,
            translation_placeholders={k: str(v) for k, v in (placeholders or {}).items()},
        )
        self._open.add(issue_id)

    @callback
    def unreachable(self, host: str) -> None:
        """Count a refresh in which the host did not answer; after `after`
        in a row, the entry holds the host's shared issue open."""
        key = _unreachable_id(host)
        count = self._counts.get(key, 0) + 1
        self._counts[key] = count
        if count < self._after:
            return
        self._hass.data.setdefault(_UNREACHABLE, {}).setdefault(host, set()).add(self._entry_id)
        ir.async_create_issue(
            self._hass,
            DOMAIN,
            key,
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="unreachable",
            translation_placeholders={"host": host},
        )

    @callback
    def reachable(self, host: str) -> None:
        """The host answered: forget the failures and let go of its issue."""
        self._counts.pop(_unreachable_id(host), None)
        _release_host(self._hass, host, self._entry_id)

    @callback
    def clear(self, key: str, *, suffix: str | None = None) -> None:
        """Forget the failures of a key and withdraw its issue if one is open."""
        issue_id = self._issue_id(key, suffix)
        self._counts.pop(issue_id, None)
        if issue_id in self._open:
            self._open.discard(issue_id)
            ir.async_delete_issue(self._hass, DOMAIN, issue_id)


@callback
def async_clear_entry_issues(hass: HomeAssistant, entry_id: str) -> None:
    """Withdraw every issue of an entry (on unload or removal)."""
    unreachable: dict[str, set[str]] = hass.data.get(_UNREACHABLE) or {}
    for host in list(unreachable):
        _release_host(hass, host, entry_id)
    registry = ir.async_get(hass)
    for domain, issue_id in list(registry.issues):
        if domain == DOMAIN and issue_id.endswith(f"_{entry_id}"):
            ir.async_delete_issue(hass, DOMAIN, issue_id)
