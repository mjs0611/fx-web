// Optional browser proof. Uses existing Playwright Chromium and WebKit; installs nothing.
// FX_PLAYWRIGHT_MODULE and FX_CHROMIUM_EXECUTABLE can point at local QA tools.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { chromium, webkit } = require(process.env.FX_PLAYWRIGHT_MODULE || 'playwright');

async function checkCurrencyField(page, enlarged = false) {
  const field = await page.locator('#currency').evaluate(select => {
    const style = getComputedStyle(select);
    const ctx = document.createElement('canvas').getContext('2d');
    ctx.font = style.fontSize + ' ' + style.fontFamily;
    const available = select.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    return {
      height: select.offsetHeight, amount: document.querySelector('#amount').offsetHeight,
      appearance: style.appearance, arrow: style.backgroundImage, padding: parseFloat(style.paddingRight),
      clipped: [...select.options].map(o => o.label).filter(label => ctx.measureText(label).width > available)
    };
  });
  assert.equal(field.height, field.amount);
  if (!enlarged) assert.equal(field.height, 56);
  assert.equal(field.appearance, 'none');
  assert.notEqual(field.arrow, 'none');
  assert.ok(field.padding >= 28);
  assert.deepEqual(field.clipped, []);
}

async function checkScene(page) {
  const layout = await page.evaluate(() => {
    const box = selector => document.querySelector(selector).getBoundingClientRect();
    const scene = box('.scene');
    const quote = box('.quote');
    const date = box('.quote time');
    const price = box('.quote p');
    const tabs = box('.currencies');
    const coin = box('.coin');
    const first = box('header').top;
    return {
      full: scene.left === 0 && scene.right === document.documentElement.clientWidth,
      dated: date.top >= price.bottom && date.left === price.left && date.bottom <= quote.bottom + 1,
      lamp: document.querySelector('.stamp').textContent ===
        (location.pathname === '/' ? '1년 평균보다 높아요' : '1년 평균과 비슷해요'),
      size: parseFloat(getComputedStyle(document.querySelector('.gap')).fontSize) >= 56,
      height: tabs.bottom - first >= innerHeight * .5 && (innerWidth > 430 || tabs.bottom - first <= innerHeight * .8),
      next: innerWidth > 430 || box('#converter-title').bottom <= innerHeight,
      separate: quote.right <= coin.left + 1 && (innerWidth < 768 || box('.verdict').right <= coin.left + 1),
      tabs: document.querySelectorAll('.currencies a').length === 5 && tabs.top >= scene.bottom - 1,
      overflow: document.documentElement.scrollWidth <= innerWidth
    };
  });
  assert.deepEqual(Object.entries(layout).filter(([, good]) => !good), [], JSON.stringify(page.viewportSize()));
}

async function checkRoundPoints(page, width) {
  const round = await page.locator('.chart .observations circle').evaluateAll(points =>
    points.length > 1 && points.every(point => {
      const box = point.getBoundingClientRect();
      return box.width > 0 && Math.abs(box.width - box.height) < 0.1;
    }));
  assert.ok(round, `distorted chart points at ${width}px`);
}

