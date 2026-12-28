// Escala da unidade e abreviação dos valores na exibição (ADR-0047, regra exibicao-valores/1).
// Só a tela muda: dados, API e exportações ficam como a fonte (D1). A escala de cada unidade vem
// de configs/catalog/unidades.toml (D2), copiada em unidades.json pelo gerador; unidade sem
// entrada aparece como foi publicada. Implementação própria e determinística (D3.8): sem
// `notation: "compact"`, que varia com a versão do ICU de cada navegador.
import messages from "../../messages/pt-BR.json";
import { MISSING } from "./format";
import table from "./unidades.json";

export const RULE_VERSION: string = table.regra;

export interface UnitDisplay {
  /** Unidade como a fonte publicou ("Mil pessoas"). */
  unit: string;
  kind: string;
  /** Multiplicador do valor publicado ("Mil pessoas" = 1.000). */
  factor: number;
  singular: string;
  plural: string;
  currency: boolean;
}

interface Scale {
  factor: number;
  one: string;
  many: string;
}

const SCALES: readonly Scale[] = [
  { factor: 1e12, one: "trilhão", many: "trilhões" },
  { factor: 1e9, one: "bilhão", many: "bilhões" },
  { factor: 1e6, one: "milhão", many: "milhões" },
  { factor: 1e3, one: "mil", many: "mil" },
];
/** Abaixo disto o valor real fica por extenso, com separador de milhar (D3.2). */
const THRESHOLD = 10_000;

type Entry = { tipo: string; fator: number | null; singular: string; plural: string };
const UNITS = table.unidades as Record<string, Entry>;

/** A escala de exibição da unidade publicada, ou `null` quando ela nunca abrevia ou não está mapeada. */
export function unitDisplay(unit: string | null | undefined): UnitDisplay | null {
  const entry = unit ? UNITS[unit] : undefined;
  if (!unit || !entry || !entry.fator) return null;
  return {
    unit,
    kind: entry.tipo,
    factor: entry.fator,
    singular: entry.singular,
    plural: entry.plural,
    currency: entry.tipo === "moeda",
  };
}

const formatters = new Map<string, Intl.NumberFormat>();
function number(value: number, min: number, max: number): string {
  const key = `${min}:${max}`;
  let f = formatters.get(key);
  if (!f) {
    f = new Intl.NumberFormat("pt-BR", { minimumFractionDigits: min, maximumFractionDigits: max });
    formatters.set(key, f);
  }
  return f.format(value === 0 ? 0 : value);
}

function round(value: number, decimals: number): number {
  const p = 10 ** decimals;
  return Math.round(value * p) / p;
}

/** Casas decimais do valor publicado (até 6): a precisão da fonte. */
export function sourceDecimals(raw: number): number {
  if (!Number.isFinite(raw) || Number.isInteger(raw)) return 0;
  const text = String(Math.abs(raw));
  if (text.includes("e")) return 6;
  return Math.min(6, (text.split(".")[1] ?? "").length);
}

/** Símbolo da moeda antes do valor: "R$", "US$", "US$ FOB" (o ano dos preços constantes fica no rótulo). */
function currencySymbol(ud: UnitDisplay): string {
  return ud.singular.split(" de ")[0] ?? ud.singular;
}

/**
 * Valor real na forma longa (D3): "18,2 milhões", "2 mil", "4.321", "R$ 1,2 bilhão".
 * Até 3 algarismos significativos, nunca mais precisão do que a fonte publicou, e 999.950
 * vira "1 milhão" (não "1.000 mil"). O substantivo da unidade não entra: ele aparece uma vez
 * no cabeçalho (D7); só o símbolo da moeda acompanha cada valor.
 */
