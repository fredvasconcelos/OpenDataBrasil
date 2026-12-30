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

interface PowerQueryOptions {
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

/** Um recorte da ADR-0067. Só os parâmetros públicos da rota entram no código M. */
export function buildPowerQuery({
  kpiId, level, dimensions = [], categories = [], periods = [], within, grain, correction,
}: PowerQueryOptions): { name: string; code: string } {
  const filters = categories.filter((key) => dimensions.some((id) => key.startsWith(`${id}:`)));
  const params = {
    dimensions: dimensions.join(","),
    categories: filters.join(","),
    periods: periods.join(","),
    within,
    grain,
    correction,
  };
  const query = [`level = ${literal(level)}`];
  for (const [key, value] of Object.entries(params)) {
    if (value) query.push(`${key} = ${literal(value)}`);
  }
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
