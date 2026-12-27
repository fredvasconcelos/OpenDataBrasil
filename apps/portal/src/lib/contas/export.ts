// Exportação das contas para BI: um ZIP em estrela, com os mesmos filtros da tabela. O
// caminho da rota fica só aqui.
import { ApiRequestError } from "@/lib/api";
import { contasQuery } from "@/lib/api/contas";

export interface ContasBiFilters {
  lens: "A" | "B";
  geography_key: string;
  periods: string[];
  group_by: string;
  filter?: string[];
  sort?: "value" | "name";
}

export const contasBiPath = ({ lens, geography_key, periods, group_by, filter, sort }: ContasBiFilters) =>
  `/odb-api/contas/export${contasQuery({ format: "bi", lens, geography_key, periods, group_by, filter, sort })}`;

export async function downloadContasBi(filters: ContasBiFilters): Promise<{ blob: Blob; filename: string }> {
  const response = await fetch(contasBiPath(filters), { cache: "no-store" });
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { error?: { code?: string; message?: string } } | null;
    throw new ApiRequestError(response.status, body?.error?.code ?? "contas_unavailable", body?.error?.message ?? `HTTP ${response.status}`);
  }
  const filename = /filename="([^"]+)"/.exec(response.headers.get("content-disposition") ?? "")?.[1] ?? "contas-bi.zip";
  return { blob: await response.blob(), filename };
}
