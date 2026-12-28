"use client";

import { extent } from "d3-array";
import { scaleLinear, scalePoint } from "d3-scale";
import { area, line } from "d3-shape";
import { useTranslations } from "next-intl";
import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";

import { axisScale, axisTitle, formatPublished, formatScaled, unitDisplay } from "@/lib/displayUnits";
import { formatShare, unitShort, unitSuffix } from "@/lib/format";
import {
  formatPeriod,
  GROUPED,
  groupedAxis,
  labelWidth,
  partsFit,
  slotWidth,
  parsePeriods,
  timeTicks,
  typicalStep,
  type GroupedAxis,
  type ParsedPeriod,
  type Tick,
} from "@/lib/period";
import { CHART, SERIES } from "@/lib/theme";
import type { Series } from "@/lib/types";

const M = { top: 12, right: 18, bottom: 28 };
const TIP_GAP = 12;
const TIP_PAD = 4;
const TIP_MAX_ROWS = 8;
const PAD_X = 12;

type Point = { period: string; value: number | null; status?: string; source_table_id?: string | null };
type XY = { x: number; y: number };

// Evolução temporal (Design System ODBr, seção 9 · Séries).
// - Eixo X de TEMPO (lib/period): períodos ausentes deixam vão proporcional e são
//   ligados por traço pontilhado; rótulos em passos redondos que cabem na largura,
//   com o primeiro e o último período sempre visíveis e ancorados por dentro.
//   Códigos não reconhecidos → eixo ordinal com a mesma regra de rótulos.
// - Ausência de valor (sigilo, "…") interrompe a linha, sem pontilhado.
// - Tooltip HTML dentro de .series-plot: segue o período mais próximo do ponteiro,
//   abre à direita do ponto e vira para a esquerda/para baixo quando não cabe; nunca
//   sai do quadro (mede a própria caixa antes de pintar). Guia vertical tracejada.
// - Teclado: foco no gráfico, ← → percorrem os períodos, Home/End, Esc fecha.
// - Desenhado no tamanho real do contêiner (o texto não encolhe com o cartão).
// Fase de uma série unificada (ADR-0052): a tabela que publica um trecho de períodos.
type Phase = { table_id: string; regime: string };

