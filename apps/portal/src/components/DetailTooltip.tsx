"use client";

import { AgroIcon } from "@/components/agroIcons";
import { categoryIcon } from "@/components/agroIconMap";
import { FaIcon } from "@/components/FaIcon";
import { FA } from "@/lib/faIcons";
import { useTranslations } from "next-intl";
import { createContext, useContext, useLayoutEffect, useMemo, useRef } from "react";

import { formatPublished, formatScaled, isConverted, nounAfter, type UnitDisplay } from "@/lib/displayUnits";
import { formatPeriod, formatShare, unitSuffix } from "@/lib/format";
import { SERIES } from "@/lib/theme";
import type { Detail, DetailNode } from "@/lib/types";

interface Props {
  /** Escala da unidade (ADR-0047, D7): valores na forma longa e nota única no rodapé. */
  valueDisplay?: UnitDisplay | null;
  name: string;
  detail: Detail | null;
  loading: boolean;
  error?: boolean;
  x: number;
  y: number;
}

// Tooltip do mapa (Design System ODBr): só o território sob o ponteiro, com os sub-KPIs
// das dimensões marcadas em "Detalhar por", na ordem de dimension_order
// (ex.: cor ou raça > sexo). Cada percentual é sobre o nó de cima (share_pct da API).
// Três formas, escolhidas pelos dados:
//   1. Categorias (ex.: só cor ou raça): barra de composição + uma barra por categoria.
//   2. Categorias > sexo: idem, com a divisão homens/mulheres sob cada categoria.
//   3. Só sexo: pictograma de 10 figuras + barra dividida + números grandes.
// Outros segundos níveis viram uma lista curta sob a categoria.
//
// Muitas variáveis (v2.3): o tooltip deixa de crescer para baixo e fica LARGO e BAIXO.
//   4. Matriz (largo): quando todas as categorias têm os MESMOS filhos (ex.: classe de
//      rendimento × 11 grupos de despesa) e as linhas passariam de MATRIX_MIN. Parte 1:
//      resumo numerado das categorias com barra (parte do total, ou proporção do maior
//      valor quando o KPI não é aditivo). Parte 2: tabela filhos × categorias, colunas
//      pelo número da parte 1, células com tom pelo valor da linha e o maior em negrito.
//   5. Duas colunas: muitas categorias sem filhos (> COLUMNS_MIN) viram lista em 2 colunas.
//   6. Agrupado (DS 2.3.16): categorias com filhos DIFERENTES (ex.: grupo de lavoura →
//      produtos) e mais de GROUPED_MIN linhas no total. Os blocos (categoria + filhos) se
//      distribuem em 2 ou 3 colunas, sem partir um bloco, para o tooltip caber na tela.
// Sempre dentro da janela: mede largura e altura e corrige a posição antes de pintar.

const WIDTH = 340;
const WIDE_COLUMNS = 560;
const MATRIX_MIN = 14;
const COLUMNS_MIN = 10;
const MATRIX_MAX_COLS = 12;
const GROUPED_MIN = 18;
const GROUPED_ROWS = 16; // linhas por coluna, na forma agrupada
const GROUPED_COL = 300;
const EDGE = 12;
const MALE = "M8.6 8.2h6.8a1.6 1.6 0 011.6 1.6V15h-2.3v7h-6.4v-7H7V9.8a1.6 1.6 0 011.6-1.6z";
const FEMALE = "M9.6 8.2h4.8l3.4 8.6h-3.1V22h-5.4v-5.2H6.2z";
const MEN = "var(--odbr-series-1)";
const WOMEN = "var(--odbr-series-2)";

type Sex = "m" | "f";

type ValueFormatter = (value: number | null | undefined, status?: string) => string;
/** Formatação dos valores do tooltip: a da unidade (ADR-0047) quando houver, senão a comum. */
const ValueFormat = createContext<ValueFormatter>(formatPublished);

function normalize(text: string): string {
  return text.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase().trim();
}

function sexOf(node: DetailNode): Sex | null {
  const l = normalize(node.label);
  if (l.startsWith("homem") || l.startsWith("homens") || l === "masculino") return "m";
  if (l.startsWith("mulher") || l === "feminino") return "f";
  return null;
}

