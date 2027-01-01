# Changelog

## 1.13.1 — 2027-01-01

- **Fixed: an expired bulletin stayed up.** When the SLF went on serving a bulletin after its validity had ended, danger level, trend and new snow of the day before were shown as current. Three hours after the end of its validity a bulletin now counts as no bulletin: the sensors report no value until the next edition is there, the map colours no region and the voice tool says so.
- Fixed: an avalanche problem without an elevation range prevented its sensor from being created.

## 1.13.0 — 2026-12-30

- **New: snowfall limit and temperature of the running hour.** The SLF gives both for every hour of its weather day, 17:00 to 17:00. Two new sensors show the value of the running hour and move on with the hour; their attributes hold the lowest and highest value of the hours still to come, and the whole day hour by hour. The temperature sensor is disabled by default.
- **New: the bulletin card draws both as a curve.** Touch it for the value of an hour. A bar at the bottom marks the hours in which the snow line is below the region; an hour the SLF has no value for stays a gap.
- **The new bulletin is there sooner.** The integration asks for it a few minutes after the time the SLF announces, instead of up to an hour later.
- **The voice assistant knows the snowfall limit** of the hours until 17:00.
- **Fixed: the bulletin card kept nothing open.** When it was drawn again, unfolded texts closed, and the dashboard could jump to its top.

## 1.12.2 — 2026-12-30