(async () => {
  const root = path.resolve(__dirname, '..');
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), 'fx-motion-browser-'));
  let browser;
  try {
    // Synthetic observations are confined to the temporary browser preview.
    const build = spawnSync('python3', ['-c', `
from datetime import date, timedelta
from pathlib import Path
import sys
import fx
data = fx.empty_history()
for i in range(365):
    day = date(2025, 1, 1) + timedelta(days=i)
    if day.weekday() < 5:
        data['rates'][day.isoformat()] = {'KRW': str(1450 + i % 100), 'USD': '1.1', 'JPY': '160', 'CNY': '8', 'GBP': '.85'}
# Keep the home gap visible without moving JPY outside the 2% band.
data['rates'][max(data['rates'])]['USD'] = '1.04'
fx.build(data, Path(sys.argv[1]))
fx.build(fx.empty_history(), Path(sys.argv[1]) / 'empty-preview')
data['rates'][max(data['rates'])]['KRW'] = '1000000000000'
(Path(sys.argv[1]) / 'wide.html').write_text(fx.shell('환율', '', fx.home(data)))
`, temporary], { cwd: root, encoding: 'utf8' });
    assert.equal(build.status, 0, build.stderr);
    const origin = 'http://fx-preview.test';
    async function serve(route) {
      const url = new URL(route.request().url());
      if (url.origin !== origin) return route.abort();
      const pathname = decodeURIComponent(url.pathname);
      let file = path.resolve(temporary, '.' + pathname);
      if (file !== temporary && !file.startsWith(temporary + path.sep)) return route.fulfill({ status: 403, body: '' });
      if (fs.existsSync(file) && fs.statSync(file).isDirectory()) file = path.join(file, 'index.html');
      if (!fs.existsSync(file)) return route.fulfill({ status: 404, body: '' });
      const contentType = ({ '.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml' })[path.extname(file)] || 'application/octet-stream';
      return route.fulfill({ contentType, body: fs.readFileSync(file) });
    }
    browser = await chromium.launch({ headless: true, ...(process.env.FX_CHROMIUM_EXECUTABLE ? { executablePath: process.env.FX_CHROMIUM_EXECUTABLE } : {}) });
    for (const width of [320, 360, 390, 430, 768, 1280, 1440]) {
      const context = await browser.newContext({ viewport: { width, height: 1000 }, hasTouch: width === 390 });
      await context.route('**/*', serve);
      await context.addInitScript(memory => {
        Object.defineProperty(navigator, 'deviceMemory', { value: memory });
      }, width === 320 ? 3 : 8);
      const page = await context.newPage();
      const errors = [];
      page.on('pageerror', error => {
        // Chrome reports this internal rejection on consecutive Playwright gotos even without site transition handlers.
        if (error.message === 'Transition was aborted because of invalid state. ViewTransition opt-in disabled') return;
        errors.push(error.message);
      });
      async function layout() {
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, `overflow at ${width}px`);
        assert.deepEqual(await page.locator('.verdict, .gap, .gap-number, .quote, .stamp').evaluateAll(elements =>
          elements.filter(el => el.scrollWidth > el.clientWidth + 1).map(el => el.className)), [], `scene clipping at ${width}px`);
        assert.equal(await page.locator('.signal').evaluateAll(signals => signals.every(signal => {
          const range = signal.querySelector('.signal-range').getBoundingClientRect();
          const text = signal.querySelector('.signal-text').getBoundingClientRect();
          return (range.right <= text.left || range.bottom <= text.top || text.bottom <= range.top)
            && text.right <= signal.getBoundingClientRect().right + 1;
        })), true, `range/text overlap at ${width}px`);
      }
      await page.goto(origin);
      await checkCurrencyField(page);
      if (width === 390) {
        await page.locator('#amount').press('Tab');
        const currency = page.locator('#currency:focus-visible');
        assert.ok(await currency.evaluate(el => parseFloat(getComputedStyle(el).outlineWidth) > 0));
        await page.emulateMedia({ forcedColors: 'active' });
        assert.equal(await currency.evaluate(el => {
          const style = getComputedStyle(el);
          return style.appearance === 'auto' && style.backgroundImage === 'none' &&
            el.offsetHeight >= 56 && parseFloat(style.outlineWidth) > 0;
        }), true);
        await page.emulateMedia({ forcedColors: 'none' });
      }
      assert.equal(await page.locator('.scene').evaluate(scene => {
        const box = scene.getBoundingClientRect();
        const flow = getComputedStyle(scene, '::before');
        return box.left === 0 && box.right === document.documentElement.clientWidth &&
          getComputedStyle(scene.querySelector('.coin')).animationName === 'flip-coin' &&
          flow.animationName === 'drift' && parseFloat(flow.animationDuration) <= 5 && flow.animationIterationCount === '1';
      }), true);
      assert.equal(await page.locator('.currencies').evaluate(nav => {
        const layers = ['::before', '::after'].map(pseudo => getComputedStyle(nav, pseudo));
        return navigator.deviceMemory <= 3
          ? layers.every(layer => layer.backdropFilter === 'none') && getComputedStyle(nav).backgroundColor.startsWith('rgb(')
          : layers.every(layer => layer.pointerEvents === 'none' && layer.backdropFilter !== 'none');
      }), true);
      assert.equal(await page.locator('.archive-links > div').first().evaluate(group => {
        const [recent, previous] = group.querySelectorAll('a');
        return recent.offsetHeight > previous.offsetHeight && previous.offsetHeight >= 44;
      }), true);
      if (width >= 1280) {
        assert.equal(await page.evaluate(() => {
          const box = selector => document.querySelector(selector).getBoundingClientRect();
          return box('.recent-months').top >= box('.converter').bottom &&
            box('.recent-months').top < box('.today').bottom && box('.recent-months').right <= box('.today').left;
        }), true);
      }
      await page.selectOption('#currency', 'JPY');
      assert.equal(await page.locator('.chosen a').getAttribute('href'), '/jpy/');
      assert.equal(await page.locator('.currency-row td:nth-child(5)').first().isVisible(), true);
      await page.locator('#amount').fill('101');
      assert.equal(await page.locator('[data-counter]').getAttribute('aria-hidden'), 'true');
      assert.ok(await page.locator('[data-counter] .rolling-digit').count() > 0);
      await page.locator('#amount').fill('102');
      assert.equal(await page.locator('[data-counter]').textContent(), await page.locator('output').textContent());
      for (const row of await page.locator('.currency-group').all()) {
        await row.scrollIntoViewIfNeeded();
        await page.waitForTimeout(750);
      }
      await layout();
      assert.equal(await page.locator('.currencies').evaluate(nav => Math.abs(nav.getBoundingClientRect().top) < 1), true);
      await page.locator('#amount').fill('1000000000000');
      await page.waitForTimeout(700);
      await layout();
      await page.locator('#direction').click();
      await page.waitForTimeout(700);
      assert.equal(await page.locator('[data-counter]').textContent(), await page.locator('output').textContent());
      await page.emulateMedia({ reducedMotion: 'reduce' });
      await page.locator('#amount').fill('1');
      assert.equal(await page.locator('[data-counter]').textContent(), await page.locator('output').textContent());
      await layout();
      assert.equal(await page.locator('.rolling-digit').count(), 0);
      assert.equal(await page.locator('.scene').evaluate(h => getComputedStyle(h, '::before').animationName), 'none');
      assert.equal(await page.locator('.coin').evaluate(c => getComputedStyle(c).animationName), 'none');
      for (const route of ['/', '/jpy/']) {
        await page.goto(origin + route);
        await page.evaluate(() => scrollTo(0, 0));
        for (const height of [568, 667, 844]) {
          await page.setViewportSize({ width, height });
          await checkScene(page);
        }
      }
      await page.setViewportSize({ width, height: 1000 });
      assert.equal(await page.locator('[data-range="365"]').getAttribute('aria-pressed'), 'true');
      await checkCurrencyField(page);
      await layout();
      assert.equal(await page.locator('.detail-grid .signal').count(), 1);
      await page.locator('[data-range="30"]').click();
      assert.equal(await page.locator('.chart.draw').count(), 0);
      await checkRoundPoints(page, width);
      await page.emulateMedia({ reducedMotion: 'no-preference' });
      await page.goto(origin);
      const link = page.locator('.currency-row [href="/jpy/"]');
      await link.focus();
      await link.press('Enter');
      await page.waitForURL(origin + '/jpy/');
      await page.locator('.detail-grid .signal').scrollIntoViewIfNeeded();
      assert.equal(await page.locator('.detail-grid .signal-track').evaluate(track =>
        getComputedStyle(track, '::after').animationName === 'trace' &&
        getComputedStyle(track).getPropertyValue('--distance') !== ''), true);
      await page.locator('.chart').scrollIntoViewIfNeeded();
      await page.waitForSelector('.chart.draw');
      assert.equal(await page.locator('.observations circle:last-child').evaluate(dot =>
        getComputedStyle(dot).animationName === 'mark'), true);
      for (const days of [30, 365, 0, 90]) {
        await page.locator('[data-range="' + days + '"]').click();
        assert.equal(await page.locator('.range-buttons [aria-pressed="true"]').getAttribute('data-range'), String(days));
        assert.equal(await page.locator('.chart.draw').count(), 1);
      }
      await page.goBack();
      await page.waitForURL(origin + '/');
      await layout();
      for (const path of ['/', '/jpy/', '/jpy/2025/', '/jpy/2025-12/', '/about/', '/privacy/', '/404.html']) {
        await page.goto(origin + path);
        await page.addStyleTag({ content: 'html { font-size: 200% !important; }' });
        if (await page.locator('#amount').count()) {
          await checkCurrencyField(page, true);
          await page.locator('#amount').fill('1000000000000');
        }
        if (path === '/jpy/2025/') {
          assert.equal(await page.locator('.year-table tbody tr').first().evaluate(row =>
            [...row.cells].every(cell => cell.offsetWidth > 0 && cell.offsetHeight > 0)), true);
        }
        await layout();
        assert.deepEqual(await page.evaluate(() => [...document.querySelectorAll('main a, main input, main select, main button, main summary, .currencies a')]
          .filter(el => el.getClientRects().length && (el.offsetHeight < 44 || el.offsetWidth < 44 || parseFloat(getComputedStyle(el).fontSize) < 14))
          .map(el => el.outerHTML.slice(0, 100))), [], path + ' ' + width);
        if (width <= 390 && path === '/') {
          assert.equal(await page.locator('.archive-links > div').first().evaluate(group =>
            group.querySelectorAll('a')[0].offsetLeft === group.querySelectorAll('a')[1].offsetLeft), true);
        }
      }
      await page.goto(origin + '/wide.html');
      assert.equal(await page.locator('.scene[data-wide]').count(), 1);
      await layout();
      await page.addStyleTag({ content: 'html { font-size: 200% !important; }' });
      await layout();
      await page.goto(origin + '/empty-preview/');
      await layout();
      assert.deepEqual(errors, []);
      await context.close();
      const staticContext = await browser.newContext({ javaScriptEnabled: false, viewport: { width, height: 1000 } });
      await staticContext.route('**/*', serve);
      const staticPage = await staticContext.newPage();
      await staticPage.goto(origin);
      assert.match(await staticPage.locator('.scene .gap').textContent(), /원 (싸요|비싸요)/);
      assert.equal(await staticPage.locator('.scene time').getAttribute('datetime'), '2025-12-31');
      assert.equal(await staticPage.locator('.signal-range').count(), 5);
      assert.equal(await staticPage.locator('output').isVisible(), true);
      assert.equal(await staticPage.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
      await staticPage.goto(origin + '/jpy/');
      assert.equal(await staticPage.locator('.signal-range').isVisible(), true);
      assert.equal(await staticPage.locator('.chart').isVisible(), true);
      await checkRoundPoints(staticPage, width);
      assert.equal(await staticPage.locator('.rate').isVisible(), true);
      await staticContext.close();
      console.log(`${width}px: range, huge amount, swap, reduced motion, JPY, empty and JS-off passed`);
    }
    await browser.close();
    browser = await webkit.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 390, height: 844 }, hasTouch: true });
    await page.route('**/*', serve);
    await page.goto(origin);
    await checkCurrencyField(page);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await checkScene(page);
    await page.selectOption('#currency', 'GBP');
    await page.setViewportSize({ width: 320, height: 844 });
    await page.addStyleTag({ content: 'html { font-size: 200% !important; }' });
    await checkCurrencyField(page, true);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    console.log('WebKit: 390px currency field and 320px enlarged labels passed');
  } finally {
    if (browser) await browser.close();
    fs.rmSync(temporary, { recursive: true, force: true });
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
