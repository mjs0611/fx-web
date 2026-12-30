// Exercise the shipped script through a small DOM double; no browser/network required.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const source = fs.readFileSync(path.join(__dirname, '../assets/site.js'), 'utf8');

class Element {
  constructor(tag = 'div', attrs = {}) {
    this.tagName = tag;
    this.attrs = attrs;
    this.dataset = {};
    this.children = [];
    this.listeners = {};
    this.style = {};
    const classes = new Set();
    this.classList = { add: (...names) => names.forEach(name => classes.add(name)), remove: (...names) => names.forEach(name => classes.delete(name)), contains: name => classes.has(name) };
    this.animations = [];
    this.textContent = '';
    this.hidden = true;
    this.disabled = true;
    this.value = '';
  }
  set textContent(text) { this.text = text; this.children = []; }
  get textContent() {
    return this.children.length ? this.children.map(child => typeof child === 'string' ? child : child.textContent).join('') : this.text;
  }
  setAttribute(key, value) { this.attrs[key] = value; }
  getAttribute(key) { return this.attrs[key]; }
  removeAttribute(key) { delete this.attrs[key]; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  addEventListener(event, callback) { this.listeners[event] = callback; }
  fire(event) { this.listeners[event]({ target: this }); }
  closest() { return this; }
  querySelectorAll() { return []; }
  animate(frames, options) {
    const animation = { frames, options, canceled: false, cancel() { this.canceled = true; } };
    this.animations.push(animation);
    return animation;
  }
}
function mount({ numerator = '9', denominator = '1', unit = '엔', topic = '은', toward = '으로', points, animated = false, reduced = false, reveals = [], navigation, storage, deviceMemory, nodes = {}, links = [] } = {}) {
  const input = new Element('input'); input.value = '100';
  const option = new Element('option'); option.dataset = { numerator, denominator, unit, topic, toward };
  const currency = new Element('select'); currency.options = [option]; currency.selectedIndex = 0;
  const swap = new Element('button'); swap.dataset = { direction: 'to-krw' };
  const label = new Element('span');
  const output = new Element('output');
  const counter = new Element('span');
  const icon = new Element('svg');
  const result = new Element();
  const reading = new Element('p');
  const converter = new Element();
  converter.querySelector = (selector) => ({ '#amount': input, '#currency': currency, '#direction': swap, '#conversion-label': label, '[data-counter]': counter, '.swap-icon': icon, '.result': result, '#amount-reading': reading, output })[selector];
  const data = new Element('script'); data.textContent = JSON.stringify(points);
  const chart = new Element();
  const summary = new Element();
  const controls = new Element();
  const buttons = [30, 90, 365, 0].map(range => {
    const button = new Element('button'); button.dataset.range = String(range); return button;
  });
  controls.querySelectorAll = () => buttons;
  const document = {
    querySelector: selector => ({ '[data-converter]': converter, '.range-buttons': controls, '.currencies': navigation, ...nodes })[selector],
    querySelectorAll: selector => selector === '.currency-row a' ? links : reveals,
    getElementById: id => ({ 'chart-data': points ? data : null, 'trend-chart': chart, 'chart-summary': summary })[id],
    createElement: tag => new Element(tag),
    createElementNS: (_, tag) => new Element(tag),
  };
  const events = {};
  const preference = { matches: reduced, listeners: [], addEventListener: (_, listener) => preference.listeners.push(listener) };
  const environment = { document, Intl, Number, Date, Math, URL, navigator: { deviceMemory },
    addEventListener: (name, callback) => (events[name] ??= []).push(callback), matchMedia: () => preference, sessionStorage: storage };
  const observers = [];
  if (animated) {
    environment.IntersectionObserver = class {
      constructor(callback) { this.callback = callback; this.observed = new Set(); observers.push(this); }
      observe(element) { this.observed.add(element); }
      unobserve(element) { this.observed.delete(element); }
      disconnect() { this.observed.clear(); }
    };
  }
  vm.runInNewContext(source, environment);
  return { input, reading, currency, option, swap, label, output, counter, icon, result, controls, buttons, chart, summary, events, environment, observers, preference };
}
function descendants(root, tag) {
  return root.children.flatMap(child => [...(child.tagName === tag ? [child] : []), ...descendants(child, tag)]);
}

test('JPY input is actual yen, with unrounded per-yen fraction', () => {
  const page = mount({ numerator: '2701', denominator: '300' });
  assert.equal(page.output.textContent, '900.33원');
  assert.equal(page.label.textContent, '100엔은 약');
  assert.equal(page.input.disabled, false);
  assert.equal(page.currency.disabled, false);
  assert.equal(page.swap.hidden, false);
  page.input.value = '1'; page.input.fire('input');
  assert.equal(page.output.textContent, '9.00원');
  page.swap.listeners.click();
  assert.equal(page.output.textContent, '0.11엔');
  assert.equal(page.label.textContent, '1원은 약');
  assert.equal(page.swap.textContent, '엔을 원화로 바꾸기');
});
test('large KRW results show whole won; default USD 100 reads like the mockup', () => {
  const page = mount({ numerator: '132949', denominator: '100', unit: '달러', topic: '는', toward: '로' });
  assert.equal(page.output.textContent, '132,949원');
  assert.equal(page.label.textContent, '100달러는 약');
  assert.equal(page.swap.textContent, '원화를 달러로 바꾸기');
});
test('currency select switches the rate and unit', () => {
  const page = mount({ numerator: '1400', unit: '달러', topic: '는', toward: '로' });
  const gbp = { dataset: { numerator: '1800', denominator: '1', unit: '파운드', topic: '는' } };
  page.currency.options.push(gbp); page.currency.selectedIndex = 1; page.currency.fire('change');
  assert.equal(page.output.textContent, '180,000원');
  assert.equal(page.label.textContent, '100파운드는 약');
});
test('converter updates direction, accepts zero, rejects empty/negative/nonfinite/too-large amounts', () => {
  const page = mount({ numerator: '1400', unit: '달러', topic: '는', toward: '로' });
  page.input.value = '2800'; page.swap.listeners.click();
  assert.equal(page.output.textContent, '2.00달러');
  for (const bad of ['', ' ', '-1', 'Infinity', 'NaN', '1000000000001']) {
    page.input.value = bad; page.input.fire('input');
    assert.equal(page.input.attrs['aria-invalid'], 'true');
    assert.equal(page.output.textContent, '0부터 1조까지 금액을 입력해 주세요.');
  }
  page.input.value = '0'; page.input.fire('input');
  assert.equal(page.output.textContent, '0.00달러');
  assert.equal(page.input.attrs['aria-invalid'], undefined);
});
test('amount input adds commas while typing and reads the amount in Korean units under the field', () => {
  const page = mount({ numerator: '1400', unit: '달러', topic: '는', toward: '로' });
  page.input.value = '1234567'; page.input.fire('input');
  assert.equal(page.input.value, '1,234,567');
  assert.equal(page.reading.textContent, '123만 4,567달러');
  assert.equal(page.reading.hidden, false);
  assert.equal(page.input.attrs['aria-invalid'], undefined);
  page.input.value = '1,234,567.5'; page.input.fire('input');
  assert.equal(page.reading.textContent, '123만 4,567.5달러');
  page.swap.listeners.click();
  page.input.value = '3500000'; page.input.fire('input');
  assert.equal(page.input.value, '3,500,000');
  assert.equal(page.reading.textContent, '350만 원');
  assert.equal(page.output.textContent, '2,500.00달러');
  page.input.value = '1000000000000'; page.input.fire('input');
  assert.equal(page.reading.textContent, '1조 원');
  for (const bad of ['-1', '1e3', 'abc']) {
    page.input.value = bad; page.input.fire('input');
    assert.equal(page.input.value, bad, 'non-numeric text is left as typed');
    assert.equal(page.reading.hidden, true);
  }
});
test('range selection keeps only observations and never bridges weekends or holidays', () => {
  const points = [['2025-09-01', 800], ['2026-08-03', 810], ['2026-09-04', 900], ['2026-09-07', 910], ['2026-09-08', 905], ['2026-09-10', 920]];
  const page = mount({ points });
  assert.equal(page.controls.hidden, false);
  page.controls.listeners.click({ target: page.buttons[0] });
  assert.equal(descendants(page.chart, 'circle').length, 4);
  assert.equal(descendants(page.chart, 'line').length, 1);
  assert.equal(page.buttons[0].attrs['aria-pressed'], 'true');
  assert.equal(page.buttons[1].attrs['aria-pressed'], 'false');
  assert.match(page.summary.textContent, /^4개 관측/);
  page.controls.listeners.click({ target: page.buttons[1] });
  assert.equal(descendants(page.chart, 'circle').length, 5);
  page.controls.listeners.click({ target: page.buttons[2] });
  assert.equal(descendants(page.chart, 'circle').length, 5);
  page.controls.listeners.click({ target: page.buttons[3] });
  assert.equal(descendants(page.chart, 'circle').length, 6);
});
test('single or flat observations produce finite chart coordinates', () => {
  for (const points of [[['2026-09-07', 900]], [['2026-09-07', 900], ['2026-09-08', 900]]]) {
    const page = mount({ points });
    page.controls.listeners.click({ target: page.buttons[0] });
    for (const circle of descendants(page.chart, 'circle')) {
      assert.ok(Number.isFinite(Number(circle.attrs.cx)));
      assert.ok(Number.isFinite(Number(circle.attrs.cy)));
    }
  }
});

test('only changed places roll, including rapid input, precision changes and error recovery', () => {
  const page = mount({ numerator: '1400', unit: '달러', topic: '는', animated: true });
  const reels = () => page.counter.children.filter(child => child.className === 'rolling-digit')
    .map(slot => [slot.children[0].dataset.before, slot.textContent]);
  function enter(amount, expected) {
    page.input.value = amount;
    page.input.fire('input');
    assert.equal(page.output.textContent, expected);
    assert.equal(page.counter.textContent, expected);
  }
  assert.equal(page.counter.textContent, '140,000원');
  assert.equal(page.output.classList.contains('is-counted'), true);
  assert.deepEqual(reels(), []);
  enter('200', '280,000원');
  assert.deepEqual(reels(), [['1', '2'], ['4', '8']]);
  enter('300', '420,000원');
  assert.deepEqual(reels(), [['2', '4'], ['8', '2']]);
  enter('300.0', '420,000원');
  assert.deepEqual(reels(), []);
  enter('0.5', '700.00원');
  assert.deepEqual(reels(), [['0', '7'], ['', '0'], ['', '0']]);
  enter('1', '1,400원');
  assert.deepEqual(reels(), [['', '1'], ['7', '4']]);
  enter('', '0부터 1조까지 금액을 입력해 주세요.');
  assert.deepEqual(reels(), []);
  enter('0', '0.00원');
  assert.deepEqual(reels(), []);
});

test('swap rotates with direction, crosses values and replaces interrupted animations', () => {
  const page = mount({ animated: true });
  page.swap.listeners.click();
  assert.equal(page.icon.style.transform, 'rotate(180deg)');
  assert.equal(page.result.animations[0].options.duration, 260);
  assert.match(page.input.animations[0].frames[0].transform, /18px/);
  page.swap.listeners.click();
  assert.equal(page.icon.style.transform, 'rotate(360deg)');
  assert.equal(page.result.animations[0].canceled, true);
  assert.equal(page.swap.dataset.direction, 'to-krw');
});

test('reveal observes once, staggers 50ms and moves each dot from its own mean', () => {
  const rows = [new Element(), new Element()];
  const dots = rows.map(() => { const dot = new Element(); dot.dataset = { average: '42.50', today: '18.25' }; return dot; });
  rows.forEach((row, index) => { row.querySelectorAll = () => [dots[index]]; });
  const page = mount({ animated: true, reveals: rows });
  assert.ok(rows.every(row => !row.classList.contains('reveal-pending')));
  const observer = page.observers[0];
  observer.callback([{ target: rows[0], isIntersecting: false }]);
  assert.equal(observer.observed.size, 2);
  observer.callback(rows.map(target => ({ target, isIntersecting: true })));
  assert.equal(observer.observed.size, 0);
  assert.deepEqual(rows.map(row => row.style.animationDelay), ['0ms', '50ms']);
  assert.equal(dots[1].animations[0].frames[0].transform, 'translateX(42.50%)');
  assert.equal(dots[1].animations[0].frames[1].transform, 'translateX(18.25%)');
  assert.equal(dots[1].animations[0].options.duration, 420);
  rows[0].fire('animationend');
  assert.equal(rows[0].classList.contains('reveal-enter'), false);
});

test('reduced motion shows final numbers and static positions, including mid-animation changes', () => {
  const row = new Element();
  const page = mount({ animated: true, reduced: true, reveals: [row] });
  assert.equal(page.counter.textContent, page.output.textContent);
  page.input.value = '222'; page.input.fire('input');
  assert.equal(page.counter.children.length, 0);
  assert.equal(row.classList.contains('reveal-pending'), false);
  page.swap.listeners.click();
  assert.equal(page.result.animations.length, 0);
  const moving = mount({ animated: true });
  moving.input.value = '101'; moving.input.fire('input');
  moving.swap.listeners.click();
  moving.preference.matches = true;
  moving.preference.listeners.forEach(listener => listener({ matches: true }));
  assert.equal(moving.counter.textContent, moving.output.textContent);
  assert.equal(moving.result.animations[0].canceled, true);
  moving.input.value = ''; moving.input.fire('input');
  moving.preference.listeners.forEach(listener => listener({ matches: true }));
  assert.equal(moving.counter.textContent, '0부터 1조까지 금액을 입력해 주세요.');
});

test('currency indicator slides across native page links without intercepting navigation', () => {
  const navigation = new Element('nav');
  const links = ['/usd/', '/jpy/', '/eur/', '/cny/', '/gbp/'].map((href, index) => {
    const link = new Element('a', { href });
    link.getBoundingClientRect = () => ({ left: 20 + 70 * index, width: 64, bottom: 70 });
    return link;
  });
  const values = new Map([['fx-previous-currency', '/usd/']]);
  const storage = { getItem: key => values.get(key), setItem: (key, value) => values.set(key, value), removeItem: key => values.delete(key) };
  navigation.querySelectorAll = () => links;
  navigation.querySelector = () => links[3];
  navigation.getBoundingClientRect = () => ({ left: 20, bottom: 80 });
  const page = mount({ navigation, storage, deviceMemory: 3 });
  assert.equal(navigation.classList.contains('allow-glass'), false);
  const indicator = navigation.children[0];
  assert.equal(indicator.style.transform, 'translateX(210px) scaleX(64)');
  assert.equal(indicator.animations[0].frames[0].transform, 'translateX(0px) scaleX(64)');
  assert.equal(indicator.animations[0].options.duration, 300);
  let prevented = false;
  navigation.listeners.click({ target: links[4], button: 0, preventDefault: () => { prevented = true; } });
  assert.equal(prevented, false);
  assert.equal(values.get('fx-previous-currency'), '/cny/');
  assert.equal(indicator.style.transform, 'translateX(280px) scaleX(64)');
  navigation.listeners.click({ target: links[0], button: 0, metaKey: true });
  assert.equal(indicator.style.transform, 'translateX(280px) scaleX(64)');
  page.events.pageshow.forEach(listener => listener({ persisted: true }));
  assert.equal(indicator.style.transform, 'translateX(210px) scaleX(64)');
});

test('detail range points from mean toward today without moving the actual value', () => {
  for (const [today, origin] of [['18', 'right'], ['62', 'left'], ['40', 'left']]) {
    const values = {};
    const dot = new Element();
    dot.dataset = { average: '40', today };
    dot.parentElement = { style: { setProperty: (key, value) => values[key] = value } };
    mount({ nodes: { '.detail-grid .signal-position': dot } });
    assert.equal(values['--start'], Math.min(40, today) + '%');
    assert.equal(values['--distance'], Math.abs(40 - today) + '%');
    assert.equal(values['--origin'], origin);
    assert.equal(dot.animations.length, 0);
  }
});

test('only matching navigation pairs the currency and rate and clears them on return', async () => {
  const link = new Element('a');
  const rate = new Element('strong');
  link.pathname = '/jpy/';
  link.closest = () => ({ querySelector: () => rate });
  const page = mount({ links: [link] });
  let skipped = 0;
  const viewTransition = {
    ready: Promise.resolve(), updateCallbackDone: Promise.resolve(),
    finished: Promise.resolve(), skipTransition: () => skipped++,
  };
  const entry = { url: 'https://fx-preview.test/jpy/' };
  page.events.pageswap[0]({ viewTransition, activation: { entry: { url: 'https://fx-preview.test/usd/' } } });
  assert.equal(link.style.viewTransitionName, undefined);
  assert.equal(skipped, 1);
  page.events.pageswap[0]({ viewTransition, activation: { entry } });
  assert.equal(link.style.viewTransitionName, 'currency-name');
  assert.equal(rate.style.viewTransitionName, 'currency-rate');
  await viewTransition.finished;
  assert.equal(rate.style.viewTransitionName, '');
  page.environment.navigation = { activation: { from: entry } };
  page.events.pagereveal[0]({ viewTransition });
  assert.equal(link.style.viewTransitionName, 'currency-name');
  await viewTransition.finished;
  assert.equal(link.style.viewTransitionName, '');
  const title = new Element('h1');
  const detail = mount({ nodes: { '.currency-overview h1': title, '.currency-overview .rate': rate } });
  detail.environment.navigation = { activation: { from: { url: 'https://fx-preview.test/' } } };
  detail.events.pagereveal[0]({ viewTransition });
  assert.equal(title.style.viewTransitionName, 'currency-name');
  assert.equal(rate.style.viewTransitionName, 'currency-rate');
  assert.equal(skipped, 1);
});

test('aborted and skipped transitions release both names without unhandled rejections', async () => {
  const title = new Element('h1');
  const rate = new Element('p');
  const page = mount({ nodes: { '.currency-overview h1': title, '.currency-overview .rate': rate } });
  page.environment.navigation = { activation: { from: { url: 'https://fx-preview.test/' } } };
  const abort = () => Promise.reject(new Error('ViewTransition opt-in disabled'));
  for (const reduced of [false, true]) {
    page.preference.matches = reduced;
    let skipped = false;
    const viewTransition = {
      ready: abort(), updateCallbackDone: abort(), finished: abort(),
      skipTransition() { skipped = true; },
    };
    page.events.pagereveal[0]({ viewTransition });
    assert.equal(skipped, reduced);
    if (!reduced) assert.equal(rate.style.viewTransitionName, 'currency-rate');
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(title.style.viewTransitionName, '');
    assert.equal(rate.style.viewTransitionName, '');
  }
});

test('a late transition completion cannot clear a newer pair', async () => {
  const title = new Element('h1');
  const rate = new Element('p');
  const page = mount({ nodes: { '.currency-overview h1': title, '.currency-overview .rate': rate } });
  page.environment.navigation = { activation: { from: { url: 'https://fx-preview.test/' } } };
  function start() {
    let resolve;
    const finished = new Promise(done => { resolve = done; });
    const viewTransition = { ready: Promise.resolve(), updateCallbackDone: Promise.resolve(), finished };
    page.events.pagereveal[0]({ viewTransition });
    return resolve;
  }
  const first = start();
  const next = start();
  first();
  await Promise.resolve();
  assert.equal(title.style.viewTransitionName, 'currency-name');
  assert.equal(rate.style.viewTransitionName, 'currency-rate');
  next();
  await Promise.resolve();
  assert.equal(title.style.viewTransitionName, '');
  assert.equal(rate.style.viewTransitionName, '');
});

test('chart draws once on entry and again only on a new selection', () => {
  const svg = new Element('svg');
  const points = [['2025-11-10', 900], ['2025-12-31', 902]];
  const page = mount({ animated: true, points, nodes: { '.chart': svg } });
  const observer = page.observers.find(o => o.observed.has(svg));
  observer.callback([{ isIntersecting: false }]);
  assert.equal(svg.classList.contains('draw'), false);
  observer.callback([{ isIntersecting: true }]);
  assert.equal(observer.observed.size, 0);
  assert.equal(svg.classList.contains('draw'), true);
  page.controls.listeners.click({ target: page.buttons[0] });
  const drawn = page.chart.children[1];
  assert.equal(drawn.classList.contains('draw'), true);
  page.controls.listeners.click({ target: page.buttons[0] });
  assert.equal(page.chart.children[1], drawn);
  page.preference.matches = true;
  page.controls.listeners.click({ target: page.buttons[1] });
  assert.equal(page.chart.children[1].classList.contains('draw'), false);
});

test('scene rolls changed places from the previous link and speaks the final gap once', () => {
  const nav = new Element('nav');
  const previous = new Element('a', { href: '/eur/' });
  const current = new Element('a', { href: '/gbp/' });
  previous.dataset.gap = '212';
  for (const el of [nav, previous, current]) el.getBoundingClientRect = () => ({ left: 20, width: 56, bottom: 70 });
  nav.querySelectorAll = () => [previous, current];
  nav.querySelector = selector => selector.includes('[data-featured]') ? current : null;
  const gap = new Element('span');
  gap.textContent = '203';
  const page = mount({ navigation: nav, storage: { getItem: () => '/eur/', removeItem() {} }, nodes: { '.gap-number': gap } });
  const [spoken, digits] = gap.children;
  assert.equal(current.getAttribute('data-selected'), '');
  assert.equal(spoken.className, 'dx-sr');
  assert.equal(spoken.textContent, '203');
  assert.equal(digits.getAttribute('aria-hidden'), 'true');
  assert.equal(digits.textContent, '203');
  assert.equal(digits.children[0], '2');
  assert.equal(digits.children[1].children[0].dataset.before, '1');
  assert.equal(digits.children[2].children[0].dataset.before, '2');
  page.preference.matches = true;
  page.preference.listeners.forEach(listener => listener(page.preference));
  assert.equal(gap.textContent, '203');
  assert.equal(gap.children.length, 0);
  mount({ navigation: nav, reduced: true, nodes: { '.gap-number': gap } });
  assert.equal(gap.textContent, '203');
  assert.equal(gap.children.length, 0);
});
