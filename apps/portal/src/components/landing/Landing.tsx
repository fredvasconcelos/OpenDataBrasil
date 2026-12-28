"use client";

// Início (ADR-0049): landing feita a partir do canvas "Landing · primeira versão (interativa)",
// de 05/12/2026. Diferenças deliberadas do canvas:
// - nenhum número de exemplo: o topo mostra as visualizações e as UFs de origem da coleta de
//   acessos (ADR-0027); sem coleta, diz que a contagem ainda não começou. As linhas processadas
//   (ADR-0048) ficam no fluxo de dados do "Como funciona"; o globo não mostra pontos inventados;
// - as contagens do funil vêm da casca do catálogo do release (ADR-0046), não da proposta;
// - fontes, cores, ícones e textos seguem o DS (tokens --odbr-*, Font Awesome, messages/).

import Link from "next/link";
import { useTranslations } from "next-intl";
import { type RefObject, useEffect, useRef, useState } from "react";

import { FaIcon } from "@/components/FaIcon";
import type { CatalogShell, Contador } from "@/lib/catalogLayers";
import { FA, type FaDef } from "@/lib/faIcons";

import { REGION_PATHS } from "./brazilRegions";

export interface LandingProps {
  counts: CatalogShell["counts"] | null;
  contador: Contador | null;
  releaseId: string | null;
  /** Temas principais da casca (ADR-0050); sem eles, o funil usa os temas da carga. */
  mainThemes: number | null;
  /** Acessos ao portal (ADR-0027): total e as UFs de onde vêm. `null` sem coleta. */
  metrics: { views: number; countries: number; since: string | null; origins: { name: string; share: number }[] } | null;
  institutions: { key: string; mark: string; name: string }[];
}

const fmt = (n: number) => n.toLocaleString("pt-BR");
const dateBR = (iso: string | null | undefined) =>
  iso ? new Intl.DateTimeFormat("pt-BR", { dateStyle: "long", timeZone: "America/Sao_Paulo" }).format(new Date(iso)) : "";