- **Fixed: the weather forecast was empty while the morning bulletin was valid**, from 08:00 to 17:00 ([#5](https://github.com/prusuino/ha_swiss_avalanche_bulletin/issues/5), found by @danistst, who also named the solution). This concerned the new snow forecast, the snowfall limit, wind and temperature. The SLF's weather days run from 17:00 to 17:00, and the integration only took one that begins with the bulletin.
- **Fixed: the new snow of the last 24 hours** was, during the same hours, that of the weather day that was still running. It is now always that of the last one that is over.

## 1.12.1 — 2026-12-27

- **Fixed: a failed look-up of the warning region wrote the coordinates of the entry into the log**, and into the message at the entry. aiohttp puts the whole address of a request into some of its messages; now only what went wrong is said. If you have posted a log of an earlier version, look for `lat=` in it.

## 1.12.0 — 2026-12-27

- **New: ask your voice assistant about the avalanche danger.** "How is the avalanche danger in Davos tomorrow?" If your assistant uses a language model with access to Assist, it can now read the bulletin of every warning region: level, avalanche problems with aspects and elevation, new snow and the level expected for the next day. Nothing to set up; it needs Home Assistant 2026.10 or newer. The names of your own places are only told where you have exposed one of their sensors.
- **Fixed: an emptied name was not replaced by the name of the region.** Home Assistant leaves an emptied field out of the answer, and the dialog put the old text back.

## 1.11.1 — 2026-12-24

- **Quality scale: Platinum.** The whole code is typed and checked by mypy in strict mode on every push (the last open rule, `strict-typing`). Nothing changes in what the integration does: entities, ids, attributes and settings are as before.

## 1.11.0 — 2026-12-22

- **Fixed: in the evening the card called the level of the day after tomorrow "Tomorrow".** It now names the weekday, and the sensor is called *Danger Level Following Day*; its entity id stays the same.
- **Fixed: the bulletin and map cards stayed on "Bulletin unavailable"** after the SLF was back. They recover on their own now.
- **Fixed: the triggers for a danger level reached or changed could fire after an outage** although the level was the same.
- While the SLF is down, open dashboards no longer send it one request after another.
- The station card shows temperature, wind and snow in the unit you chose for the sensor.

## 1.10.2 — 2026-12-15

- **README rewritten.** Short highlights at the top, the features as chapters of their own before the installation, then automations and troubleshooting. All links are full links, so they also work where the README is shown outside GitHub.
- Nothing changes in how the integration works.

## 1.10.1 — 2026-12-14

This fix was contributed by @janvt (#4) — thank you!

- **Fixed: repeated repair notices when the internet is down.** Each entry raised its own "SLF service unreachable" notice, and a longer outage added a "not reachable" notice for every IMIS station and study plot, so the number of notices grew with the number of entries and stations. Now there is one notice per SLF host (`aws.slf.ch`, `measurement-api.slf.ch`), shared by all entries, and it goes away once every entry reaches the host again. A station gets its own notice only when the service answers but that station fails, not when the service cannot be reached at all or answers with a server error.

## 1.10.0 — 2026-11-30

- **The cards update themselves.** The card file is no longer cached by the browser for 31 days: the browser now asks Home Assistant on every page load whether the file has changed and gets a short "not modified" until an update of the integration brings a new one. The `?v=…` at the end of the resource URL no longer has to be raised after an update; existing resource entries keep working as they are. Right after this update a browser can still hold the old copy for the URL it knows; one hard reload (Ctrl+F5, or "Reset frontend cache" in the Companion app) settles that for good.

## 1.9.0 — 2026-11-30

- **Quality scale: Gold.** The integration now meets the Silver and Gold rules of the Home Assistant integration quality scale (before: Bronze).
- **Changed: entity names follow the device.** Every sensor now takes its name from Home Assistant's translation files and is shown with its device in front, as Home Assistant does for all newer integrations: *Swiss Avalanche Bulletin (Davos) Danger Level* instead of *Avalanche Danger Level*, *IMIS Station Weissfluhjoch (WFJ2) Snow Depth* instead of *Snow Depth*. Entity ids, values, attributes and history stay as they are, so automations, dashboards and the bundled cards keep working; only a name you see in a list or on a tile can read differently. A name you set yourself is kept.
- **Icons and error messages from the translation files.** The sensor icons moved to `icons.json`, and the messages for a failed update (no warning region for the coordinates, the bulletin or all stations unreachable) are translated into German, English, French and Italian.
- **More tests.** The tests now cover 97 % of the code, including the repair notices, the diagnostics download and what happens when the SLF or a station does not answer; the test workflow fails below 95 %.

## 1.8.0 — 2026-11-30

The study plots were contributed by @cnb2412 (#3) — thank you!

- **New: study plots.** Besides the automatic IMIS stations, the SLF runs about 100 manual measuring fields ("Vergleichsstationen"), where an observer reads snow depth, new snow and its water equivalent every morning. Choose **Study plots** when adding the integration to pick any of them as favourites from a list sorted by distance (with the canton). Each plot becomes a device with sensors for snow depth, new snow 24 h and, where it is measured, the water equivalent of the new snow, from the official measurement API, checked every hour. A reading counts as current for 36 hours, so the morning's value stays until the next one is entered; a day without a reading reads unknown. Reconfigure and the Configure dialog change the favourites, a plot that cannot be fetched for twelve hours raises a repair notice, and diagnostics include the plots. In all four languages.
- **The station card and the dashboard show study plots.** The card, now called *SLF Station* (before: *SLF IMIS Station*; its type `custom:slf-imis-station-card` stays, so existing dashboards keep working), offers study plots in its station picker and shows snow depth, new snow and its water equivalent; the dashboard strategy adds a section per study plot entry. Raise the `?v=` of the card resource to `1.8.0` (see the README) so the browser loads the new file.
- **Station card: small amounts of new snow.** New snow below 1 cm is shown with one decimal (0.3 cm instead of 0 cm), and new snow and its water equivalent are also shown for a study plot that reports no snow depth.
- No change to the bulletin and IMIS entities: their ids, names and values stay as they were.

## 1.7.2 — 2026-11-23

- **Fixed: the triggers stayed silent after a time without a level.** Home Assistant ignores every change out of "unknown" or "unavailable", and the danger-level sensor has no value outside the season and while the SLF cannot be reached. So *Avalanche danger level reached* never fired for the first bulletin of the winter, nor for a level that rose during an outage, and *Avalanche danger level changed* missed the same. Both triggers now compare with the last level seen before the gap: the first level of the season and a rise during an outage fire, a level that only returns unchanged does not.
- Tests for the triggers and conditions with real automations (46 tests).

## 1.7.1 — 2026-11-23

- The bulletin card no longer repeats the name when a location is called like its warning region ("Zermatt · Zermatt").
- README: a screenshot of the danger map and the bulletin card, and a new one of the station cards.
- The card file changed: raise the `?v=` of the card resource to `1.7.1` (or reload the page with Ctrl+F5 / Cmd+Shift+R) if the card still shows the old state.

## 1.7.0 — 2026-11-23

Checked against the first winter bulletin of the season (23 November 2026, 149 regions).

- **Fixed: the bulletin came in German for everybody.** The SLF's texts (avalanche-problem comments) are now fetched in Home Assistant's language: German, French, Italian or English.
- **Fixed: regions without a rating showed as active.** In winter the bulletin lists the lowlands (Mittelland, Jura, southern Ticino) without a danger rating; a location there reported `active: true` with an empty level. It now reports `active: false`, like outside the season.
- **Fixed: raw HTML in the texts.** The comments carried `<br/>` tags; all bulletin texts are now plain text with line breaks.
- **New: the Swiss subdivision of the level.** The danger-level sensor has the attributes `danger_level_detail` (`3-`, `3=`, `3+`) and `subdivision` (`minus`, `neutral`, `plus`). The state stays the number 1–5.
- **New: the core zone.** `core_zone` on the danger-level sensor and on each avalanche-problem sensor holds the SLF's sentence on where the level applies, for example "Considerable (3-) on west to south-east aspects above 2200 m".
- **New: a danger map of Switzerland.** The card *SLF Avalanche Danger Map* (`custom:slf-avalanche-map-card`) colours all warning regions in the European danger scale, outlines and marks your bulletin locations and names a region you tap.
- **New: the bulletin on one card.** The card *SLF Avalanche Bulletin* (`custom:slf-avalanche-bulletin-card`) shows the level with subdivision, the core zone, tomorrow's level and the trend, every avalanche problem with an icon, an aspect rose and its elevation band, new snow and snowfall limit, and the bulletin's texts to unfold. Both cards come in the existing card file and follow the Home Assistant language; the dashboard strategy now shows the map on top and the bulletin card per location. Raise the `?v=` of the card resource to `1.7.0` after the update.
- **New: tomorrow's level and the trend.** The sensor *Avalanche danger level tomorrow* gives the level the SLF expects for the next day, the sensor *Avalanche danger trend* says whether it increases, stays or decreases (subdivision included; the attribute `trend` is the same in every language, for automations).
- **New: new snow, snowfall limit, wind and temperature.** Sensors for new snow of the last and the next 24 hours (cm, at the highest elevation the SLF gives), the snowfall limit of the next 24 hours, and — disabled by default — wind and maximum temperature. The dashboard strategy shows the level of tomorrow, the trend, new snow and the snowfall limit; raise the `?v=` of the card resource to `1.7.0` if they do not show up.
- **New: tendency, snowpack and weather.** The danger-level sensor carries the bulletin's `tendency`, `snowpack`, `weather_review` and `weather_forecast` texts for the region. Like the problem comments, these long texts are not written to the recorder.
- **Lighter on the network.** All bulletin locations share one download, and the hourly check asks the server whether the bulletin changed (ETag) before downloading it again.

## 1.6.3 — 2026-11-19

- The Home Assistant Marketplace lists the integration under *Weather & alerts → Public warnings*. The repository is marked as made for Switzerland. Nothing changes in how the integration works.

## 1.6.2 — 2026-11-10

- **New icon and logo.** The integration has a new icon and a new logo, now with a variant for the dark theme. They appear under Settings → Devices & services and in the Marketplace. The README gained a header image.

## 1.6.1 — 2026-11-09

- **Version on the service card.** The integration's version now appears on its service card under Settings → Devices & services, where the entities are listed.

## 1.6.0 — 2026-11-09

- **Quality scale Bronze.** The integration keeps its coordinators in the config entry's runtime data, the README gained removal instructions and a quality-scale section, and the manifest declares the **bronze** tier. A test suite (bulletin region lookup, worst danger rating, station distances, IMIS measurement merge, config flow for bulletin and IMIS with duplicate, unreachable service, taken station and reconfigure) runs on every push. No change to entities or configuration.

## 1.5.0 — 2026-11-08

- **New: repair notices.** A notice under **Settings → Repairs** when the SLF service has not answered for three refreshes in a row, when the SLF knows no warning region for a bulletin location (with a pointer to *Reconfigure*), and when an IMIS station could not be fetched for six hours. Each clears itself when the data is back. In all four languages.
- **New: triggers and conditions in the automation editor** (Home Assistant 2026.10 / 2026.11 or newer). Triggers: *Avalanche danger level reached* (from a minimum level, fires once when the level is reached) and *Avalanche danger level changed*; conditions: *Avalanche danger level is at least* and *Avalanche danger level is below*. They target the danger-level sensors of your bulletin locations, in all four languages; on older versions the entries are simply not offered.
- **New: a blueprint, *notify on danger level*.** One-click import from the README: picks the danger-level sensors of your locations, a minimum level and your phone, and sends region, level, the level's meaning and the bulletin's validity once when the level is reached; an action field takes your own steps with the text as `{{ message }}`.
- **New: reconfigure an entry in place.** The entry's menu under **Settings → Devices & services** now offers *Reconfigure*: a bulletin entry takes a new location or label (the warning region is resolved again), an IMIS entry another set of favourite stations. Entities keep their ids and history, the device name follows the label, and the devices of stations that are no longer selected are removed. A location another entry already uses is refused. The options dialog of a bulletin entry now points to Reconfigure instead of saying there is nothing to set.

## 1.4.1 — 2026-11-06

- **Fixed: the diagnostics download could contain private values.** The entry's unique id went out unredacted: depending on the integration it holds the coordinates of the entry or, for a VKF entry of Swiss Hail Protection, the device serial. The text of the last error could also repeat a request URL. The unique id, the entry title and the entry's name and location fields are now redacted, and only the type of the last error is reported. If you have shared a diagnostics file from the previous version, consider it exposed.

## 1.4.0 — 2026-11-06

- **New: diagnostics download.** The entry menu under **Settings → Devices & services** offers *Download diagnostics*: the entry's configuration, what was last fetched and the current state of its entities, with coordinates, credentials and other personal values redacted and long lists cut. Attach it to an issue report.

## 1.3.1 — 2026-11-05

- **Maintenance release for the Home Assistant Marketplace.** Home Assistant 2026.11 replaces HACS with the built-in Marketplace (Settings → Marketplace); the README now describes installation and updates through it. The release ships the integration as a zip asset, which the Marketplace (and HACS) download in one piece.
- **Changed: the declared minimum Home Assistant version is 2025.4** (was 2024.12). The code itself needs nothing newer than before; this aligns the floor across the author's integrations to the version they are tested against.
- Internal: `DeviceInfo` is imported from the device registry helper and config-flow results are typed as `ConfigFlowResult`, following current Home Assistant conventions. No behaviour changes.
- No functional changes. Existing entities, their ids and your configuration are unchanged.

## 1.3.0 — 2026-08-29

Follow-ups from a review of the integration. Nothing to do after
updating: existing entities keep their entity ids, devices and history.

**Fixed:**

- IMIS sensors of a station that cannot be fetched now become
  `unavailable`, as the README promised all along, instead of staying
  "available" with an unknown value while the other stations keep
  updating.
- A station that is unreachable when Home Assistant starts gets its
  sensors as soon as it answers — no reload needed. Sensors it had in an
  earlier run show up as unavailable in the meantime instead of being
  missing.
- A measured value is only reported as current if it was measured within
  the last 3 hours, judged by the record's timestamp against the clock,
  and the `measure_date` attribute now belongs to the value shown.
  Previously a value up to 24 h old could be shown with the timestamp of
  the newest record.
- An unreachable IMIS station is logged once when it fails and once when
  it is back, instead of a warning every 30 minutes.
- The setup and options dialogs tell an unexpected error apart from
  "cannot connect", and a station that is already a favourite of another
  entry is rejected instead of being added a second time.
- The dashboard strategy no longer produces an "IMIS measuring stations"
  section with nothing but its heading when every station of an entry is
  hidden, and its sections follow `max_columns` (they stayed two columns
  wide with `max_columns: 3` or more).

**Changed:**

- Suggested entity ids of newly created entities end in the last four
  characters of the config entry id, e.g.
  `sensor.slf_avalanche_danger_level_home_ab12` and
  `sensor.slf_imis_slf2_ab12_snow_height`, so two locations with the same
  label or two entries with the same station can never collide. This only
  affects entities created from now on: a suggested id applies when an
  entity is created for the first time, entities that already exist keep
  their ids. The bundled card and the strategy work with both forms.
- The stations of an IMIS entry are fetched at the same time instead of
  one after the other, so setup no longer waits for one request per
  station.
- The bulletin and station coordinators carry the entry's label in their
  log lines, so several entries can be told apart.
- SECURITY.md now says exactly what is sent where: HTTPS only, two SLF
  hosts, the configured coordinates for the warning-region lookup, and the
  station codes and current date that travel in the request URLs.
- Updated the bundled dashboard-strategy core to 1.1.1: `map: false` now
  also removes a map section inside a view, `max_columns` is honoured in
  the view-strategy flavour, and a view's header is kept when the strategy
  fills a single view.

**Upgrading:**

- The card file changed, so raise the `?v=` on the resource URL (e.g.
  `?v=1.3.0`) or do a hard reload if the old copy is still served.
- The minimum Home Assistant version stays at 2024.12.0.

## 1.2.1 — 2026-08-29

Version 1.2.0 removed the automatically created "Avalanches" dashboard
without offering anything in its place. This release adds the replacement:
a dashboard strategy.

**New:**

- A **dashboard strategy**, `custom:swiss-avalanche-bulletin`. A strategy
  is a recipe Home Assistant renders in the browser at display time: it
  stores nothing, overwrites nothing, and follows your config entries on
  every page load — a new location or station favourite appears by itself,
  a removed one disappears with no leftover card. It builds the layout the
  old dashboard had — one section per bulletin location (danger level with
  a badge, warning region) and one section per IMIS entry with a station
  card per favourite — and adds tiles for the up to three avalanche
  problems to each bulletin section. Create an
  empty dashboard and set `strategy: {type: custom:swiss-avalanche-bulletin}`
  in the raw configuration editor, or pick *Swiss Avalanche Bulletin* in
  the **+ Add dashboard** dialog; the README has the details. The strategy
  also registers as a **view strategy**, so it can fill a single view of a
  dashboard you already have, and honours `title` and `max_columns` under
  `strategy:`.
- The strategy ships inside the existing card file
  `/slf_avalanche/static/slf-imis-card.js`, so the one resource you already
  register for the card covers both — no second resource. The integration
  still only *serves* the file; adding it as a resource remains the
  one-time manual step described in the README.

**Upgrading:**

- The card file changed, and it is served with long-lived cache headers. If
  the strategy is not offered after the update, append or raise a version on
  the resource URL (e.g. `/slf_avalanche/static/slf-imis-card.js?v=1.2.1`)
  or do a hard reload (Ctrl+F5 / Cmd+Shift+R).
- No changes to sensors, devices or the setup flow. The minimum Home
  Assistant version stays at 2024.12.0.

## 1.2.0 — 2026-08-29

The integration no longer creates or deletes dashboards and Lovelace
resources. Writing into another component's storage is not something an
integration should do on its own initiative, and the previous
implementation relied on internal Home Assistant APIs that carry no
stability guarantee — a change upstream could break setup or leave a
dashboard behind that had to be repaired by hand.

**Breaking:**

- The automatically created "Avalanches" dashboard is gone. Existing
  dashboards are left untouched — this release simply stops creating,
  extending and deleting them. If you want to keep the dashboard you
  already have, do nothing; it is now yours to edit freely.
- The bundled card is no longer registered as a Lovelace resource
  automatically. Register it once under **Settings → Dashboards → ⋮ →
  Resources** with the URL `/slf_avalanche/static/slf-imis-card.js` and
  type *JavaScript module*. The README has step-by-step instructions and
  example card configurations.

**Unchanged:**

- The card itself still ships with the integration and is still served
  under `/slf_avalanche/static/`. Once registered, it works exactly as
  before, including the visual editor.
- All sensors, devices, coordinators and the IMIS station handling are
  untouched.

**Other:**

- Minimum Home Assistant version declared as 2024.12.0, matching what the
  options flow actually requires. It was previously declared as 2024.1.0,
  where the options dialog would have failed.
- Added `translations/en.json`. English users previously saw raw
  translation keys in the setup and options dialogs, because `strings.json`
  is not read at runtime for custom integrations.

## 1.1.0 — 2026-07-26

IMIS measuring stations — snow depth, temperatures and wind in Home Assistant.

- New setup choice when adding the integration: avalanche bulletin for a
  location, or favourite IMIS measuring stations (independent of each other)
- Any of the ~200 IMIS stations can be selected as favourites from a
  searchable list sorted by distance; favourites are manageable at any time
  via the integration options
- One device per station with sensors for what it actually measures: snow
  depth, new snow last 24 h, air and snow surface temperature, humidity,
  wind speed/gusts/direction — updated every 30 minutes via the official
  SLF measurement API (measurement-api.slf.ch, CC BY 4.0)
- New Lovelace card `custom:slf-imis-station-card` with visual editor,
  bundled and registered automatically
- Automatically created "Avalanches" dashboard with one section per
  bulletin location and station cards for the IMIS favourites (user edits
  are never overwritten; removed again with the last entry)

## 1.0.0 — 2026-07-16

Initial public release.

- `sensor.slf_avalanche_danger_level_<label>` — current avalanche danger level (1–5) for the configured location, resolved via the SLF's coordinate-to-warning-region API
- `sensor.slf_avalanche_region_<label>` — the resolved SLF warning region name
- `sensor.slf_avalanche_problem_1/2/3_<label>` — up to 3 currently reported avalanche problems with elevation, aspects, and full explanatory text
- Danger-level and avalanche-problem text follow the official multilingual EAWS terminology
- Multi-language support (German, English, French, Italian) for entity names, device info, and danger/problem text, based on the Home Assistant language setting
- Config flow defaults to the Home Assistant home location, with manual override; supports multiple locations via multiple config entries
- All entities carry the required CC BY 4.0 attribution for SLF data
- Data refreshed every hour; gracefully reports no value outside the winter season or when the bulletin doesn't cover the configured region
