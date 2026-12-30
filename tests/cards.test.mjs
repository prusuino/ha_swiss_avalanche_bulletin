/* The cards in plain Node with a small stand-in for the DOM. Run by
 * test_cards.py, or on its own: node --test tests/cards.test.mjs */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const file = new URL('../custom_components/slf_avalanche/static/slf-imis-card.js', import.meta.url);

class Element {
  constructor() { this.innerHTML = ''; this.textContent = ''; this.style = {}; this.parts = {}; }
  attachShadow() { this.shadowRoot = new Element(); return this.shadowRoot; }
  getElementById(id) { return (this.parts[id] ??= new Element()); }
  querySelector(selector) { return selector === 'ha-card' ? this.getElementById(selector) : new Element(); }
  addEventListener(name) { (this.listeners ??= []).push(name); }
  querySelectorAll() { return []; }
}

/* A fresh copy of the file, with a clock that can be moved on. */
function load() {
  const defined = {};
  const clock = { offset: 0 };
  class TestDate extends Date {
    constructor(...args) { if (args.length) super(...args); else super(Date.now() + clock.offset); }
    static now() { return Date.now() + clock.offset; }
  }
  const context = {
    HTMLElement: Element, Date: TestDate, Intl, URL, console,
    customElements: { define: (name, cls) => { defined[name] = cls; }, get: (name) => defined[name] },
    document: { createElement: () => new Element() },
    CustomEvent: class {},
  };
  context.window = context;
  vm.runInNewContext(readFileSync(file, 'utf8'), context);
  return { defined, clock };
}

const settle = () => new Promise((resolve) => { setImmediate(resolve); });

/* What a card shows: its own frame and what is in the <ha-card>. */
const html = (card) => card.shadowRoot.innerHTML + (card.shadowRoot.parts['ha-card']?.innerHTML ?? '');

const LOCATION = {
  entry_id: 'x', active: true, name: 'Tour', region: 'Davos', region_id: 'CH-5123', danger_level: 4, danger_level_detail: '4-',
  danger_text: 'High', trend: 'decreasing', danger_level_tomorrow: 2, danger_level_tomorrow_detail: '2+', tomorrow_date: '2026-11-28',
};
const SQUARE = [[[[9.8, 46.8], [9.9, 46.8], [9.9, 46.9], [9.8, 46.8]]]];
const BULLETIN = { season: true, locations: [LOCATION], regions: [{ ids: ['CH-5123'], name: 'Davos', level: 4, detail: '4-', polygons: SQUARE }] };

for (const [name, mark] of [['slf-avalanche-bulletin-card', /High/], ['slf-avalanche-map-card', /<svg class="map"/]]) {
  test(`${name}: asks rarely while the SLF is down, and shows the same bulletin again afterwards`, async () => {
    const { defined, clock } = load();
    const card = new defined[name]();
    card.setConfig({});
    let down = false;
    let calls = 0;
    const update = async () => {
      card.hass = {
        language: 'en', states: {},
        callApi: () => { calls += 1; return down ? Promise.reject(new Error('503')) : Promise.resolve(BULLETIN); },
      };
      await settle();
      return html(card);
    };
    assert.match(await update(), mark);

    down = true;
    clock.offset += 31 * 60 * 1000;
    for (let i = 0; i < 20; i += 1) assert.match(await update(), /Bulletin unavailable/);
    assert.equal(calls, 2);
    clock.offset += 5 * 60 * 1000 + 1000;
    await update();
    assert.equal(calls, 3);

    down = false;
    clock.offset += 5 * 60 * 1000 + 1000;
    const shown = await update();
    assert.match(shown, mark);
    assert.doesNotMatch(shown, /Bulletin unavailable/);
  });
}

test('the bulletin card names the day of the expected level', async () => {
  for (const [language, day] of [['en', 'Saturday'], ['de', 'Samstag'], ['fr', 'samedi'], ['it', 'sabato']]) {
    const { defined } = load();
    const card = new defined['slf-avalanche-bulletin-card']();
    card.setConfig({});
    card.hass = { language, states: {}, callApi: () => Promise.resolve(BULLETIN) };
    await settle();
    assert.match(html(card), new RegExp(`${day}:`));
    assert.doesNotMatch(html(card), /Tomorrow|Morgen|Demain|Domani/);
  }
});