function sexPair(nodes: readonly DetailNode[]): [DetailNode, DetailNode] | null {
  if (nodes.length !== 2) return null;
  const m = nodes.find((n) => sexOf(n) === "m");
  const f = nodes.find((n) => sexOf(n) === "f");
  return m && f ? [m, f] : null;
}

/** Reconhece também seleções parciais e sexo com outras dimensões aninhadas. */
function sexBreakdown(nodes: readonly DetailNode[]): DetailNode[] | null {
  if (!nodes.length || nodes.length > 3) return null;
  const known = nodes.some((n) => sexOf(n) !== null);
  const kind = (n: DetailNode) => sexOf(n) ?? (
    /^(nao informado|ignorado|sexo nao informado|sexo ignorado)$/.test(normalize(n.label)) &&
    (known || n.classification_id === "sexosinesp" || n.classification_id === "sexosim") ? "unknown" : null
  );
  const kinds = nodes.map(kind);
  if (kinds.some((k) => k === null) || new Set(kinds).size !== nodes.length) return null;
  return [...nodes].sort((a, b) => ["m", "f", "unknown"].indexOf(kind(a)!) - ["m", "f", "unknown"].indexOf(kind(b)!));
}

const childrenOf = (node: DetailNode): DetailNode[] => node.children ?? [];
const clamp = (share: number | null | undefined) => (share === null || share === undefined ? 0 : Math.max(0, Math.min(100, share)));
const byValue = (a: DetailNode, b: DetailNode) => (b.value ?? -Infinity) - (a.value ?? -Infinity);
const shareOrValue = (n: DetailNode) => (n.value === null ? formatPublished(n.value, n.status) : formatShare(n.share_pct));
const keyOf = (n: DetailNode) => n.category_key ?? n.label;

function hasShare(node: DetailNode): boolean {
  return node.share_pct !== null || childrenOf(node).some(hasShare);
}

function hasComposition(node: DetailNode): boolean {
  return node.children_share_basis === "displayed_sum" || childrenOf(node).some(hasComposition);
}

function hasGroupBase(node: DetailNode): boolean {
  return node.children_share_basis === "published_group" || childrenOf(node).some(hasGroupBase);
}

/** Parte dos homens na barra dividida, mesmo se um dos lados estiver sob sigilo. */
function menShare(m: DetailNode, f: DetailNode): number {
  if (m.share_pct !== null) return clamp(m.share_pct);
  if (f.share_pct !== null) return 100 - clamp(f.share_pct);
  return 50;
}

function Figure({ sex, size = 13, color }: { sex: Sex; size?: number; color?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" style={color ? { fill: color } : undefined}>
      <circle cx="12" cy="4" r="2.6" />
      <path d={sex === "m" ? MALE : FEMALE} />
    </svg>
  );
}

function PairLine({ pair, color }: { pair: [DetailNode, DetailNode]; color: string }) {
  const [m, f] = pair;
  return (
    <div className="tt-pair">
      <span className="tt-pair-side">
        <Figure sex="m" />
        <span className="sr-only">{m.label} </span>
        {shareOrValue(m)}
      </span>
      <span className="tt-pair-bar" aria-hidden="true">
        <span style={{ width: `${menShare(m, f)}%`, background: color }} />
        <span className="rest" style={{ background: color }} />
      </span>
      <span className="tt-pair-side end">
        {shareOrValue(f)}
        <span className="sr-only"> {f.label}</span>
        <Figure sex="f" />
      </span>
    </div>
  );
}

/** Segundo nível (ex.: produtos de um grupo de lavoura): valor, % do pai e barra na cor dele.
 * Compacto (forma agrupada): os filhos com zero ou sem dado viram uma linha de resumo. */
