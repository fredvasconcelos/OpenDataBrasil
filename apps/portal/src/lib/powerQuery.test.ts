import { afterEach, describe, expect, it, vi } from "vitest";

import { buildPowerBiModelUrl, buildPowerQuery } from "./powerQuery";

const recorte = { kpiId: "sinesp_homicidio_doloso", level: "municipio" };

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("consulta do Power Query", () => {
  it("usa a base pública e só o nível quando o recorte inclui todos os períodos", async () => {
    vi.resetModules();
    vi.stubEnv("NEXT_PUBLIC_API_EXTERNA_URL", undefined);
    const { buildPowerQuery } = await import("./powerQuery");
    const { name, code } = buildPowerQuery({ ...recorte, periods: [], dimensions: [], grain: null });
    expect(name).toBe("sinesp_homicidio_doloso_municipio");
    expect(code).toMatch(/Parquet\.Document\(\s*Binary\.Buffer\(\s*Web\.Contents\(\s*"https:\/\/api\.opendatabrasil\.org",/);
    expect(code).toContain('RelativePath = "api/v1/kpis/sinesp_homicidio_doloso/dados.parquet"');
    expect(code).toContain('Query = [level = "municipio"]');
  });

  it("remove barras finais e exclui credenciais, parâmetros da base e campos alheios à rota", async () => {
    vi.resetModules();
    vi.stubEnv("NEXT_PUBLIC_API_EXTERNA_URL", "https://usuario:senha@exemplo.org/base///?token=segredo#chave");
    const { buildPowerQuery } = await import("./powerQuery");
    const pedido = { ...recorte, token: "segredo", headers: { Authorization: "Bearer segredo" } };
    const { code } = buildPowerQuery(pedido);
    expect(code).toContain('"https://exemplo.org/base"');
    expect(code).not.toMatch(/usuario|senha|chave|segredo|token|Bearer|Authorization|Headers/i);
  });

  it("separa listas por vírgula e aplica só categorias dos detalhamentos ativos", () => {
    const { name, code } = buildPowerQuery({
      ...recorte, dimensions: ["c2", "c79"], categories: ["c79:2670", "c20:1", "c79:2681"],
      periods: ["2024", "2025"], grain: "ano", within: "uf:29", correction: "ipca",
    });
    expect(name).toBe("sinesp_homicidio_doloso_municipio_ano");
    expect(code).toContain('Query = [level = "municipio", dimensions = "c2,c79", categories = "c79:2670,c79:2681", periods = "2024,2025", within = "uf:29", grain = "ano", correction = "ipca"]');
  });

  it("escapa aspas e o início de uma sequência de escape em M", () => {
    const { code } = buildPowerQuery({ ...recorte, kpiId: 'a"b', periods: ['x"y"z#(lf)'] });
    expect(code).toContain('RelativePath = "api/v1/kpis/a""b/dados.parquet"');
    expect(code).toContain('periods = "x""y""z#(#)(lf)"');
  });
});

describe("endereço do modelo do Power BI", () => {
  const pedido = {
    ...recorte, dimensions: ["c2", "c79"], categories: ["c79:2670", "c20:1", "c79:2681"],
    periods: ["2024", "2025"], grain: "ano", within: "uf:29", correction: "ipca",
  };
  const doM = (code: string) =>
    [...code.match(/Query = \[(.*)\]/)![1]!.matchAll(/(\w+) = "([^"]*)"/g)].map((m) => [m[1], m[2]]);

  it.each([pedido, recorte])("leva os mesmos parâmetros da consulta M", (opcoes) => {
    const url = new URL(buildPowerBiModelUrl(opcoes));
    expect(url.pathname).toBe("/api/v1/kpis/sinesp_homicidio_doloso/modelo.zip");
    expect([...url.searchParams]).toEqual(doM(buildPowerQuery(opcoes).code));
  });

  it("nunca leva chave, credencial nem campo alheio à rota", async () => {
    vi.resetModules();
    vi.stubEnv("NEXT_PUBLIC_API_EXTERNA_URL", "https://usuario:senha@exemplo.org/?token=segredo#chave");
    const { buildPowerBiModelUrl } = await import("./powerQuery");
    const url = buildPowerBiModelUrl({ ...pedido, ...{ token: "segredo", chave: "segredo" } });
    expect(url.startsWith("https://exemplo.org/api/v1/kpis/")).toBe(true);
    expect(url).not.toMatch(/usuario|senha|chave|segredo|token|key/i);
  });
});
