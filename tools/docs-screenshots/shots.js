const { chromium } = require('playwright');
const [,, lang, out] = process.argv;
const B = 'http://127.0.0.1:8099';
const pages = [['dashboard','/'],['live','/live'],['stats','/stats'],['library','/library'],['catalog','/catalog'],
 ['menu','/menu'],['answers','/answers'],['answer-wizard','/answers/new'],['machines','/machines'],['proxmox','/proxmox'],
 ['bootlog','/bootlog'],['logs','/logs'],['network','/network'],['users','/users'],['mail','/mail'],['settings','/settings'],['help','/help']];
(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: lang });
  const p = await ctx.newPage();
  await p.goto(B + '/login'); await p.waitForTimeout(400);
  await p.screenshot({ path: `${out}/login.png` });
  await p.fill('input[name=username]', 'reinder'); await p.fill('input[name=password]', 'demo-demo-123');
  await Promise.all([p.waitForNavigation(), p.press('input[name=password]', 'Enter')]);
  for (const [n, u] of pages) {
    await p.goto(B + u); await p.waitForTimeout(n === 'live' || n === 'dashboard' || n === 'stats' ? 2500 : 900);
    await p.screenshot({ path: `${out}/${n}.png` });
  }
  await p.goto(B + '/'); await p.waitForTimeout(800);
  await p.click('#infoBtn'); await p.waitForTimeout(800);
  await p.screenshot({ path: `${out}/info.png` });
  // light theme sample
  await p.evaluate(() => { document.documentElement.dataset.theme = 'light'; });
  await p.keyboard.press('Escape'); await p.goto(B + '/library');
  await p.evaluate(() => { localStorage.setItem('theme','light'); document.documentElement.dataset.theme = 'light'; });
  await p.waitForTimeout(600); await p.screenshot({ path: `${out}/library-light.png` });
  await p.evaluate(() => localStorage.setItem('theme','dark'));
  await b.close();
})();
