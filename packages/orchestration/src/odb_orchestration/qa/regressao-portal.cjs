// E9 (ADR-0061): copiado do navegador.cjs do piloto 016b; release em RELEASE_ID.
// Confere os recortes do piloto e as regressões na revisão canônica.
const { chromium, expect } = require('/portal/node_modules/@playwright/test');
const fs = require('fs');
const release = process.env.RELEASE_ID;
if (!release) throw new Error('RELEASE_ID ausente');
const cases = JSON.parse(fs.readFileSync('/out/navegador/cases.json', 'utf8'));
const universes = JSON.parse(fs.readFileSync('/out/navegador/universos.json', 'utf8'));
const result = { release_id: release, cases: [], errors: [], httpErrors: [] };

async function tableReady(page, mobile) {
  if (mobile && await page.getByRole('group', { name: 'Visualização', exact: true }).count()) {
    await page.getByRole('group', { name: 'Visualização', exact: true })
      .getByRole('button', { name: 'Tabela', exact: true }).click();
  }
  const table = page.locator('.data-table').first();
  await expect(table).toBeVisible({ timeout: 120000 });
  await expect.poll(() => table.getByRole('cell').count(), { timeout: 120000 }).toBeGreaterThan(0);
  await expect(table).not.toContainText('Carregando');
  return table;
}

(async () => {
  const browser = await chromium.launch();
  try {
    for (const screen of [{ width: 1440, scheme: 'light' }, { width: 390, scheme: 'dark' }]) {
      for (const c of cases) {
        const mobile = screen.width === 390;
        const name = `${c.name}-${screen.width}-${screen.scheme}`;
        const context = await browser.newContext({ viewport: { width: screen.width, height: mobile ? 844 : 1100 }, colorScheme: screen.scheme, isMobile: mobile, hasTouch: mobile });
        const page = await context.newPage();
        page.on('pageerror', e => result.errors.push(String(e)));
        page.on('response', r => { if (r.status() >= 400) result.httpErrors.push({ url: r.url(), status: r.status() }); });
        let table;
        const transitions = [];
        if (c.kind === 'universes') {
          const first = universes[0];
          await page.goto(`${process.env.PORTAL_URL}/estatisticas/painel?kpi=${first.from}&nivel=brasil`, { waitUntil: 'networkidle', timeout: 180000 });
          await expect(page.locator('body')).toContainText(release.slice(0, 8), { timeout: 120000 });
          // Cada troca espera também o título e a tabela, conforme a prova R3.
          for (const choice of [universes[0], universes[3], universes[2]]) {
            if (mobile) await page.locator('.mobile-bar').getByRole('button', { name: /^Filtros/ }).click();
            await expect(page.getByRole('radio', { name: choice.from_label, exact: true })).toBeChecked({ timeout: 120000 });
            const radio = page.getByRole('radio', { name: choice.to_label, exact: true });
            await radio.scrollIntoViewIfNeeded();
            await radio.click();
            await expect.poll(() => new URL(page.url()).searchParams.get('kpi')).toBe(choice.to);
            await expect(page.getByRole('heading', { level: 1 })).toHaveText(choice.to_title, { timeout: 120000 });
            await page.waitForLoadState('networkidle');
            table = await tableReady(page, mobile);
            await expect(table).toContainText('Brasil');
            await table.evaluate(e => e.scrollIntoView({ block: 'center' }));
            await page.screenshot({ path: `/out/navegador/${name}-${transitions.length + 1}.png`, animations: 'disabled' });
            transitions.push({ from: choice.from, to: choice.to, title: await page.getByRole('heading', { level: 1 }).innerText(), table: (await table.innerText()).slice(0, 2500) });
          }
        } else {
          const query = new URLSearchParams({ kpi: c.kpi_id, nivel: c.level, periodo: c.periods.join(','), dim: c.dimensions.join(','), cat: c.categories.join(','), valores: 'completos' });
          await page.goto(`${process.env.PORTAL_URL}/estatisticas/painel?${query}`, { waitUntil: 'networkidle', timeout: 180000 });
          await expect(page.locator('body')).toContainText(release.slice(0, 8), { timeout: 120000 });
          table = await tableReady(page, mobile);
          for (const value of c.expected_fragments) await expect(table).toContainText(value);
          const dictionary = page.getByRole('note', { name: 'Dicionário de categorias', exact: true });
          if (c.kind === 'nominal') {
            await expect(dictionary).toContainText('0 = Não');
            await expect(dictionary).toContainText('1 = Sim');
            await expect(dictionary).toContainText('sem ordem ou magnitude');
            await expect(page.locator('.area-map')).not.toBeVisible();
            expect(await page.locator('.area-chart').count()).toBe(0);
          } else expect(await dictionary.count()).toBe(0);
        }
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
        expect(overflow).toBeLessThanOrEqual(1);
        await table.evaluate(e => e.scrollIntoView({ block: 'center' }));
        await page.screenshot({ path: `/out/navegador/${name}-tabela.png`, animations: 'disabled' });
        result.cases.push({ name, width: screen.width, scheme: screen.scheme, kpi_id: c.kpi_id, title: await page.getByRole('heading', { level: 1 }).innerText(), table: (await table.innerText()).slice(0, 3000), transitions, overflow });
        fs.writeFileSync('/out/navegador/resultado.json', JSON.stringify(result, null, 2));
        await context.close();
      }
    }
    expect(result.cases).toHaveLength(12);
    expect(result.errors).toEqual([]);
    expect(result.httpErrors).toEqual([]);
    result.passed = true;
  } finally {
    fs.writeFileSync('/out/navegador/resultado.json', JSON.stringify(result, null, 2));
    await browser.close();
  }
})().catch(e => { console.error(e); process.exit(1); });