function useReducedMotion(): boolean {
  const [reduce, setReduce] = useState(false);
  useEffect(() => {
    const query = window.matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => setReduce(query.matches);
    update();
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  return reduce;
}

/** true a partir da primeira vez que o elemento aparece na tela. */
function useSeen(ref: RefObject<Element | null>, margin = "0px 0px -15% 0px"): boolean {
  const [seen, setSeen] = useState(false);
  useEffect(() => {
    const node = ref.current;
    if (!node || seen) return;
    const observer = new IntersectionObserver((entries) => entries.some((e) => e.isIntersecting) && setSeen(true), { rootMargin: margin });
    observer.observe(node);
    return () => observer.disconnect();
  }, [ref, margin, seen]);
  return seen;
}

/** Fração de 0 a 1 que sobe com suavização enquanto `active`. */
function useProgress(active: boolean, reduce: boolean, duration = 2400): number {
  const [k, setK] = useState(0);
  useEffect(() => {
    if (!active || reduce) return;
    let raf = 0;
    const t0 = performance.now();
    const tick = (t: number) => {
      const x = Math.min(1, (t - t0) / duration);
      setK(1 - Math.pow(1 - x, 3));
      if (x < 1) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [active, reduce, duration]);
  return reduce ? 1 : k;
}

export function Landing(props: LandingProps) {
  const reduce = useReducedMotion();
  return (
    <div className="landing">
      <Hero {...props} reduce={reduce} />
      <Sources institutions={props.institutions} reduce={reduce} />
      <Architecture {...props} reduce={reduce} />
      <Steps />
      <Principles />
      <Community />
      <Help />
    </div>
  );
}

const andList = new Intl.ListFormat("pt-BR", { style: "long", type: "conjunction" });

/**
 * Topo (versão D, aprovada em 06/12/2026): a mensagem do portal e as ações primeiro; logo
 * abaixo, as visualizações do portal e de onde vêm, com o globo ao fundo. Sem a barra
 * "Preparando os dados…", que media a rolagem e não um processo (crítica de UX A1-F2).
 */
function Hero({ metrics, reduce }: LandingProps & { reduce: boolean }) {
  const t = useTranslations("landing.hero");
  const o = useTranslations("landing.opening");
  const k = useProgress(true, reduce, 2600);
  const words = o("title").split(" ");
  const origins = metrics?.origins.slice(0, 3).map((x) => x.name) ?? [];
  return (
    <section className="landing-hero" aria-labelledby="landing-titulo">
      <Globe reduce={reduce} />
      <div className="landing-hero-message">
        <span className="landing-badge">{o("badge")}</span>
        <h1 id="landing-titulo">
          <span className="sr-only">{o("title")}</span>
          {words.map((w, i) => (
            <span key={`${w}-${i}`} aria-hidden="true" className="landing-word" style={{ animationDelay: `${i * 60}ms` }}>
              {w}&nbsp;
            </span>
          ))}
        </h1>
        <p className="landing-lead">{o("lead")}</p>
        <div className="landing-actions">
          <Link className="landing-btn primary" href="/estatisticas">
            {o("explore")}
          </Link>
          <Link className="landing-btn ghost" href="/apoie">
            {o("support")}
          </Link>
        </div>
      </div>
      <section className="landing-views" aria-label={t("liveViews")}>
        <p className="landing-live">
          {metrics ? <span className="landing-live-dot" aria-hidden="true" /> : null}
          {t("liveViews")}
        </p>
        {metrics ? (
          <>
            <p className="landing-count">
              <span className="sr-only">{fmt(metrics.views)}</span>
              <span aria-hidden="true">{fmt(Math.round(metrics.views * k))}</span>
            </p>
            <p className="landing-count-sub">
              {[
                metrics.since ? t("views", { date: dateBR(metrics.since) }) : null,
                metrics.countries ? t("countries", { count: metrics.countries }) : null,
                origins.length ? t("topOrigins", { list: andList.format(origins) }) : null,
              ]
                .filter(Boolean)
                .join(" · ")}
              {" · "}
              <Link className="landing-origins-link" href="/metricas">
                {t("seeMetrics")}
              </Link>
            </p>
          </>
        ) : (
          <p className="landing-count-sub">{t("noViews")}</p>
        )}
      </section>
    </section>
  );
}

/** Globo de pontos girando (decorativo). Cores lidas dos tokens; sem lugares inventados. */
function Globe({ reduce }: { reduce: boolean }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const cv = ref.current;
    const ctx = cv?.getContext("2d");
    if (!cv || !ctx) return;
    const css = getComputedStyle(cv);
    const dot = css.getPropertyValue("--odbr-blue-400").trim() || "currentColor";
    const glow = css.getPropertyValue("--odbr-blue-500").trim() || "currentColor";
    const dots: [number, number][] = [];
    for (let lat = -84; lat <= 84; lat += 5) {
      const n = Math.max(6, Math.round(72 * Math.cos((lat * Math.PI) / 180)));
      for (let j = 0; j < n; j++) dots.push([lat, -180 + (j * 360) / n]);
    }
    let rot = -55;
    let raf = 0;
    const draw = () => {
      const w = cv.clientWidth;
      const h = cv.clientHeight;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      if (cv.width !== Math.round(w * dpr)) {
        cv.width = Math.round(w * dpr);
        cv.height = Math.round(h * dpr);
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);
      const r = Math.min(w, h) * 0.46;
      const cx = w / 2;
      const cy = h / 2;
      const tilt = (-18 * Math.PI) / 180;
      ctx.globalAlpha = 0.3;
      ctx.fillStyle = glow;
      ctx.beginPath();
      ctx.arc(cx, cy, r * 1.04, 0, Math.PI * 2);
      ctx.fill();
      ctx.globalAlpha = 0.6;
      ctx.strokeStyle = dot;
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.arc(cx, cy, r, 0, Math.PI * 2);
      ctx.stroke();
      ctx.fillStyle = dot;
      for (const [lat, lon] of dots) {
        const la = (lat * Math.PI) / 180;
        const lo = ((lon - rot) * Math.PI) / 180;
        const x = Math.cos(la) * Math.sin(lo);
        const y = Math.sin(la);
        const z = Math.cos(la) * Math.cos(lo);
        const y2 = y * Math.cos(tilt) - z * Math.sin(tilt);
        const z2 = y * Math.sin(tilt) + z * Math.cos(tilt);
        if (z2 <= 0) continue;
        ctx.globalAlpha = 0.2 + z2 * 0.6;
        ctx.fillRect(cx + r * x, cy - r * y2, 1.6, 1.6);
      }
      ctx.globalAlpha = 1;
      if (!reduce) {
        rot += 0.06;
        raf = requestAnimationFrame(draw);
      }
    };
    draw();
    return () => cancelAnimationFrame(raf);
  }, [reduce]);
  return (
    <div className="landing-globe" aria-hidden="true">
      <canvas ref={ref} />
    </div>
  );
}

function Sources({ institutions, reduce }: { institutions: LandingProps["institutions"]; reduce: boolean }) {
  const t = useTranslations("landing.sources");
  const [paused, setPaused] = useState(false);
  const moving = !reduce && institutions.length >= 3;
  const loop = moving ? [...institutions, ...institutions, ...institutions, ...institutions] : institutions;
  return (
    <section className="landing-sources landing-section" aria-labelledby="landing-fontes">
      <div className="landing-inner">
        <div className="landing-head">
          <h2 id="landing-fontes">{t("title")}</h2>
          <p className="landing-head-lead">{t("lead")}</p>
        </div>
      </div>
      {institutions.length ? (
        <div className={moving ? `landing-marquee moving${paused ? " paused" : ""}` : "landing-marquee"}>
          {moving ? (
            <button type="button" className="landing-marquee-toggle" aria-pressed={paused} onClick={() => setPaused((p) => !p)}>
              {paused ? t("resume") : t("pause")}
            </button>
          ) : null}
          <ul className="landing-marquee-track" aria-label={t("list")}>
            {loop.map((inst, i) => (
              <li key={`${inst.key}-${i}`} aria-hidden={i >= institutions.length ? true : undefined}>
                <span className="landing-mark">{inst.mark}</span>
                <span>{inst.name}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}

type Tile = { icon: FaDef; name: string; sub: string; tone?: "bronze" | "silver" | "gold" | "info" };

function Architecture({ institutions, ...rest }: LandingProps & { reduce: boolean }) {
  const t = useTranslations("landing.arch");
  const sourceTiles: Tile[] = institutions.slice(0, 4).map((i) => ({ icon: FA.gestao, name: i.mark, sub: i.name }));
  const steps: { id: string; tiles: Tile[] }[] = [
    { id: "sources", tiles: sourceTiles.length ? sourceTiles : [{ icon: FA.gestao, name: t("tiles.sidra"), sub: "IBGE" }] },
    {
      id: "collect",
      tiles: [
        { icon: FA.download, name: t("tiles.apis"), sub: t("tiles.apisSub") },
        { icon: FA.original, name: t("tiles.bronze"), sub: t("tiles.bronzeSub"), tone: "bronze" },
      ],
    },
    {
      id: "factory",
      tiles: [
        { icon: FA.banco, name: t("tiles.silver"), sub: t("tiles.silverSub"), tone: "silver" },
        { icon: FA.conferido, name: t("tiles.gold"), sub: t("tiles.goldSub"), tone: "gold" },
        { icon: FA.precos, name: t("tiles.release"), sub: t("tiles.releaseSub") },
      ],
    },
    {
      id: "showcase",
      tiles: [
        { icon: FA.servidor, name: t("tiles.catalog"), sub: t("tiles.catalogSub") },
        { icon: FA.banco, name: t("tiles.queries"), sub: t("tiles.queriesSub") },
        { icon: FA.codigo, name: t("tiles.api"), sub: t("tiles.apiSub") },
      ],
    },
    {
      id: "portal",
      tiles: [
        { icon: FA.estatisticas, name: t("tiles.panel"), sub: t("tiles.panelSub"), tone: "info" },
        { icon: FA.download, name: t("tiles.export"), sub: t("tiles.exportSub"), tone: "info" },
      ],
    },
  ];
  return (
    <section className="landing-arch landing-section" aria-labelledby="landing-arq">
      <div className="landing-inner">
        <div className="landing-head">
          <p className="landing-eyebrow">{t("eyebrow")}</p>
          <h2 id="landing-arq">{t("title")}</h2>
        </div>
        <ol className="landing-steps" aria-label={t("group")}>
          {steps.map((s, i) => (
            <li key={s.id} className={`landing-step step-${s.id}`}>
              <span className="landing-step-top">
                <span className="landing-step-kick">{t(`steps.${s.id}.kick`)}</span>
                <span className="landing-step-n" aria-hidden="true">
                  {i + 1}
                </span>
              </span>
              <h3 className="landing-step-title">{t(`steps.${s.id}.title`)}</h3>
              <p className="landing-step-text">{t(`steps.${s.id}.text`)}</p>
              <ul className="landing-tiles">
                {s.tiles.map((tile) => (
                  <li key={`${tile.name}-${tile.sub}`} className={tile.tone ? `landing-tile ${tile.tone}` : "landing-tile"}>
                    <FaIcon icon={tile.icon} size={20} />
                    <span>
                      <strong>{tile.name}</strong>
                      <span>{tile.sub}</span>
                    </span>
                  </li>
                ))}
              </ul>
              {s.id === "collect" ? (
                <p className="landing-always">
                  <FaIcon icon={FA.conferido} size={18} />
                  <span>
                    <strong>{t("always")}</strong>
                    {t("alwaysText")}
                  </span>
                </p>
              ) : null}
            </li>
          ))}
        </ol>
        <DataFlow {...rest} />
      </div>
    </section>
  );
}

/** Fluxo de dados: do volume processado ao que se consulta, com o movimento entre as etapas. */
function DataFlow({ counts, mainThemes, contador, releaseId, reduce }: Omit<LandingProps, "institutions"> & { reduce: boolean }) {
  const t = useTranslations("landing.arch");
  const ref = useRef<HTMLDivElement>(null);
  const seen = useSeen(ref);
  const k = useProgress(seen, reduce, 2200);
  const billions = contador && contador.linhas_processadas >= 1e9 ? Math.floor((contador.linhas_processadas / 1e9) * 10) / 10 : null;
  const bi = (x: number) => `${x.toLocaleString("pt-BR", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} ${t("billions")}`;
  const node = (id: string, total: number, tone: string, show = (x: number) => fmt(Math.round(x)), pre?: string) => ({
    id,
    tone,
    pre,
    final: show(total),
    value: show(total * k),
  });
  const themes = mainThemes ?? counts?.themes ?? null;
  const nodes = [
    ...(contador ? [billions !== null ? node("lines", billions, "a", bi, t("funnel.linesPre")) : node("lines", contador.linhas_processadas, "a")] : []),
    ...(counts ? [node("tables", counts.tables, "a"), node("kpis", counts.kpis, "b")] : []),
    ...(themes !== null ? [node(mainThemes !== null ? "mainThemes" : "themes", themes, "c")] : []),
  ];
  if (!nodes.length) return null;
  const release = releaseId ? releaseId.slice(0, 8) : "—";
  return (
    <div ref={ref} className={reduce ? "landing-dataflow still" : "landing-dataflow"}>
      <h3 className="landing-dataflow-title">{t("funnelTitle")}</h3>
      <ol className="landing-dataflow-nodes">
        {nodes.map((n) => (
          <li key={n.id} className={`tone-${n.tone}`}>
            {n.pre ? <span className="landing-node-pre">{n.pre}</span> : null}
            <strong>
              <span className="sr-only">{n.final}</span>
              <span aria-hidden="true">{n.value}</span>
            </strong>
            <span className="landing-node-label">{t(`funnel.${n.id}`)}</span>
          </li>
        ))}
      </ol>
      <p className="landing-dataflow-note">
        {contador ? t("funnelNote", { date: dateBR(contador.atualizado_em), release }) : t("funnelNoteNoCount", { release })}
      </p>
    </div>
  );
}

// Valores servidos pela API do portal (release f1b77232, conferidos em 05/12/2026):
// tabela 9606 (Censo 2022, por Grande Região) e tabela 1286 (Censos de 1991 a 2022).
const REGIONS_2022 = [
  { id: "sudeste", name: "Sudeste", people: 84_840_113 },
  { id: "nordeste", name: "Nordeste", people: 54_658_515 },
  { id: "sul", name: "Sul", people: 29_937_706 },
  { id: "norte", name: "Norte", people: 17_354_884 },
  { id: "centroOeste", name: "Centro-Oeste", people: 16_289_538 },
] as const;
const CENSUS = [
  { year: "1991", people: 146_917_459 },
  { year: "2000", people: 169_590_693 },
  { year: "2010", people: 190_755_799 },
  { year: "2022", people: 203_080_756 },
] as const;
const FIRST_CENSUS = CENSUS[0];
const LAST_CENSUS = CENSUS[CENSUS.length - 1] as (typeof CENSUS)[number];
const millions = (v: number) => (v / 1e6).toLocaleString("pt-BR", { minimumFractionDigits: 1, maximumFractionDigits: 1 });

function Steps() {
  const t = useTranslations("landing.steps");
  const x = (i: number) => 40 + (i * 300) / (CENSUS.length - 1);
  const y = (v: number) => 190 - ((v - 130e6) / (210e6 - 130e6)) * 150;
  const line = CENSUS.map((c, i) => `${x(i)},${y(c.people)}`).join(" ");
  const cards = [
    {
      id: "choose",
      art: (
        <div className="landing-art-search">
          <span className="landing-art-input">
            <FaIcon icon={FA.estatisticas} size={14} />
            {t("searchSample")}
          </span>
          <span className="landing-art-list">
            {(["A", "B", "C"] as const).map((k, i) => (
              <span key={k} className={i === 0 ? "on" : undefined}>
                {t(`kpi${k}`)}
                <small>{t(`kpi${k}Source`)}</small>
              </span>
            ))}
          </span>
        </div>
      ),
    },
    {
      id: "map",
      art: (
        <div className="landing-art-map">
          <svg viewBox="-40 -14 380 326" role="img" aria-label={t("mapLabel")}>
            {Object.entries(REGION_PATHS).map(([id, d]) => (
              <path key={id} d={d} className={`landing-region ${id}`} />
            ))}
          </svg>
          <span className="landing-art-tip">
            <strong>{REGIONS_2022[0].name}</strong>
            {t("mapTip", { value: millions(REGIONS_2022[0].people) })}
          </span>
        </div>
      ),
    },
    {
      id: "time",
      art: (
        <svg className="landing-art-chart" viewBox="0 0 380 240" role="img" aria-label={t("chartLabel")}>
          <text x="20" y="30" className="landing-chart-title">
            {t("chartTitle")}
          </text>
          <line x1="40" y1="190" x2="340" y2="190" className="landing-chart-axis" />
          <polyline points={`40,190 ${line} 340,190`} className="landing-chart-area" />
          <polyline points={line} className="landing-chart-line" />
          {CENSUS.map((c, i) => (
            <g key={c.year}>
              <circle cx={x(i)} cy={y(c.people)} r="5" className="landing-chart-dot" />
              <text x={x(i)} y="214" textAnchor="middle" className="landing-chart-label">
                {c.year}
              </text>
            </g>
          ))}
          <text x={x(0) + 4} y={y(FIRST_CENSUS.people) - 12} className="landing-chart-value">
            {millions(FIRST_CENSUS.people)}
          </text>
          <text x={x(CENSUS.length - 1)} y={y(LAST_CENSUS.people) - 12} textAnchor="end" className="landing-chart-value">
            {millions(LAST_CENSUS.people)}
          </text>
        </svg>
      ),
    },
    {
      id: "table",
      art: (
        <div className="landing-art-table">
          <table>
            <thead>
              <tr>
                <th scope="col">{t("tableRegion")}</th>
                <th scope="col">{t("tablePeople")}</th>
              </tr>
            </thead>
            <tbody>
              {REGIONS_2022.map((r) => (
                <tr key={r.id}>
                  <td>{r.name}</td>
                  <td>{millions(r.people)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p>{t("tableSource")}</p>
        </div>
      ),
    },
    {
      id: "export",
      art: (
        <div className="landing-art-export">
          <span className="landing-art-button">
            <FaIcon icon={FA.download} size={14} />
            {t("exportButton")}
          </span>
          <span className="landing-art-menu">
            {(
              [
                ["CSV", "csv"],
                ["XLSX", "xlsx"],
                ["Parquet", "parquet"],
                ["JSON", "json"],
                ["PNG · SVG", "image"],
              ] as const
            ).map(([label, key], i) => (
              <span key={key} className={i === 0 ? "on" : undefined}>
                {label}
                <small>{t(key)}</small>
              </span>
            ))}
          </span>
          <span className="landing-art-file">{t("fileName")}</span>
        </div>
      ),
    },
  ];
  return (
    <section className="landing-howto landing-section" aria-labelledby="landing-passos">
      <div className="landing-inner">
        <div className="landing-head">
          <h2 id="landing-passos">{t("title")}</h2>
        </div>
        <ol className="landing-cards" aria-label={t("list")}>
          {cards.map((c, i) => (
            <li key={c.id} className="landing-card">
              <div className="landing-art">{c.art}</div>
              <div className="landing-card-head">
                <span className="landing-step-n" aria-hidden="true">
                  {i + 1}
                </span>
                <h3>{t(`${c.id}.title`)}</h3>
              </div>
              <p>{t(`${c.id}.text`)}</p>
            </li>
          ))}
        </ol>
      </div>
    </section>
  );
}

const PRINCIPLES = ["free", "independent", "open", "provenance", "accessible", "brazil"] as const;

function Principles() {
  const t = useTranslations("landing.principles");
  return (
    <section className="landing-principles landing-section" aria-labelledby="landing-principios">
      <div className="landing-inner">
        <div className="landing-head">
          <h2 id="landing-principios">{t("title")}</h2>
        </div>
        <ul className="landing-principle-list">
          {PRINCIPLES.map((p, i) => (
            <li key={p} className={`landing-principle v${i % 3}`}>
              <span className="landing-principle-bar" aria-hidden="true" />
              <h3>{t(`${p}.title`)}</h3>
              <p>{t(`${p}.text`)}</p>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

const SPENDING = ["server", "domain", "backup", "growth"] as const;

function Community() {
  const t = useTranslations("landing.community");
  const s = useTranslations("support.spending");
  return (
    <section className="landing-community landing-section" aria-labelledby="landing-comunidade">
      <div className="landing-inner">
        <div className="landing-head">
          <p className="landing-eyebrow">{t("eyebrow")}</p>
          <h2 id="landing-comunidade">{t("title")}</h2>
          <p className="landing-head-lead">{t("lead")}</p>
        </div>
        <h3 className="landing-community-sub">{s("title")}</h3>
        <ul>
          {SPENDING.map((k) => (
            <li key={k}>
              <strong>{s(`${k}.title`)}</strong>
              <span>{s(`${k}.text`)}</span>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

const HELP = ["share", "report", "suggest"] as const;
const FOLLOW = [
  { id: "roadmap", href: "/roadmap" },
  { id: "timeline", href: "/linha-do-tempo" },
  { id: "contributors", href: "/colaboradores" },
] as const;

function Help() {
  const t = useTranslations("landing");
  const h = useTranslations("support.help");
  const nav = useTranslations("nav");
  return (
    <section className="landing-help landing-section" aria-labelledby="landing-ajuda">
      <div className="landing-inner">
        <div className="landing-head">
          <h2 id="landing-ajuda">{t("help.title")}</h2>
        </div>
        <div className="landing-help-grid">
          <div className="landing-donate">
            <div>
              <strong>{t("help.donateTitle")}</strong>
              <span>{t("help.donateText")}</span>
            </div>
            <Link className="landing-btn dark" href="/apoie">
              {t("help.donateCta")} →
            </Link>
          </div>
          {HELP.map((k) => (
            <div key={k} className="landing-help-card">
              <strong>{h(`${k}.title`)}</strong>
              <span>{h(`${k}.text`)}</span>
            </div>
          ))}
        </div>
        <nav className="landing-follow" aria-labelledby="landing-acompanhe">
          <h2 id="landing-acompanhe">{t("follow.title")}</h2>
          <ul>
            {FOLLOW.map((f) => (
              <li key={f.id}>
                <Link href={f.href}>
                  <strong>{nav(f.id)}</strong>
                  <span>{t(`follow.${f.id}`)}</span>
                </Link>
              </li>
            ))}
          </ul>
        </nav>
      </div>
    </section>
  );
}
