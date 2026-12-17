const assert = require('node:assert/strict');
const { chromium } = require('playwright');

async function run() {
  const browser = await chromium.launch({executablePath: process.env.PLAYWRIGHT_EXECUTABLE_PATH});
  try {
    const page = await browser.newPage();
    const send = async (question) => {
      await page.locator('#input').fill(question);
      await page.locator('#send').click();
      await page.waitForFunction(() => !document.querySelector('#send').disabled);
    };
    const check = async () => {
      const last = page.locator('.message.bot').last();
      assert.match(await last.innerText(), /Лиссабон/);
      assert.equal(await last.locator('.reply-day').count(), 2);
    };
    await page.goto('http://127.0.0.1:8017/#chat');
    // Воспроизводим старый клиентский поиск, который не принимал выбранный город.
    await page.evaluate(() => {
      const search = Companion.search;
      Companion.search = (text, origin, limit) => search(text, origin, limit);
    });
    await send('хочу поехать в лиссабон');
    const cards = page.locator('.destination-offer');
    assert.deepEqual(await cards.locator('h3').allTextContents(), ['Лиссабон']);
    await cards.getByRole('button', {name: /Выбрать и собрать маршрут/}).click();
    await page.waitForFunction(() => !document.querySelector('#send').disabled);
    await check();
    await page.locator('#new-trip').click();
    let intentCalls = 0;
    await page.route('**/api/intent', route => {
      intentCalls++;
      return route.fulfill({json: {intent:'destinations', query:'Подбери город на 2 дня', city:''}});
    });
    await send('хочу на 2 дня в лиссабон, составь маршрут');
    await check();
    assert.equal(intentCalls, 0);
    await page.locator('#new-trip').click();
    await send('хочу в лиссабон с друзьями на 2 дня');
    await check();
    const trip = await page.evaluate(() => JSON.parse(localStorage.getItem('travelai-chat-v2')));
    assert.equal(trip.preferences.company, 'С друзьями');
    assert.equal(intentCalls, 0);
    await page.locator('#new-trip').click();
    await send('Подбери город на 2 дня');
    assert.ok(await page.locator('.destination-offer').count());
    await send('лиссабон');
    await check();
    assert.equal(intentCalls, 1);
    console.log('All four Lisbon flows produce a two-day route.');
  } finally {
    await browser.close();
  }
}
run().catch(error => { console.error(error); process.exitCode = 1; });
