// E9 (ADR-0061): copiado de navegador016b/acrescimos.cjs da 024d; release em RELEASE_ID.
// Confere as medidas independentes e os recortes territoriais efetivamente servidos.
const { chromium, expect } = require('/portal/node_modules/@playwright/test');
const fs = require('fs');
const cases = JSON.parse(fs.readFileSync('/out/acrescimos.json', 'utf8'));
const release = process.env.RELEASE_ID;
if (!release) throw new Error('RELEASE_ID ausente');
(async () => {
  const browser = await chromium.launch();
  const result = { release_id: release, cases: [], errors: [], httpErrors: [] };
  try {
    for (const [i, c] of cases.entries()) {
      const level = c.label ? ['brasil', 'regiao', 'uf'][i % 3] : c.level;
      const context = await browser.newContext({ viewport: { width: c.width, height: c.width === 390 ? 844 : 1100 }, colorScheme: c.scheme, isMobile: c.width === 390, hasTouch: c.width === 390 });
      const page = await context.newPage();
      page.on('pageerror', e => result.errors.push(String(e)));
      page.on('response', r => { if (r.status() >= 400) result.httpErrors.push({ url: r.url(), status: r.status() }); });
      const query = new URLSearchParams({ kpi: c.kpi_id, nivel: level, periodo: c.periods.join(','), dim: c.dimensions.join(','), cat: c.categories.join(','), valores: 'completos' });
      await page.goto(process.env.PORTAL_URL + '/estatisticas/painel?' + query, { waitUntil: 'networkidle', timeout: 180000 });
      await expect(page.locator('body')).toContainText(release.slice(0, 8), { timeout: 120000 });
      await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
      if (c.width === 390) await page.getByRole('group', { name: 'Visualização', exact: true }).getByRole('button', { name: 'Tabela', exact: true }).click();
      const table = page.locator('.data-table').first();
      await expect(table).toBeVisible();
      expect(await table.getByRole('cell').count()).toBeGreaterThan(0);
      expect(await page.getByRole('note', { name: 'Dicionário de categorias', exact: true }).count()).toBe(0);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      expect(overflow).toBeLessThanOrEqual(1);
      await page.screenshot({ path: `/out/${c.name}.png`, animations: 'disabled' });
      await table.evaluate(e => e.scrollIntoView({ block: 'center' }));
      await page.screenshot({ path: `/out/${c.name}-tabela.png`, animations: 'disabled' });
      result.cases.push({ name: c.name, kpi_id: c.kpi_id, level, title: await page.getByRole('heading', { level: 1 }).innerText(), overflow, table: (await table.innerText()).slice(0, 2500) });
      fs.writeFileSync('/out/acrescimos-resultado.json', JSON.stringify(result, null, 2));
      await context.close();
    }
    expect(result.errors).toEqual([]); expect(result.httpErrors).toEqual([]); result.passed = true;
  } finally { fs.writeFileSync('/out/acrescimos-resultado.json', JSON.stringify(result, null, 2)); await browser.close(); }
})().catch(e => { console.error(e); process.exit(1); });
