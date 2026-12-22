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
  querySelector() { return new Element(); }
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
      return card.shadowRoot.innerHTML;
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
    const html = await update();
    assert.match(html, mark);
    assert.doesNotMatch(html, /Bulletin unavailable/);
  });
}

test('the bulletin card names the day of the expected level', async () => {
  for (const [language, day] of [['en', 'Saturday'], ['de', 'Samstag'], ['fr', 'samedi'], ['it', 'sabato']]) {
    const { defined } = load();
    const card = new defined['slf-avalanche-bulletin-card']();
    card.setConfig({});
    card.hass = { language, states: {}, callApi: () => Promise.resolve(BULLETIN) };
    await settle();
    assert.match(card.shadowRoot.innerHTML, new RegExp(`${day}:`));
    assert.doesNotMatch(card.shadowRoot.innerHTML, /Tomorrow|Morgen|Demain|Domani/);
  }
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