function SubList({ nodes, color, compact = false }: { nodes: DetailNode[]; color: string; compact?: boolean }) {
  const fv = useContext(ValueFormat);
  const t = useTranslations("dashboard");
  const sorted = [...nodes].sort(byValue);
  const shown = compact ? sorted.filter((n) => !emptyChild(n)) : sorted;
  const hidden = sorted.length - shown.length;
  return (
    <ul className="tt-sub">
      {shown.map((n) => (
        <li key={keyOf(n)}>
          <span>{n.label}</span>
          <span>{fv(n.value, n.status)}</span>
          <span>{formatShare(n.share_pct)}</span>
          {n.share_pct !== null && n.share_pct !== undefined ? (
            <span className="tt-sub-bar" aria-hidden="true">
              <span style={{ width: `${clamp(n.share_pct)}%`, background: color }} />
            </span>
          ) : null}
        </li>
      ))}
      {hidden ? <li className="tt-sub-rest">{t("emptyChildren", { count: hidden })}</li> : null}
    </ul>
  );
}

function Categories({ nodes, compact = false }: { nodes: DetailNode[]; compact?: boolean }) {
  const fv = useContext(ValueFormat);
  const sorted = [...nodes].sort(byValue);
  const firstPair = sorted.map((n) => sexPair(childrenOf(n))).find(Boolean) ?? null;
  return (
    <>
      <div className="tt-stack" aria-hidden="true">
        {sorted.map((n, i) => (
          <span key={keyOf(n)} style={{ width: `${clamp(n.share_pct)}%`, background: SERIES[i % SERIES.length] }} />
        ))}
      </div>
      {firstPair ? (
        <div className="tt-legend" aria-hidden="true">
          <span>
            <Figure sex="m" size={14} color="var(--odbr-text-muted)" />
            <span className="tt-swatch" />
            {firstPair[0].label}
          </span>
          <span>
            <Figure sex="f" size={14} color="var(--odbr-text-muted)" />
            <span className="tt-swatch light" />
            {firstPair[1].label}
          </span>
        </div>
      ) : null}
      <ul className="tt-list">
        {sorted.map((n, i) => {
          const color = SERIES[i % SERIES.length] as string;
          const kids = childrenOf(n);
          const pair = sexPair(kids);
          return (
            <li key={keyOf(n)} className="tt-item">
              <div className="tt-row">
                <span className="tt-dot" style={{ background: color }} aria-hidden="true" />
                <span className="tt-label">
                  <CategoryIcon category={n.category_key} />
                  {n.label}
                </span>
                <span className="tt-value">{fv(n.value, n.status)}</span>
                <span className="tt-share">{formatShare(n.share_pct)}</span>
              </div>
              <div className="tt-bar" aria-hidden="true">
                <span style={{ width: `${clamp(n.share_pct)}%`, background: color }} />
              </div>
              {pair ? <PairLine pair={pair} color={color} /> : kids.length ? <SubList nodes={kids} color={color} compact={compact} /> : null}
            </li>
          );
        })}
      </ul>
    </>
  );
}

/** Filhos idênticos (mesmos rótulos, mesma ordem) em todas as categorias? */
export function sharedChildren(nodes: readonly DetailNode[]): string[] | null {
  if (nodes.length < 2) return null;
  const first = childrenOf(nodes[0] as DetailNode).map((c) => c.label);
  if (first.length < 2) return null;
  const same = nodes.every((n) => {
    const labels = childrenOf(n).map((c) => c.label);
    return labels.length === first.length && labels.every((l, i) => l === first[i]);
  });
  return same ? first : null;
}

export type TooltipMode = "normal" | "columns" | "matrix" | "grouped";

/** Linhas do tooltip: cada categoria e os filhos dela. */
export function tooltipRows(kids: readonly DetailNode[]): number {
  return kids.reduce((n, k) => n + 1 + childrenOf(k).length, 0);
}

/** Filho sem valor positivo (zero, "..." ou ausente): na forma agrupada, vira uma linha só. */
export const emptyChild = (n: DetailNode) => n.value === null || n.value === undefined || n.value === 0;

/** Linhas da forma agrupada: categoria, filhos com valor e uma linha de resumo dos vazios. */
export function groupedRows(kids: readonly DetailNode[]): number {
  return kids.reduce((n, k) => {
    const sub = childrenOf(k);
    const empty = sub.filter(emptyChild).length;
    return n + 1 + sub.length - empty + (empty ? 1 : 0);
  }, 0);
}