export function SeriesChart({
  data,
  additive = false,
  phases = [],
  yearDividers = false,
}: {
  data: Series;
  additive?: boolean;
  phases?: Phase[];
  /** DS 2.26: série mensal de vários anos ganha uma linha pontilhada tênue entre os anos. */
  yearDividers?: boolean;
}) {
  const regimeOf = (table: string) => phases.find((f) => f.table_id === table)?.regime;
  const t = useTranslations("dashboard");
  const box = useRef<HTMLDivElement>(null);
  const tip = useRef<HTMLDivElement>(null);
  const [{ W, H }, setSize] = useState({ W: 560, H: 260 });
  const [active, setActive] = useState<number | null>(null);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => {
      if (!entry) return;
      const { width, height } = entry.contentRect;
      if (width > 0 && height > 0) setSize({ W: width, H: height });
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  // Com "Detalhar por", o gráfico mostra só as combinações mais detalhadas. O Total (e,
  // com duas dimensões, os subtotais) sai das linhas, da legenda e da escala do eixo Y:
  // é muito maior que as categorias e achata as linhas. O Total continua no tooltip, e
  // todos continuam na tabela.
  const deepest = Math.max(0, ...data.series.map((s) => s.depth ?? 0));
  const total = deepest > 0 ? (data.series.find((s) => (s.depth ?? 0) === 0) ?? null) : null;
  const plotted = deepest > 0 ? data.series.filter((s) => (s.depth ?? 0) === deepest) : data.series;
  const single = plotted.length === 1;

  const raws = [...new Set(data.series.flatMap((s) => s.points.map((p) => p.period)))];
  const parsed = parsePeriods(raws);
  const periods: string[] = parsed ? parsed.map((p) => p.raw) : [...raws].sort();
  const byRaw = new Map<string, ParsedPeriod>(parsed?.map((p) => [p.raw, p]) ?? []);
  const label = (raw: string) => {
    const p = byRaw.get(raw);
    return p ? formatPeriod(p) : raw;
  };

  // Trimestres e semestres: eixo em duas linhas (parte do ano em cima, ano embaixo).
  // Sem espaço para as partes, uma linha só com os anos e as divisórias.
  const grouped = Boolean(parsed?.length && GROUPED.includes((parsed[0] as ParsedPeriod).granularity));
  const withParts =
    grouped &&
    partsFit(slotWidth(parsed ?? [], W - 64 - M.right - 2 * PAD_X), (parsed?.[0] as ParsedPeriod).granularity);
  const bottom = withParts ? M.bottom + 18 : M.bottom;

  const values = plotted.flatMap((s) => s.points.map((p) => p.value)).filter((v): v is number => v !== null);
  const [lo, hi] = extent(values);
  // ADR-0047, D4: com a escala da unidade, o eixo usa uma escala única, anunciada no título
  // ("Pessoas (milhões)"), e as mesmas casas em todas as marcas. Percentual não tem escala.
  const ud = unitShort(data.unit) === "%" ? null : unitDisplay(data.unit);
  const top = ud ? M.top + 18 : M.top;
  // `.nice(5)` com `ticks(5)`: a última marca cobre o maior valor (crítica de UX A2-F9).
  const y = scaleLinear()
    .domain([Math.min(0, lo ?? 0), hi ?? 1])
    .nice(5)
    .range([H - bottom, top]);
  const yTicks = y.ticks(5);
  const yAxis = ud ? axisScale(yTicks.map((v) => v * ud.factor)) : null;
  const yLabel = (v: number) => (ud && yAxis ? yAxis.format(v * ud.factor) : formatPublished(v));
  const showValue = (v: number | null | undefined, status?: string) => (ud ? formatScaled(v, status ?? "valid", ud) : formatPublished(v, status));
  // Margem esquerda pelo maior rótulo do eixo Y (milhões e decimais não cortam).
  const left = Math.max(40, ...yTicks.map((v) => labelWidth(yLabel(v)) + 14));
  const x0 = left + PAD_X;
  const x1 = W - M.right - PAD_X;

  let xOf: (raw: string) => number;
  let tickX: (tk: Tick) => number;
  let ticks: Tick[];
  let axis: GroupedAxis | null = null;
  if (parsed && parsed.length) {
    const first = parsed[0] as ParsedPeriod;
    const last = parsed[parsed.length - 1] as ParsedPeriod;
    const xt = scaleLinear()
      .domain(first.t === last.t ? [first.t - 1, first.t + 1] : [first.t, last.t])
      .range([x0, x1]);
    xOf = (raw) => xt(byRaw.get(raw)?.t ?? first.t);
    // Ticks internos podem cair em períodos sem dado (ex.: 2010): posição pelo tempo.
    tickX = (tk) => xt(tk.t);
    ticks = timeTicks(parsed, x1 - x0, (v) => xt(v), 16, { start: x0 - 2, end: W - x1 - 2 }).ticks;
    if (first.t === last.t) ticks = ticks.map((tk) => ({ ...tk, anchor: "middle" }));
    if (grouped) {
      axis = groupedAxis(parsed, x0, x1, (v) => xt(v), 8, withParts);
      ticks = [];
    }
  } else {
    const xp = scalePoint<string>().domain(periods).range([x0, x1]).padding(periods.length === 1 ? 0.5 : 0);
    xOf = (raw) => xp(raw) ?? x0;
    tickX = (tk) => xOf(tk.label);
    const widest = Math.max(...periods.map((p) => labelWidth(p)), 1);
    const room = Math.max(2, Math.floor((x1 - x0) / (widest + 16)));
    const step = Math.max(1, Math.ceil((periods.length - 1) / (room - 1)));
    const lastIndex = periods.length - 1;
    ticks = periods
      .map((p, i) => ({ p, i }))
      .filter(({ i }) => i === 0 || i === lastIndex || (i % step === 0 && lastIndex - i >= step / 2))
      .map(({ p, i }) => ({
        unit: i,
        t: i,
        label: p,
        anchor: periods.length === 1 ? "middle" : i === 0 ? "start" : i === lastIndex ? "end" : "middle",
      }));
  }

  // Vãos: períodos não publicados entre dois pontos válidos → pontilhado.
  const step = parsed ? typicalStep(parsed) : 1;
  const isGap = (a: string, b: string) => {
    const pa = byRaw.get(a);
    const pb = byRaw.get(b);
    return !!pa && !!pb && pb.unit - pa.unit > step * 1.5;
  };
  const sorted = (pts: readonly Point[]) => [...pts].sort((a, b) => periods.indexOf(a.period) - periods.indexOf(b.period));
  const runs = (pts: readonly Point[]) => {
    const solid: Point[][] = [];
    const dashed: [Point, Point][] = [];
    let run: Point[] = [];
    let prev: Point | null = null;
    for (const p of sorted(pts)) {
      if (p.value === null) {
        if (run.length) solid.push(run);
        run = [];
        prev = null;
        continue;
      }
      if (prev && isGap(prev.period, p.period)) {
        dashed.push([prev, p]);
        if (run.length) solid.push(run);
        run = [];
      }
      run.push(p);
      prev = p;
    }
    if (run.length) solid.push(run);
    return { solid, dashed };
  };

  // A área só se interrompe em ausência de valor; atravessa os vãos (sob o pontilhado).
  const areaRuns = (pts: readonly Point[]) => {
    const out: Point[][] = [];
    let run: Point[] = [];
    for (const p of sorted(pts)) {
      if (p.value === null) {
        if (run.length) out.push(run);
        run = [];
      } else run.push(p);
    }
    if (run.length) out.push(run);
    return out;
  };
  const draw = line<Point>()
    .x((p) => xOf(p.period))
    .y((p) => y(p.value ?? 0));
  const base = y(Math.max(0, y.domain()[0] ?? 0));
  const fill = area<Point>()
    .x((p) => xOf(p.period))
    .y0(base)
    .y1((p) => y(p.value ?? 0));
  const color = (i: number) => SERIES[i % SERIES.length] as string;
  const hasGaps = plotted.some((s) => runs(s.points).dashed.length > 0);
  // Séries compostas de fontes distintas (ADR-0022): onde a tabela de origem muda.
  const sources = new Set(
    data.series.flatMap((s) => s.points.map((p) => p.source_table_id).filter((x): x is string => Boolean(x))),
  );
  const sourceChanges = (() => {
    if (sources.size < 2) return [] as number[];
    const xsAt = new Set<number>();
    for (const s of plotted) {
      let prev: Point | null = null;
      for (const p of sorted(s.points)) {
        if (p.value === null) continue;
        if (prev && prev.source_table_id && p.source_table_id && prev.source_table_id !== p.source_table_id) {
          xsAt.add((xOf(prev.period) + xOf(p.period)) / 2);
        }
        prev = p;
      }
    }
    return [...xsAt];
  })();

  // Divisórias de ano: no meio do caminho entre dezembro e janeiro (só desenho).
  const yearBounds = yearDividers
    ? periods.slice(1).flatMap((p, i) => {
        const prev = periods[i] as string;
        return prev.slice(0, 4) !== p.slice(0, 4) ? [(xOf(prev) + xOf(p)) / 2] : [];
      })
    : [];

  // Hover: período mais próximo do ponteiro (no eixo de tempo, não no índice).
  const xs = periods.map((p) => xOf(p));
  const nearest = (px: number) => {
    let best = 0;
    for (let i = 1; i < xs.length; i++) if (Math.abs((xs[i] as number) - px) < Math.abs((xs[best] as number) - px)) best = i;
    return best;
  };
  const onMove = (e: PointerEvent<SVGRectElement>) => {
    const rect = e.currentTarget.ownerSVGElement?.getBoundingClientRect();
    if (!rect || !periods.length) return;
    setActive(nearest(e.clientX - rect.left));
  };
  const onKey = (e: KeyboardEvent<SVGSVGElement>) => {
    if (!periods.length) return;
    const lastIndex = periods.length - 1;
    const cur = active ?? lastIndex;
    const next =
      e.key === "ArrowLeft" ? Math.max(0, cur - 1)
      : e.key === "ArrowRight" ? Math.min(lastIndex, cur + 1)
      : e.key === "Home" ? 0
      : e.key === "End" ? lastIndex
      : null;
    if (e.key === "Escape") setActive(null);
    if (next === null) return;
    e.preventDefault();
    setActive(next);
  };

  const period = active === null ? null : (periods[active] ?? null);
  const rows =
    period === null
      ? []
      : [
          ...(total ? [{ series: total, color: null }] : []),
          ...plotted.map((s, i) => ({ series: s, color: color(i) as string | null })),
        ].map(({ series: s, color: c }) => {
          const p = s.points.find((pt) => pt.period === period);
          return {
            key: s.key,
            label: s.label,
            color: c,
            value: p?.value ?? null,
            status: p?.status ?? "absent",
            source: p?.source_table_id ?? null,
            share: p?.share_pct,
            shareBase: p?.share_base_value,
          };
        });
  const anchor: XY | null =
    period === null
      ? null
      : {
          x: xOf(period),
          y: Math.min(...rows.filter((r) => r.color !== null && r.value !== null).map((r) => y(r.value as number)), H - bottom),
        };

  // Posiciona o tooltip depois de medir: direita do ponto → esquerda; acima → abaixo;
  // sempre dentro do quadro (TIP_PAD).
  useLayoutEffect(() => {
    const el = tip.current;
    if (!el || !anchor) return;
    const w = el.offsetWidth;
    const h = el.offsetHeight;
    let lx = anchor.x + TIP_GAP;
    if (lx + w > W - TIP_PAD) lx = anchor.x - TIP_GAP - w;
    lx = Math.max(TIP_PAD, Math.min(lx, W - w - TIP_PAD));
    let ty = anchor.y - h - TIP_GAP;
    if (ty < TIP_PAD) ty = anchor.y + TIP_GAP;
    ty = Math.max(TIP_PAD, Math.min(ty, H - h - TIP_PAD));
    el.style.left = `${lx}px`;
    el.style.top = `${ty}px`;
    el.style.visibility = "visible";
  });

  const unit = ud ? ud.plural : unitSuffix(data.unit);
  // A API usa a mesma hierarquia e base dos tooltips do mapa. Respostas antigas
  // conservam o cálculo anterior para indicadores aditivos.
  const totalValue = rows.find((r) => r.color === null)?.value ?? null;
  const shareOf = (r: (typeof rows)[number]) =>
    r.share !== undefined ? r.share :
    additive && r.color !== null && totalValue && r.value !== null && unitShort(data.unit) !== "%"
      ? (r.value / totalValue) * 100
      : null;
  const composition = data.share_methods?.includes("displayed_sum") ?? false;
  const groupBase = data.share_methods?.includes("published_group") ?? false;
  const comparisonBase = composition || groupBase ? rows.find((r) => r.color === null)?.shareBase : null;
  // Reserva as linhas do método e da base, mantendo a caixa dentro do gráfico.
  const reserved = 64 + (comparisonBase != null ? 32 : 0) + (sources.size > 1 ? 16 : 0);
  const rowLimit = composition || groupBase ? Math.max(1, Math.min(TIP_MAX_ROWS, Math.floor((H - reserved) / 22))) : TIP_MAX_ROWS;
  const shown = rows.slice(0, rowLimit);
  const hidden = rows.length - shown.length;
  const summary = period === null ? "" : `${label(period)}: ${rows.map((r) => `${r.label} ${formatPublished(r.value, r.status)}`).join("; ")}`;

  return (
    <figure className="series-figure">
      <div ref={box} className="series-plot">
        <svg
          viewBox={`0 0 ${W} ${H}`}
          width={W}
          height={H}
          role="img"
          aria-label={`${t("seriesTitle")}: ${data.geography.name}. ${t("seriesKeys")}`}
          tabIndex={0}
          onKeyDown={onKey}
          onBlur={() => setActive(null)}
        >
          {yTicks.map((tick) => (
            <g key={tick}>
              <line x1={left} x2={W - M.right} y1={y(tick)} y2={y(tick)} style={{ stroke: tick === 0 ? CHART.axis : CHART.grid }} />
              <text
                x={left - 8}
                y={y(tick)}
                textAnchor="end"
                dominantBaseline="middle"
                fontSize="12"
                fontWeight="700"
                style={{ fill: CHART.label }}
              >
                {yLabel(tick)}
              </text>
            </g>
          ))}
          {ud && yAxis ? (
            <text x={left} y={M.top} dominantBaseline="middle" fontSize="12" fontWeight="800" style={{ fill: CHART.label }}>
              {axisTitle(ud, yAxis)}
            </text>
          ) : null}
          {axis ? (
            <g className="series-axis-grouped" aria-hidden="true">
              {axis.parts.map((pt) => (
                <g key={`p-${pt.x}`}>
                  <line x1={pt.x} x2={pt.x} y1={H - bottom} y2={H - bottom + 4} style={{ stroke: CHART.axis }} />
                  <text x={pt.x} y={H - bottom + 16} textAnchor="middle" fontSize="12" fontWeight="700" style={{ fill: CHART.label }}>
                    {pt.label}
                  </text>
                </g>
              ))}
              {axis.bounds.map((bx) => (
                <line key={`b-${bx}`} x1={bx} x2={bx} y1={H - bottom} y2={H - 4} style={{ stroke: CHART.grid }} />
              ))}
              {axis.years.map((yr) =>
                yr.label ? (
                  <text key={`y-${yr.label}`} x={yr.x} y={H - 8} textAnchor="middle" fontSize="12" fontWeight="800" style={{ fill: CHART.label }}>
                    {yr.label}
                  </text>
                ) : null,
              )}
            </g>
          ) : null}
          {ticks.map((tk) => {
            const tx = tickX(tk);
            return (
              <g key={`${tk.unit}-${tk.label}`} className="series-tick">
                <line x1={tx} x2={tx} y1={H - bottom} y2={H - bottom + 4} style={{ stroke: CHART.axis }} />
                <text x={tx} y={H - 8} textAnchor={tk.anchor} fontSize="12" fontWeight="700" style={{ fill: CHART.label }}>
                  {tk.label}
                </text>
              </g>
            );
          })}
          {single && plotted[0]
            ? areaRuns(plotted[0].points).map((run) => (
                <path
                  key={`area-${run[0]?.period}`}
                  d={fill(run) ?? ""}
                  style={{ fill: color(0), fillOpacity: "var(--odbr-chart-area-opacity)" }}
                />
              ))
            : null}
          {yearBounds.map((x) => (
            <line
              key={`yr-${x}`}
              className="series-year-divider"
              x1={x}
              x2={x}
              y1={top}
              y2={H - bottom}
              strokeDasharray="2 4"
              style={{ stroke: CHART.axis, strokeOpacity: 0.55 }}
            />
          ))}
          {sourceChanges.map((x) => (
            <line
              key={`src-${x}`}
              className="series-source-change"
              x1={x}
              x2={x}
              y1={top}
              y2={H - bottom}
              strokeDasharray="3 3"
              style={{ stroke: CHART.label, strokeWidth: 1.5 }}
            />
          ))}
          {period !== null && anchor ? (
            <line
              className="series-guide"
              x1={anchor.x}
              x2={anchor.x}
              y1={top}
              y2={H - bottom}
              style={{ stroke: CHART.axis }}
              strokeDasharray="3 3"
            />
          ) : null}
          {plotted.map((s, i) => {
            const { solid, dashed } = runs(s.points);
            const width = single ? 2.5 : 2;
            return (
              <g key={s.key}>
                {dashed.map(([a, b]) => (
                  <line
                    key={`gap-${a.period}`}
                    className="series-gap"
                    x1={xOf(a.period)}
                    y1={y(a.value ?? 0)}
                    x2={xOf(b.period)}
                    y2={y(b.value ?? 0)}
                    strokeDasharray="2 4"
                    strokeLinecap="round"
                    style={{ stroke: color(i), strokeWidth: width, strokeOpacity: 0.7 }}
                  />
                ))}
                {solid.map((run) => (
                  <path
                    key={`line-${run[0]?.period}`}
                    d={draw(run) ?? ""}
                    fill="none"
                    strokeLinejoin="round"
                    strokeLinecap="round"
                    style={{ stroke: color(i), strokeWidth: width }}
                  />
                ))}
                {s.points
                  .filter((p) => p.value !== null)
                  .map((p) => {
                    const on = p.period === period;
                    return (
                      <circle
                        key={p.period}
                        cx={xOf(p.period)}
                        cy={y(p.value ?? 0)}
                        r={(single ? 3.5 : 3) + (on ? 1.5 : 0)}
                        style={{ fill: on ? color(i) : CHART.surface, stroke: color(i), strokeWidth: 2 }}
                      />
                    );
                  })}
              </g>
            );
          })}
          <rect
            className="series-hit"
            x={left}
            y={top}
            width={Math.max(0, W - M.right - left)}
            height={Math.max(0, H - bottom - top)}
            fill="transparent"
            onPointerMove={onMove}
            onPointerDown={onMove}
            onPointerLeave={() => setActive(null)}
          />
        </svg>
        {period !== null ? (
          <div ref={tip} className={composition || groupBase ? "series-tip has-share-method" : "series-tip"} role="tooltip" style={{ visibility: "hidden" }}>
            <div className="series-tip-head">{label(period)}</div>
            <ul>
              {shown.map((r) => (
                <li key={r.key} className={r.color === null ? "series-tip-total" : undefined}>
                  <span className="series-tip-dot" style={{ background: r.color ?? "transparent" }} aria-hidden="true" />
                  {data.series.length > 1 ? <span className="series-tip-label">{r.label}</span> : null}
                  <span className="series-tip-value">
                    {showValue(r.value, r.status)}
                    {shareOf(r) !== null ? <span className="share"> ({formatShare(shareOf(r))})</span> : null}
                  </span>
                </li>
              ))}
            </ul>
            {hidden > 0 ? <div className="series-tip-more">{t("seriesMore", { count: hidden })}</div> : null}
            <div className="series-tip-unit">{unit}{composition ? ` · ${t("seriesCompositionNote")}` : groupBase ? ` · ${t("seriesGroupNote")}` : ""}</div>
            {comparisonBase != null ? (
              <div className="series-tip-unit">{t(composition ? "compositionBase" : "groupBase", { value: formatPublished(comparisonBase) })} ({formatShare(100)})</div>
            ) : null}
            {sources.size > 1 && rows.find((r) => r.source)?.source ? (
              <div className="series-tip-unit">
                {regimeOf(rows.find((r) => r.source)?.source ?? "")
                  ? t("seriesPhase", {
                      table: rows.find((r) => r.source)?.source ?? "",
                      regime: regimeOf(rows.find((r) => r.source)?.source ?? "") ?? "",
                    })
                  : t("seriesSource", { table: rows.find((r) => r.source)?.source ?? "" })}
              </div>
            ) : null}
          </div>
        ) : null}
        <span className="sr-only" aria-live="polite">
          {summary}
        </span>
      </div>
      <figcaption className="small">
        <ul className="series-legend">
          {plotted.map((s, i) => (
            <li key={s.key} title={s.full_label && s.full_label !== s.label ? s.full_label : undefined}>
              <span aria-hidden="true" style={{ width: 16, height: 3, borderRadius: 2, background: color(i) }} />
              {s.label}
            </li>
          ))}
          {sourceChanges.length ? (
            <li className="series-legend-gap">
              <svg width="4" height="14" aria-hidden="true">
                <line x1="2" y1="1" x2="2" y2="13" strokeDasharray="3 3" style={{ stroke: CHART.label, strokeWidth: 1.5 }} />
              </svg>
              {phases.length > 1 ? t("phaseChange") : t("sourceChange")}
            </li>
          ) : null}
          {hasGaps ? (
            <li className="series-legend-gap">
              <svg width="16" height="4" aria-hidden="true">
                <line x1="1" y1="2" x2="15" y2="2" strokeDasharray="2 4" strokeLinecap="round" style={{ stroke: CHART.label, strokeWidth: 2 }} />
              </svg>
              {t("gapNote")}
            </li>
          ) : null}
        </ul>
        {periods.length === 1 ? <p className="muted">{t("singlePeriod")}</p> : null}
      </figcaption>
    </figure>
  );
}

