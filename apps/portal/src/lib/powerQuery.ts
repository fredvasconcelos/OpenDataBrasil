const DEFAULT_BASE = "https://api.opendatabrasil.org";

function publicBase(value: string | undefined): string {
  try {
    const url = new URL(value?.trim() || DEFAULT_BASE);
    if (!["http:", "https:"].includes(url.protocol)) return DEFAULT_BASE;
    // Nunca transportar usuário, senha, parâmetros ou fragmento para a consulta.
    return url.origin + url.pathname.replace(/\/+$/, "");
  } catch {
    return DEFAULT_BASE;
  }
}

const API_BASE = publicBase(process.env.NEXT_PUBLIC_API_EXTERNA_URL);

export interface PowerQueryOptions {
  kpiId: string;
  level: string;
  dimensions?: readonly string[];
  categories?: readonly string[];
  periods?: readonly string[];
  within?: string | null;
  /** O grão publicado é o padrão da rota. */
  grain?: string | null;
  correction?: string | null;
}

function literal(value: string): string {
  return `"${value.replaceAll("#(", "#(#)(").replaceAll('"', '""')}"`;
}

/**
 * Parâmetros públicos de um recorte, iguais na consulta M e no modelo do Power BI.
 * Só entram os campos conhecidos da rota; nunca a chave.
 */
function routeParams({
  level, dimensions = [], categories = [], periods = [], within, grain, correction,
}: PowerQueryOptions): [string, string][] {
  const filters = categories.filter((key) => dimensions.some((id) => key.startsWith(`${id}:`)));
  const optional = {
    dimensions: dimensions.join(","),
    categories: filters.join(","),
    periods: periods.join(","),
    within,
    grain,
    correction,
  };
  const params: [string, string][] = [["level", level]];
  for (const [name, value] of Object.entries(optional)) {
    if (value) params.push([name, value]);
  }
  return params;
}

/** Endereço público do ZIP com o modelo do Power BI (ADR-0067 e ADR-0068). O nome do arquivo vem da API. */
export function buildPowerBiModelUrl(options: PowerQueryOptions): string {
  const params = new URLSearchParams(routeParams(options));
  return `${API_BASE}/api/v1/kpis/${encodeURIComponent(options.kpiId)}/modelo.zip?${params.toString()}`;
}

/** Um recorte da ADR-0067. Só os parâmetros públicos da rota entram no código M. */
export function buildPowerQuery(options: PowerQueryOptions): { name: string; code: string } {
  const { kpiId, level, grain } = options;
  const query = routeParams(options).map(([name, value]) => `${name} = ${literal(value)}`);
  const path = `api/v1/kpis/${kpiId}/dados.parquet`;
  return {
    name: [kpiId, level, grain].filter(Boolean).join("_"),
    code: `let
    Fonte = Parquet.Document(
        Binary.Buffer(
            Web.Contents(
                ${literal(API_BASE)},
                [
                    RelativePath = ${literal(path)},
                    Query = [${query.join(", ")}]
                ]
            )
        )
    )
in
    Fonte`,
  };
}
