/* Run with Playwright on NODE_PATH and generated pages as the first argument. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {chromium} = require('playwright');

async function checkChessControls(page, width) {
  // Include a long history even if the fixture's first-legal game ends early.
  await page.evaluate(() => {
    const sample = events.slice(1);
    for (let i = 0; events.length < 241; i++) events.push(sample[i % sample.length]);
    renderPlayerPanels();
    setSelected(0);
  });
  for (const index of [0, 29, 240]) {
    const layout = await page.evaluate(index => {
      setSelected(index);
      const board = document.querySelector('.chessboard').getBoundingClientRect();
      const active = document.querySelector('button.move[aria-current="true"]');
      const list = active?.parentElement.getBoundingClientRect();
      const row = active?.getBoundingClientRect();
      return {
        fits: board.top >= 0 && board.bottom <= innerHeight && scrollY === 0,
        width: document.documentElement.scrollWidth,
        wrapped: [...document.querySelectorAll('.detail')].every(d => d.scrollWidth <= d.clientWidth),
        visible: !index || (row && row.top >= list.top - 1 && row.bottom <= list.bottom + 1),
      };
    }, index);
    assert(layout.fits && layout.visible, `chess board or current move out of view at ${index}/${width}`);
    assert(layout.wrapped && layout.width <= width, `chess details overflow at ${index}/${width}`);
  }
  if (width === 1440) {
    // Just above the stacked layout, the rank labels take up a substantial
    // part of the frame. The piece size must follow the playing area alone.
    const previous = page.viewportSize();
    try {
      await page.setViewportSize({width: 981, height: 800});
      const sizes = await page.evaluate(() => {
        setSelected(0);
        const board = document.querySelector('.chessboard');
        const piece = board.querySelector('.piece');
        return {
          font: parseFloat(getComputedStyle(piece).fontSize),
          cell: piece.closest('.square').getBoundingClientRect().width,
          overflow: board.scrollHeight - board.clientHeight,
        };
      });
      assert(sizes.font <= 0.85 * sizes.cell, 'pieces should leave space within each square');
      assert(sizes.overflow <= 1, 'the last rank should fit inside the board');
    } finally {
      await page.setViewportSize(previous);
    }
  }
  for (const [button, index, key] of [['next', -2, 'Enter'], ['prev', 1, 'ArrowLeft']]) {
    await page.evaluate(i => setSelected(i < 0 ? events.length + i : i), index);
    await page.locator(`#${button}`).focus();
    await page.keyboard.press(key);
    assert.equal(await page.evaluate(() => document.activeElement.id), 'play');
    assert(await page.locator(`#${button}`).isDisabled());
  }
  await page.evaluate(() => {
    events.splice(1);
    renderPlayerPanels();
    setSelected(0);
  });
  assert.equal(await page.locator('.controls button:disabled').count(), 3);
}

(async () => {
  const root = path.resolve(process.argv[2]);
  const files = fs.readdirSync(root).filter(name => name.endsWith('.html')).sort();
  assert.equal(files.length, 50);
  const browser = await chromium.launch({headless: true});
  let checks = 0;
  try {
    const shell = await browser.newPage();
    const html = fs.readFileSync(path.join(root, 'chess.html'), 'utf8');
    await shell.setContent(html.split('<script type="application/json" id="events">')[0]);
    assert.equal(await shell.locator('.controls button:disabled').count(), 3);
    assert.match(await shell.locator('#turnStatus').innerText(), /Loading replay/);
    assert.equal(await shell.locator('.stage').getAttribute('aria-busy'), 'true');
    await shell.close();
    for (const width of [320, 390, 768, 1440]) {
      const page = await browser.newPage({viewport: {width, height: 900}});
      const errors = [];
      page.on('pageerror', error => errors.push(error.message));
      for (const name of files) {
        await page.goto(pathToFileURL(path.join(root, name)).href);
        assert.equal(errors.length, 0, `${name} script errors`);
        assert.equal(await page.locator('.stage').getAttribute('aria-busy'), 'false');
        const inspect = async () => {
          const data = await page.evaluate(() => ({
            width: document.documentElement.scrollWidth,
            viewport: window.innerWidth,
            targets: [...document.querySelectorAll('button.move')].map(b => b.getBoundingClientRect().height),
            table: document.querySelectorAll('#board [role="table"]').length,
            cells: [...document.querySelectorAll('#board [role="cell"]')].map(c => c.getAttribute('aria-label')),
            summary: document.querySelectorAll('#board .state-summary dl').length,
            raw: document.querySelectorAll('#board pre').length,
            details: document.getElementById('details').innerText,
            chess: Boolean((events[selected] || {}).public_state?.fen),
          }));
          assert(data.width <= data.viewport, `${name} overflow ${data.width}/${width}`);
          assert(data.targets.every(height => height >= 24), `${name} small targets`);
          assert(data.table || data.summary, `${name} missing public state presentation`);
          assert(data.cells.every(label => label && label.length > 0), `${name} unlabeled cell`);
          assert.equal(data.raw, 0, `${name} raw JSON fallback`);
          if (!data.chess) assert(!data.details.includes('FEN') && !data.details.includes('checkmate'), `${name} chess details`);
          checks++;
        };
        await inspect();
        await page.keyboard.press('Tab');
        assert.equal(await page.evaluate(() => document.activeElement.id), 'play', `${name} controls not first`);
        const before = await page.evaluate(() => selected);
        await page.keyboard.press('ArrowRight');
        assert.equal(await page.evaluate(() => selected), before + 1, `${name} arrow navigation`);
        assert.equal(await page.evaluate(() => document.activeElement.id), 'play', `${name} control lost focus`);
        const move = page.locator('button.move').first();
        if (await move.count()) {
          await move.focus();
          const index = await move.getAttribute('data-event-index');
          await page.keyboard.press('Enter');
          assert.equal(await page.evaluate(() => document.activeElement.dataset.eventIndex), index, `${name} move lost focus`);
        }
        await page.keyboard.press('End');
        await inspect();
        assert.equal(await page.locator('#turnStatus').getAttribute('aria-live'), 'polite');
        if (name === 'chess.html') {
          await page.evaluate(() => window.scrollTo(0, 0));
          await checkChessControls(page, width);
        }
        // Check numeric zero at its actual event, rather than a source-string assertion.
        const zero = await page.evaluate(() => events.findIndex(event => event.action === 0));
        if (zero > 0) {
          await page.evaluate(index => setSelected(index), zero);
          assert.equal(await page.evaluate(() => labelForAction(currentMove())), '0', `${name} zero action identity`);
        }
      }
      const unsafe = await page.evaluate(() => {
        const board = document.getElementById('board');
        board.innerHTML = renderChess({public_state: {fen: '<img src=x onerror=alert(1)>/8/8/8/8/8/8/8'}});
        const chessImages = board.querySelectorAll('img').length;
        board.innerHTML = renderSummary({'<img src=x>': {value: '<img src=x onerror=alert(1)>'}});
        return chessImages + board.querySelectorAll('img').length;
      });
      assert.equal(unsafe, 0, 'untrusted public state must stay escaped');
      await page.close();
    }
    const securityPage = await browser.newPage();
    await securityPage.goto(pathToFileURL(path.join(root, "security/escaped.html")).href);
    assert.equal(await securityPage.evaluate(() => Boolean(window.eslamsInjected)), false, "mixed-case script close must be inert");
    assert.equal(await securityPage.locator("img").count(), 0, "untrusted state text must not create elements");
    assert((await securityPage.locator("#board").innerText()).includes("</SCRIPT>"));
    await securityPage.close();
    console.log(`${files.length} arenas passed ${checks} initial/final viewport checks plus keyboard/focus/zero-label regressions`);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