/** Colunas e largura da forma agrupada, dentro da janela. */
export function groupedLayout(kids: readonly DetailNode[], vw: number): { columns: number; width: number } {
  const fit = Math.max(1, Math.floor((vw - 2 * EDGE - 36) / GROUPED_COL));
  const columns = Math.max(1, Math.min(3, fit, Math.ceil(groupedRows(kids) / GROUPED_ROWS)));
  return { columns, width: Math.min(columns * GROUPED_COL + 36, vw - 2 * EDGE) };
}

/** Escolhe a forma do tooltip pelos dados (ver comentário no topo). */
export function tooltipMode(kids: readonly DetailNode[]): TooltipMode {
  if (sexPair(kids)) return "normal";
  const shared = sharedChildren(kids);
  if (shared && !sexPair(childrenOf(kids[0] as DetailNode)) && kids.length * shared.length > MATRIX_MIN && kids.length <= MATRIX_MAX_COLS)
    return "matrix";
  if (kids.length > COLUMNS_MIN && kids.every((n) => childrenOf(n).length === 0)) return "columns";
  if (!shared && kids.some((n) => childrenOf(n).length > 0 && !sexPair(childrenOf(n))) && tooltipRows(kids) > GROUPED_MIN)
    return "grouped";
  return "normal";
}

/** "2.1.1 Alimentação" → ["2.1.1", "Alimentação"]; sem código → [null, rótulo]. */
function splitCode(label: string): [string | null, string] {
  const m = /^(\d+(?:\.\d+)+)\s+(.+)$/.exec(label);
  return m ? [m[1] as string, m[2] as string] : [null, label];
}

/** Largura do tooltip na forma matriz: rótulo da linha + uma coluna por categoria. */
export function matrixWidth(columns: number, vw: number): { width: number; side: boolean } {
  const table = 176 + columns * 62;
  const side = 260 + 24 + table + 36;
  if (side <= vw - 2 * EDGE) return { width: side, side: true };
  return { width: Math.min(Math.max(table + 36, 420), vw - 2 * EDGE), side: false };
}

