const { chromium } = require('/portal/node_modules/playwright');
(async () => {
  const base = process.env.PORTAL_URL;
  const browser = await chromium.launch();
  const out = [];
  for (const path of ['/', '/estatisticas/painel', '/estatisticas/painel?kpi=sidra_t1596_v630']) {
    for (let i = 0; i < 2; i++) {
      const ctx = await browser.newContext();
      const page = await ctx.newPage();
      const cdp = await ctx.newCDPSession(page);
      await cdp.send('Performance.enable');
      const t0 = Date.now();
      let err = null;
      try { await page.goto(base + path, { waitUntil: 'load', timeout: 180000 }); } catch (e) { err = String(e).slice(0, 120); }
      const tLoad = Date.now() - t0;
      // tempo até a busca da home ou a barra lateral responder
      const nav = await page.evaluate(() => { const n = performance.getEntriesByType('navigation')[0]; const p = performance.getEntriesByType('paint'); return { ttfb: n && Math.round(n.responseStart), domInteractive: n && Math.round(n.domInteractive), dcl: n && Math.round(n.domContentLoadedEventEnd), load: n && Math.round(n.loadEventEnd), transfer: n && n.transferSize, decoded: n && n.decodedBodySize, fcp: (p.find(x => x.name === 'first-contentful-paint') || {}).startTime }; }).catch(e => ({ e: String(e) }));
      const m = await cdp.send('Performance.getMetrics');
      const g = Object.fromEntries(m.metrics.map(x => [x.name, x.value]));
      const longTasks = await page.evaluate(() => new Promise(r => { let tot = 0; const o = new PerformanceObserver(l => l.getEntries().forEach(e => tot += e.duration)); try { o.observe({ type: 'longtask', buffered: true }); } catch {} setTimeout(() => r(Math.round(tot)), 1500); }));
      out.push({ path, run: i + 1, wall_ms: tLoad, ...nav, fcp: nav.fcp && Math.round(nav.fcp), jsHeapMB: Math.round(g.JSHeapUsedSize / 1e6), scriptS: +g.ScriptDuration.toFixed(2), layoutS: +g.LayoutDuration.toFixed(2), taskS: +g.TaskDuration.toFixed(2), nodes: g.Nodes, longTaskMs: longTasks, err });
      await ctx.close();
    }
  }
  console.log(JSON.stringify(out, null, 1));
  await browser.close();
})();