export function scaleValue(raw: number, ud: UnitDisplay): string {
  const real = raw * ud.factor;
  const abs = Math.abs(real);
  const step = ud.factor * 10 ** -sourceDecimals(raw);
  let text: string;
  if (abs < THRESHOLD) {
    const decimals = Math.max(0, Math.min(2, Math.ceil(-Math.log10(step) - 1e-9)));
    text = number(round(real, decimals), 0, decimals);
  } else {
    let i = SCALES.findIndex((s) => abs >= s.factor);
    for (;;) {
      const scale = SCALES[i] as Scale;
      const value = real / scale.factor;
      const intDigits = Math.floor(Math.log10(Math.abs(value))) + 1;
      const bySource = Math.max(0, Math.floor(Math.log10(scale.factor / step) + 1e-9));
      const decimals = Math.min(Math.max(0, 3 - intDigits), bySource);
      const rounded = round(value, decimals);
      if (Math.abs(rounded) >= 1000 && i > 0) {
        i -= 1;
        continue;
      }
      text = `${number(rounded, 0, decimals)} ${Math.abs(rounded) < 2 ? scale.one : scale.many}`;
      break;
    }
  }
  return ud.currency ? `${currencySymbol(ud)} ${text}` : text;
}

/** Como `formatValue`, mas com a escala da unidade: ausente nunca vira zero (D3.7). */
export function formatScaled(raw: number | null | undefined, status: string, ud: UnitDisplay): string {
  if (raw === null || raw === undefined) return MISSING[status] ?? "sem dado";
  const text = scaleValue(raw, ud);
  return status === "partial_period" || status === "partial_sum" ? `${text} (${messages.valueStatus.partial})` : text;
}

/** Valor na unidade publicada, sem abreviação nem perda das até 13 casas da fonte. */
export function formatPublished(raw: number | null | undefined, status = "valid"): string {
  if (raw === null || raw === undefined) return MISSING[status] ?? "sem dado";
  const text = number(raw, 0, 13);
  return status === "partial_period" || status === "partial_sum" ? `${text} (${messages.valueStatus.partial})` : text;
}

/** O substantivo depois do total: "de pessoas" após milhão/bilhão/trilhão, "pessoas" após "mil"; moeda, nada. */
export function nounAfter(text: string, ud: UnitDisplay): string {
  if (ud.currency) return "";
  return /(milhão|milhões|bilhão|bilhões|trilhão|trilhões)$/.test(text) ? `de ${ud.plural}` : ud.plural;
}

/** A nota do rodapé (D7) vale quando algum valor foi convertido (fator) ou abreviado. */
export function isConverted(raw: number | null | undefined, ud: UnitDisplay): boolean {
  return ud.factor !== 1 || (raw !== null && raw !== undefined && Math.abs(raw * ud.factor) >= THRESHOLD);
}

export interface AxisScale {
  /** Fator da escala escolhida (1 = sem escala). */
  factor: number;
  decimals: number;
  /** Nome da escala no plural ("milhões"), ou `null` sem escala. */
  name: string | null;
  /** Um valor real na escala e casas do eixo, todos iguais (D4, regra 1). */
  format: (real: number) => string;
}

const EPS = 1e-6;
function exact(values: readonly number[], factor: number, decimals: number): boolean {
  const p = 10 ** decimals;
  return values.every((v) => Math.abs((v / factor) * p - Math.round((v / factor) * p)) < EPS * Math.max(1, Math.abs((v / factor) * p)));
}

function makeAxis(factor: number, decimals: number, name: string | null): AxisScale {
  return { factor, decimals, name, format: (real) => number(round(real / factor, decimals), decimals, decimals) };
}

/**
 * Escala única do eixo e da legenda (D4): uma escala e as mesmas casas em todas as marcas,
 * escolhidas por (1) no máximo 1 casa, 2 só sem outra opção; (2) a escala natural do topo,
 * com a maior marca entre 1 e 999; (3) o rótulo mais estreito; (4) a maior escala. Abaixo
 * de 10.000, sem escala.
 */