test('the bulletin card draws the hours and moves on with them', async () => {
  const { defined, clock } = load();
  const now = Date.now();
  const first = Math.ceil(now / 3600000) * 3600000 - 2 * 3600000; // two hours are over
  const hourly = Array.from({ length: 24 }, (_, i) => ({
    time: new Date(first + i * 3600000).toISOString(),
    snowfall_limit_m: i === 5 || i === 6 ? null : 1000 + i * 10, below_region: i === 5, temperature_c: i / 2 - 5,
  }));
  const card = new defined['slf-avalanche-bulletin-card']();
  card.setConfig({});
  const update = async (location) => {
    card.hass = { language: 'en', states: { [`sensor.slf_avalanche_danger_level_${location.name}`]: { attributes: { danger_level_detail: 1 } } },
      callApi: () => Promise.resolve({ ...BULLETIN, locations: [location] }) };
    await settle();
    return html(card);
  };
  const loc = { ...LOCATION, hourly, temperature_elevation_m: 2000 };
  let shown = await update(loc);
  assert.match(shown, /now 1020 m/);
  assert.match(shown, /now -4\.0 °C/);
  assert.match(shown, /Temperature · 2000 m/);
  const line = /<path d="(M[^"]+)" fill="none" stroke="var\(--primary-color\)"/.exec(shown)[1];
  assert.equal(line.split('M').length - 1, 2); // hours without a value are a gap
  const frame = card.shadowRoot.innerHTML;

  clock.offset += 3600 * 1000;
  shown = await update(loc);
  assert.match(shown, /now 1030 m/);
  assert.equal(card.shadowRoot.innerHTML, frame);
  assert.equal(card.shadowRoot.listeners.length, 3); // added once

  // everything below the region, no values at all, an older integration
  const below = hourly.map((h) => ({ ...h, snowfall_limit_m: null, below_region: true }));
  assert.doesNotMatch(await update({ ...loc, name: 'B', hourly: below }), /data-kind="snow"/);
  assert.doesNotMatch(await update({ ...loc, name: 'C', hourly: undefined }), /class="hours"/);
});

function station(states) {
  const { defined } = load();
  const card = new defined['slf-imis-station-card']();
  card.setConfig({ station: 'slf2' });
  card.hass = {
    language: 'en',
    states: Object.fromEntries(Object.entries(states).map(([key, [state, unit]]) =>
      [`sensor.slf_imis_slf2_${key}`, { state, attributes: unit ? { unit_of_measurement: unit } : {} }])),
  };
  return card.shadowRoot.parts.body.innerHTML;
}

test('the station card shows m/s as km/h and every other unit as it is', () => {
  const normal = station({ snow_height: ['120', 'cm'], air_temperature: ['-10', '°C'], wind_speed: ['10', 'm/s'], wind_gust: ['20', 'm/s'], new_snow_water_equivalent: ['3.2', 'mm'] });
  assert.match(normal, /-10\.0 °C/);
  assert.match(normal, /36 km\/h \(Gusts 72\)/);
  assert.match(normal, /3\.2 mm/);

  const chosen = station({ air_temperature: ['14', '°F'], snow_surface_temperature: ['10', '°F'], wind_speed: ['36', 'km/h'], wind_gust: ['45', 'mph'], new_snow_water_equivalent: ['0.13', 'in'] });
  assert.match(chosen, /14\.0 °F/);
  assert.match(chosen, /10\.0 °F/);
  assert.doesNotMatch(chosen, /°C/);
  assert.match(chosen, /36 km\/h \(Gusts 45 mph\)/);
  assert.match(chosen, /0\.13 in/);

  assert.match(station({ air_temperature: ['1'], wind_speed: ['1'] }), /1\.0 °C.*4 km\/h/s); // no unit: the one of the station
  assert.doesNotMatch(station({ air_temperature: ['1', '<img src=x>'], wind_speed: ['1', '<b>'] }), /<img|<b>/);
});