function Matrix({ nodes, side, sharesNote }: { nodes: DetailNode[]; side: boolean; sharesNote: string }) {
  const fv = useContext(ValueFormat);
  const t = useTranslations("dashboard");
  const baseLabel = (value: number) => t("groupBase", { value: fv(value) });
  const sorted = [...nodes].sort(byValue);
  const labels = sharedChildren(sorted) ?? [];
  const withShare = sorted.some((n) => n.share_pct !== null);
  const max = Math.max(...sorted.map((n) => n.value ?? 0), 0);
  const barOf = (n: DetailNode) => (withShare ? clamp(n.share_pct) : max > 0 ? ((n.value ?? 0) / max) * 100 : 0);
  return (
    <div className={side ? "tt-matrix side" : "tt-matrix"}>
      <ol className={withShare ? "tt-summary has-shares" : "tt-summary"}>
        {sorted.map((n, i) => {
          const color = SERIES[i % SERIES.length] as string;
          return (
            <li key={keyOf(n)}>
              <span className="tt-num" style={{ borderColor: color }} aria-hidden="true">
                {i + 1}
              </span>
              <span className="tt-label">
                  <CategoryIcon category={n.category_key} />
                  {n.label}
                </span>
              <span className="tt-value">{fv(n.value, n.status)}</span>
              {withShare ? <span className="tt-share">{formatShare(n.share_pct)}</span> : null}
              <span className="tt-bar" aria-hidden="true">
                <span style={{ width: `${barOf(n)}%`, background: color }} />
              </span>
            </li>
          );
        })}
        {!withShare ? <li className="tt-caption">{sharesNote}</li> : null}
      </ol>
      <table className="tt-grid">
        <thead>
          <tr>
            <th scope="col">
              <span className="sr-only">Item</span>
            </th>
            {sorted.map((n, i) => (
              <th key={keyOf(n)} scope="col">
                <span className="tt-num" style={{ borderColor: SERIES[i % SERIES.length] }} aria-hidden="true">
                  {i + 1}
                </span>
                <span className="sr-only">{n.label}</span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {labels.map((label, r) => {
            const cells = sorted.map((n) => childrenOf(n)[r] as DetailNode);
            const rowMax = Math.max(...cells.map((c) => c.value ?? -Infinity));
            const [code, name] = splitCode(label);
            return (
              <tr key={label}>
                <th scope="row">
                  {code ? <span className="tt-code">{code}</span> : null}
                  {name}
                </th>
                {cells.map((c, i) => {
                  const heat = rowMax > 0 && c.value !== null ? Math.round((c.value / rowMax) * 100) : 0;
                  return (
                    <td
                      key={keyOf(sorted[i] as DetailNode)}
                      className={c.value !== null && c.value === rowMax ? "max" : undefined}
                      style={{ ["--heat" as string]: `${heat}%` }}
                      title={sorted[i]?.children_share_base_value != null ?
                        baseLabel(sorted[i]!.children_share_base_value!) : undefined}
                    >
                      {fv(c.value, c.status)}
                      {c.share_pct !== null && c.share_pct !== undefined ? (
                        <span className="tt-grid-share">({formatShare(c.share_pct)})</span>
                      ) : null}
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Columns({ nodes }: { nodes: DetailNode[] }) {
  const fv = useContext(ValueFormat);
  const sorted = [...nodes].sort(byValue);
  return (
    <>
      <div className="tt-stack" aria-hidden="true">
        {sorted.map((n, i) => (
          <span key={keyOf(n)} style={{ width: `${clamp(n.share_pct)}%`, background: SERIES[i % SERIES.length] }} />
        ))}
      </div>
      <ul className="tt-columns">
        {sorted.map((n, i) => (
          <li key={keyOf(n)} className="tt-row">
            <span className="tt-dot" style={{ background: SERIES[i % SERIES.length] }} aria-hidden="true" />
            <span className="tt-label">
                  <CategoryIcon category={n.category_key} />
                  {n.label}
                </span>
            <span className="tt-value">{fv(n.value, n.status)}</span>
            <span className="tt-share">{formatShare(n.share_pct)}</span>
          </li>
        ))}
      </ul>
    </>
  );
}

function SexOnly({ nodes, note }: { nodes: DetailNode[]; note: string }) {
  const fv = useContext(ValueFormat);
  const m = nodes.find((n) => sexOf(n) === "m");
  const f = nodes.find((n) => sexOf(n) === "f");
  const unknown = nodes.find((n) => sexOf(n) === null);
  const pair = m && f ? [m, f] : null;
  // Seleção parcial não autoriza completar categorias ou percentuais por diferença.
  const complete = nodes.every((n) => n.value !== null && n.share_pct != null);
  const binary = !!pair && !unknown;
  const known = binary ? m!.share_pct !== null || f!.share_pct !== null
    : complete && Math.abs(nodes.reduce((sum, n) => sum + (n.share_pct ?? 0), 0) - 100) <= 0.05;
  const share = binary ? menShare(m!, f!) : clamp(m?.share_pct);
  const menFigures = Math.round(share / 10);
  const knownFigures = binary ? 10 : Math.round((clamp(m?.share_pct) + clamp(f?.share_pct)) / 10);
  const cards = pair ? [m!, f!] : nodes;
  const colorOf = (n: DetailNode) => sexOf(n) === "m" ? MEN : sexOf(n) === "f" ? WOMEN : "var(--odbr-text-muted)";
  return (
    <>
      {known ? (
        <>
          <div className="tt-figures" role="img" aria-label={nodes.map((n) => `${n.label} ${shareOrValue(n)}`).join(", ")}>
            {Array.from({ length: 10 }, (_, i) =>
              i < menFigures ? <Figure key={i} sex="m" size={26} color={MEN} /> : i < knownFigures ? <Figure key={i} sex="f" size={26} color={WOMEN} /> : <span key={i} style={{ color: "var(--odbr-text-muted)" }}><FaIcon icon={FA.pessoa} size={26} /></span>,
            )}
          </div>
          <div className="tt-split" aria-hidden="true">
            {binary ? <><span style={{ width: `${share}%`, background: MEN }} /><span style={{ background: WOMEN }} /></> : nodes.map((n) => <span key={keyOf(n)} style={{ width: `${clamp(n.share_pct)}%`, background: colorOf(n) }} />)}
          </div>
        </>
      ) : null}
      <div className="tt-sexes">
        {cards.map((n, i) => <div key={keyOf(n)} className={i === 1 ? "end" : undefined}>
          <span className="tt-sex-label"><span className="tt-dot" style={{ background: colorOf(n) }} aria-hidden="true" />{n.label}</span>
          <span className="tt-sex-share" style={{ color: colorOf(n) }}>{shareOrValue(n)}</span>
          <span className="tt-sex-value">{fv(n.value, n.status)}</span>
        </div>)}
      </div>
      {pair && unknown ? <SubList nodes={[unknown]} color="var(--odbr-text-muted)" /> : null}
      {known ? <p className="tt-caption">{note}</p> : null}
    </>
  );
}

/** Linhas publicadas do segundo eixo; o terceiro eixo ocupa subcolunas por sexo. */
function sexCrossColumns(nodes: DetailNode[]): { key: string; label: string }[] {
  const columns = new Map<string, string>();
  for (const n of nodes) for (const child of childrenOf(n)) for (const leaf of childrenOf(child)) columns.set(keyOf(leaf), leaf.label);
  return [...columns].map(([key, label]) => ({ key, label }));
}

function SexCross({ nodes, totalLabel }: { nodes: DetailNode[]; totalLabel: string }) {
  const fv = useContext(ValueFormat);
  const rows = new Map<string, string>();
  for (const n of nodes) for (const child of childrenOf(n)) rows.set(keyOf(child), child.label);
  const columns = [{ key: "", label: totalLabel }, ...sexCrossColumns(nodes)];
  return <table className="tt-grid tt-sex-grid">
    <thead><tr><th scope="col" />{nodes.map((n) => <th key={keyOf(n)} scope="colgroup" colSpan={columns.length}>{n.label}</th>)}</tr>
      {columns.length > 1 ? <tr><th scope="col" />{nodes.flatMap((n) => columns.map((col) => <th scope="col" key={`${keyOf(n)}/${col.key}`}>{col.label}</th>))}</tr> : null}
    </thead>
    <tbody>{[...rows].map(([key, label]) => <tr key={key}><th scope="row">{label}</th>{nodes.flatMap((n) => {
      const child = childrenOf(n).find((c) => keyOf(c) === key);
      return columns.map((col) => {
        const cell = col.key ? child?.children?.find((c) => keyOf(c) === col.key) : child;
        return <td key={`${keyOf(n)}/${col.key}`} data-detail-key={[keyOf(n), key, col.key].filter(Boolean).join("/")}>{fv(cell?.value, cell?.status ?? "absent")}{cell?.share_pct != null ? <span className="tt-grid-share">({formatShare(cell.share_pct)})</span> : null}</td>;
      });
    })}</tr>)}</tbody>
  </table>;
}

export function DetailTooltip({ valueDisplay = null, name, detail, loading, error = false, x, y }: Props) {
  const t = useTranslations("dashboard");
  const fv = useMemo<ValueFormatter>(
    () => (valueDisplay ? (v, status = "valid") => formatScaled(v, status, valueDisplay) : formatPublished),
    [valueDisplay],
  );
  const vw = typeof window !== "undefined" ? window.innerWidth : 1280;
  const vh = typeof window !== "undefined" ? window.innerHeight : 800;
  const root = detail?.root ?? null;
  const kids = root ? childrenOf(root) : [];
  const onlySex = sexBreakdown(kids);
  const mode = tooltipMode(kids);
  const sexColumns = onlySex?.some((n) => childrenOf(n).length) ? onlySex.length * (1 + sexCrossColumns(onlySex).length) : 0;
  const wide = sexColumns ? matrixWidth(sexColumns, vw) : !onlySex && mode === "matrix" ? matrixWidth(kids.length, vw) : null;
  const crossFits = 176 + sexColumns * 62 + 36 <= vw - 2 * EDGE;
  const grouped = mode === "grouped" ? groupedLayout(kids, vw) : null;
  const width = wide
    ? wide.width
    : grouped
      ? grouped.width
      : mode === "columns"
        ? Math.min(WIDE_COLUMNS, vw - 2 * EDGE)
        : WIDTH;

  // Posição inicial (antes de medir): 16 px à direita do ponteiro, ou à esquerda perto da borda.
  const left = Math.max(EDGE, Math.min(x + 16 + width > vw - EDGE ? x - 16 - width : x + 16, vw - width - EDGE));
  const style = { left, top: y > vh * 0.55 ? Math.max(EDGE, y - 12 - 300) : y + 12, width };

  // Depois de desenhar, mede a caixa real e mantém o tooltip inteiro na janela:
  // abre para cima na metade de baixo da tela e nunca passa das bordas.
  const box = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const h = el.offsetHeight;
    const w = el.offsetWidth;
    const wanted = y > vh * 0.55 ? y - 12 - h : y + 12;
    el.style.top = `${Math.max(8, Math.min(wanted, vh - h - 8))}px`;
    const lx = x + 16 + w > vw - EDGE ? x - 16 - w : x + 16;
    el.style.left = `${Math.max(EDGE, Math.min(lx, vw - w - EDGE))}px`;
  });

  return (
    <div
      ref={box}
      className={mode === "normal" ? "tooltip" : `tooltip ${mode}`}
      role="tooltip"
      style={grouped ? { ...style, ["--tt-cols" as string]: grouped.columns } : style}
    >
      <div className="tt-stripe" aria-hidden="true">
        <span />
        <span />
        <span />
      </div>
      <div className="tt-body">
        <div className="tt-head">
          <span className="tt-name">{name}</span>
          {detail ? <span className="tt-period">{formatPeriod(detail.period)}</span> : null}
        </div>
        {error && !detail ? <p role="alert">{t("error")}</p> : null}
        {loading && !detail ? (
          <div className="tt-loading" aria-busy="true">
            <span className="skeleton" />
            <span className="skeleton short" />
            <span className="muted small">{t("loading")}</span>
          </div>
        ) : null}
        {detail && root ? (
          <ValueFormat.Provider value={fv}>
            <div className="tt-total">
              <span className="tt-total-value">{fv(root.value, root.status)}</span>
              <span className="tt-unit">
                {valueDisplay ? nounAfter(fv(root.value, root.status), valueDisplay) : unitSuffix(detail.unit)}
              </span>
              {root.share_pct !== null && root.share_pct !== undefined ? (
                <span className="tt-total-share">({formatShare(root.share_pct)})</span>
              ) : null}
            </div>
            {(root.children_share_basis === "displayed_sum" || root.children_share_basis === "published_group") && root.children_share_base_value != null && root.children_share_base_value > 0 ? (
              <p className="tt-composition-base">
                {t(root.children_share_basis === "published_group" ? "groupBase" : "compositionBase", { value: fv(root.children_share_base_value) })} ({formatShare(100)})
              </p>
            ) : null}
            {onlySex ? (
              <div className={sexColumns && wide?.side ? "tt-matrix side" : "tt-matrix"}>
                <div className="tt-matrix"><SexOnly nodes={onlySex} note={t("figureNote")} /></div>
                {sexColumns ? crossFits ? <SexCross nodes={onlySex} totalLabel={root.label} /> : <p className="tt-caption">{t("crossDetailsTable")}</p> : null}
              </div>
            ) : mode === "matrix" ? (
              <Matrix nodes={kids} side={wide?.side ?? false} sharesNote={t("relativeNote")} />
            ) : mode === "columns" ? (
              <Columns nodes={kids} />
            ) : kids.length ? (
              <Categories nodes={kids} compact={mode === "grouped"} />
            ) : null}
            <p className="tt-note">
              {valueDisplay && isConverted(root.value, valueDisplay)
                ? t("abbreviatedNote", { unit: detail.unit.toLowerCase() })
                : unitSuffix(detail.unit)}
              {hasShare(root) ? ` · ${t("derivedNote")}` : ""}
              {hasComposition(root) ? ` · ${t("compositionNote")}` : ""}
              {hasGroupBase(root) ? ` · ${t("groupBaseNote")}` : ""}
            </p>
          </ValueFormat.Provider>
        ) : null}
      </div>
    </div>
  );
}

/** Ícone de agropecuária da categoria (grupos de lavoura, produtos do LSPA), se houver. */
function CategoryIcon({ category }: { category: string | null | undefined }) {
  const name = categoryIcon(category);
  return name ? <AgroIcon name={name} size={16} /> : null;
}