export function axisScale(reals: readonly number[]): AxisScale {
  const values = reals.filter((v) => Number.isFinite(v));
  const top = values.reduce((m, v) => Math.max(m, Math.abs(v)), 0);
  if (top < THRESHOLD) {
    const decimals = [0, 1, 2].find((d) => exact(values, 1, d)) ?? 2;
    return makeAxis(1, decimals, null);
  }
  const width = (axis: AxisScale) => values.reduce((m, v) => Math.max(m, axis.format(v).length), 0);
  for (const allowed of [[0, 1], [2]]) {
    const candidates = SCALES.flatMap((s) =>
      allowed.filter((d) => exact(values, s.factor, d)).slice(0, 1).map((d) => makeAxis(s.factor, d, s.many)),
    );
    if (!candidates.length) continue;
    const natural = (a: AxisScale) => (top / a.factor >= 1 && top / a.factor < 1000 ? 0 : 1);
    candidates.sort((a, b) => natural(a) - natural(b) || width(a) - width(b) || b.factor - a.factor);
    return candidates[0] as AxisScale;
  }
  // Sem escala exata com até 2 casas: a escala natural do topo, com 1 casa.
  const scale = SCALES.find((s) => top >= s.factor) as Scale;
  return makeAxis(scale.factor, 1, scale.many);
}

/** Título do eixo ou da legenda com a escala: "Pessoas (milhões)", "R$ (bilhões)", "Pessoas". */
export function axisTitle(ud: UnitDisplay, axis: AxisScale): string {
  const base = ud.currency ? ud.plural : ud.plural.charAt(0).toUpperCase() + ud.plural.slice(1);
  return axis.name ? `${base} (${axis.name})` : base;
}

export interface TableScale {
  /** Título do cabeçalho com a escala: "pessoas (milhões)", "R$ (bilhões)", "pessoas". */
  label: string;
  decimals: number;
  /** Valor publicado na escala única da tabela, com as mesmas casas em todas as células. */
  format: (raw: number) => string;
  /** Valor completo na unidade da fonte (D6): "2.615 mil pessoas". */
  full: (raw: number) => string;
}

/**
 * Escala única da tabela (D5): a escala natural da mediana dos valores absolutos não nulos
 * visíveis; casas iguais em todas as células (0 com a mediana na escala ≥ 100, 1 com ≥ 10,
 * senão 2, e nunca mais do que a fonte publicou). Valor diferente de zero que arredonda para
 * zero aparece como "< 0,01" (ou "< 0,1", "< 1"), nunca como "0".
 */
export function tableScale(raws: readonly (number | null | undefined)[], ud: UnitDisplay): TableScale {
  const present = raws.filter((v): v is number => v !== null && v !== undefined && Number.isFinite(v));
  const abs = present.filter((v) => v !== 0).map((v) => Math.abs(v * ud.factor)).sort((a, b) => a - b);
  const median = abs.length ? (abs[Math.floor((abs.length - 1) / 2)]! + abs[Math.ceil((abs.length - 1) / 2)]!) / 2 : 0;
  const scale = median >= THRESHOLD ? (SCALES.find((s) => median >= s.factor) ?? null) : null;
  const factor = scale?.factor ?? 1;
  const inScale = median / factor;
  const byRule = inScale >= 100 ? 0 : inScale >= 10 ? 1 : 2;
  const sourceDigits = present.reduce((m, v) => Math.max(m, sourceDecimals(v)), 0);
  const bySource = Math.max(0, Math.floor(Math.log10(factor / (ud.factor * 10 ** -sourceDigits)) + 1e-9));
  const decimals = Math.min(byRule, bySource);
  const tiny = number(10 ** -decimals, decimals, decimals);
  const base = ud.plural;
  return {
    label: scale ? `${base} (${scale.many})` : base,
    decimals,
    format: (raw) => {
      const value = round((raw * ud.factor) / factor, decimals);
      if (raw !== 0 && value === 0) return raw > 0 ? `< ${tiny}` : `> -${tiny}`;
      return number(value, decimals, decimals);
    },
    full: (raw) => `${number(raw, 0, 6)} ${ud.unit.toLowerCase()}`,
  };
}
