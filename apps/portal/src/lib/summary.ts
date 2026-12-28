// Cartão-resumo do território selecionado e citação (canvas de layout do painel, 06/12/2026,
// propostas 1 e 3). Só usa o que a API entregou ao mapa: nada é estimado nem completado.

export interface RankedValue {
  geography_key: string;
  value: number | null;
  status: string;
}

/**
 * Posição do território entre os do mapa, do maior para o menor valor. Empates dividem a
 * posição (dois primeiros = "1 de N"). Sem valor numérico, não há posição.
 */
export function rankOf(
  key: string,
  values: readonly RankedValue[],
): { position: number; total: number } | null {
  const numeric = values.filter((v) => typeof v.value === "number" && Number.isFinite(v.value));
  const own = numeric.find((v) => v.geography_key === key);
  if (!own || numeric.length < 2) return null;
  const position = 1 + numeric.filter((v) => (v.value as number) > (own.value as number)).length;
  return { position, total: numeric.length };
}

/**
 * Participação do território na soma dos territórios do mapa. Só existe quando a soma tem
 * sentido e está completa: indicador aditivo, medida em total (não o % de uma categoria),
 * todos os valores publicados e válidos, nenhum negativo. Caso contrário, `null`: ausente,
 * sigilo ou soma parcial nunca viram uma participação aproximada.
 */
export function shareOf(
  key: string,
  values: readonly RankedValue[],
  { additivity, measure }: { additivity: string; measure: string },
): number | null {
  if (additivity !== "additive" || measure !== "total" || values.length < 2) return null;
  if (!values.every((v) => v.status === "valid" && typeof v.value === "number" && v.value >= 0)) return null;
  const own = values.find((v) => v.geography_key === key);
  const sum = values.reduce((acc, v) => acc + (v.value as number), 0);
  if (!own || sum <= 0) return null;
  return (own.value as number) / sum;
}

/** Tabela da fonte como aparece na citação: "tabela SIDRA 9606" ou o identificador de outra fonte. */
export function sourceTableText(source: {
  system?: string | null;
  institution?: string | null;
  source_table_id: string;
}): string {
  const sidra = source.system === "SIDRA" || !source.institution;
  return sidra ? `tabela SIDRA ${source.source_table_id}` : source.source_table_id;
}

/** Data de acesso no fuso de Brasília, como dd/mm/aaaa. */
export function accessDate(now: Date = new Date()): string {
  return now.toLocaleDateString("pt-BR", { timeZone: "America/Sao_Paulo" });
}
