import { expect, test } from "@playwright/test";

for (const width of [1920, 1440, 390]) {
  for (const theme of ["light", "dark"]) {
    test(`proveniência do recorte em ${width}px, tema ${theme}`, async ({ page, request }) => {
      await page.setViewportSize({ width, height: 1000 });
      await page.addInitScript((value) => localStorage.setItem("odbr-theme", value), theme);
      await page.goto("/contas/painel?geography=municipio%3A2506301&period=2025");
      // A composição fica em "Notas e proveniência"; a faixa da fonte é uma linha só.
      const notes = page.locator(".contas-foot .meta-more > summary");
      await expect(notes).toBeVisible({ timeout: 60000 });
      await notes.click();
      const heading = page.getByRole("heading", { name: "De onde vem este montante", exact: true });
      await expect(heading).toBeVisible({ timeout: 60000 });
      const section = heading.locator("..");
      await expect(section).toContainText("R$ 152.084.125,55");
      await expect(section).toContainText("R$ 8.246.771,55");
      await expect(section).toContainText("R$ 160.330.897,10");
      await section.getByText("Como conferir nas fontes e na API", { exact: true }).focus();
      await page.keyboard.press("Enter");
      const link = section.getByRole("link", { name: /Consultar composição deste recorte/ });
      await expect(link).toBeVisible();
      const response = await request.get((await link.getAttribute("href"))!);
      expect(response.ok()).toBeTruthy();
      const data = await response.json();
      expect(data.provenance.source_components).toHaveLength(2);
      expect(data.value_total).toBe(160330897.1);
      await expect(section).toContainText("não aplicam esses filtros automaticamente");
      await heading.scrollIntoViewIfNeeded();
      await page.screenshot({ path: `test-results/proveniencia-${width}-${theme}.png`, fullPage: true });
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
      if (width === 390) await page.getByRole("button", { name: "Filtros", exact: true }).click();
      await page.getByRole("combobox", { name: "Área", exact: true }).selectOption("10");
      await expect(page).toHaveURL(/area=10/);
      await expect(section).not.toContainText("Tesouro Nacional — complemento do FPM");
      const filtered = new URL((await link.getAttribute("href"))!, "http://portal");
      expect(filtered.searchParams.getAll("filter")).toEqual(["function:10"]);
    });
  }
}
