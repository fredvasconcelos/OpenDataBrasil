"use client";

import { useTranslations } from "next-intl";
import { type CSSProperties, useMemo, useState } from "react";

import { KpiPreview } from "@/components/KpiPreview";
import { SurveyFilter } from "@/components/SurveyFilter";
import { ThemeIcon } from "@/components/ThemeIcon";
import { type CatalogKpi, type CatalogPlanned, flatten, flattenPlanned, matchKpi, matchPlanned, sourceTable } from "@/lib/catalog";
import type { CatalogIndex } from "@/lib/catalogLayers";
import { FaIcon } from "@/components/FaIcon";
import type { FaDef } from "@/lib/faIcons";
import { filterBySurvey, surveyEntries } from "@/lib/surveys";
import { normalize, THEME_ICONS, themeStyle, themeVisual } from "@/lib/themes";
import type { KpiIndex, PortalIndex } from "@/lib/types";

type Theme = PortalIndex["themes"][number];

/** Tema principal (macrotema, ADR-0050) com os seus subtemas (os temas da carga). */
interface Group {
  id: string;
  label: string;
  themes: Theme[];
}

/** Subtemas mostrados em cada bloco da grade, do maior para o menor. */
const SAMPLE = 5;
/** Limite de indicadores desenhados numa busca ampla (o resto pede uma busca mais precisa). */
const MAX_RESULTS = 400;

/** Ordem alfabética pt-BR dos temas (DS 2.27.1), ignorando acentos e maiúsculas. */
const byLabel = (a: Group, b: Group) => a.label.localeCompare(b.label, "pt-BR", { sensitivity: "base" });

/** Macrotemas do catálogo, em ordem alfabética; sem eles (catálogo antigo), cada tema é o próprio grupo. */
export function catalogGroups(nav: PortalIndex | CatalogIndex): Group[] {
  const byId = new Map(nav.themes.map((th) => [th.theme_id, th]));
  const macros = "macrothemes" in nav ? nav.macrothemes : [];
  if (!macros.length) return nav.themes.map((th) => ({ id: th.theme_id, label: th.label, themes: [th] })).sort(byLabel);
  return macros
    .map((m) => ({ id: m.id, label: m.label, themes: m.themes.map((id) => byId.get(id)).filter((th): th is Theme => Boolean(th)) }))
    .sort(byLabel);
}

// Estatísticas oficiais (DS ODBr v2.3; ADR-0050): busca, etiquetas só com os temas principais
// (macrotemas), grade com um bloco por tema principal e os seus subtemas agregados nele. Ao
// escolher um tema ou buscar, cada subtema vira uma seção recolhível com as tabelas e os
// indicadores. Clicar num indicador abre a prévia (KpiPreview). A busca também acha o número
// da tabela da fonte. Catálogo em camadas (ADR-0046, E1): recebe o índice leve (L1).
// DS 2.27 (ADR-0058): entre a busca e as etiquetas, o carrossel "Pesquisa de origem" reduz o
// índice aos indicadores de uma pesquisa; etiquetas, grade e busca passam a usar esse recorte.
export function HomeCatalog({
  nav,
  releaseId,
  institutions = [],
  compact = false,
}: {
  nav: PortalIndex | CatalogIndex;
  releaseId: string | null;
  institutions?: string[];
  compact?: boolean;
}) {
  const t = useTranslations();
  const [q, setQ] = useState("");
  const [group, setGroup] = useState<string>("all");
  const [openSub, setOpenSub] = useState<string | null>(null);
  const [open, setOpen] = useState<CatalogKpi<KpiIndex> | null>(null);
  const [survey, setSurvey] = useState<number | null>(null);
  const allGroups = useMemo(() => catalogGroups(nav), [nav]);
  const allGroupOf = useMemo(() => new Map(allGroups.flatMap((g) => g.themes.map((th) => [th.theme_id, g.id] as const))), [allGroups]);
  const surveys = useMemo(() => surveyEntries(nav, (id) => allGroupOf.get(id)), [nav, allGroupOf]);
  const view = useMemo(() => filterBySurvey(nav, survey), [nav, survey]);
  const groups = useMemo(() => catalogGroups(view).filter((g) => g.themes.length), [view]);
  const groupOf = useMemo(() => new Map(groups.flatMap((g) => g.themes.map((th) => [th.theme_id, g] as const))), [groups]);
  const allItems = useMemo(() => flatten(nav), [nav]);
  const items = useMemo(() => flatten(view), [view]);
  const pending = useMemo(() => flattenPlanned(view), [view]);
  const query = q.trim();
  const inGroup = (themeId: string) => group === "all" || groupOf.get(themeId)?.id === group;
  const groupHit = (themeId: string) => Boolean(query) && normalize(groupOf.get(themeId)?.label ?? "").includes(normalize(query));
  const found = items.filter((it) => inGroup(it.theme.theme_id) && (!query || groupHit(it.theme.theme_id) || matchKpi(it, query)));
  const foundPending = pending.filter((it) => inGroup(it.theme.theme_id) && (!query || groupHit(it.theme.theme_id) || matchPlanned(it, query)));
  const grid = group === "all" && !query;
  // Busca presa a um tema: quantos resultados existem em todos os temas (crítica de UX A1-F8).
  const everywhere = query && group !== "all" ? items.filter((it) => matchKpi(it, query)).length : 0;
  const kpisOf = (th: Theme) => th.subthemes.reduce((n, s) => n + s.kpis.length, 0);
  const plannedOf = (th: Theme) => th.subthemes.reduce((n, s) => n + s.planned.length, 0);
  const countOf = (g: Group) => g.themes.reduce((n, th) => n + kpisOf(th), 0);
  const summary = (published: number, planned: number) =>
    !planned
      ? t("catalog.kpiCount", { count: published })
      : published
        ? `${t("catalog.kpiCount", { count: published })} · ${t("catalog.plannedCount", { count: planned })}`
        : t("catalog.plannedCount", { count: planned });
  const tables = new Set(allItems.map((it) => sourceTable(it.kpi)));
  const choose = (id: string, sub: string | null = null) => {
    setGroup(id);
    setOpenSub(sub);
  };
  const chooseSurvey = (position: number | null) => {
    setSurvey(position);
    choose("all");
  };
  const chosen = survey === null ? null : surveys.find((e) => e.position === survey) ?? null;
  // Total do tema sem o filtro, para o "377 de 435 indicadores" do cartão.
  const fullCount = new Map(allGroups.map((g) => [g.id, countOf(g)]));
  const cardSummary = (g: Group) =>
    chosen
      ? t("surveys.ofTotal", { count: countOf(g), total: fullCount.get(g.id) ?? countOf(g) })
      : summary(countOf(g), g.themes.reduce((n, th) => n + plannedOf(th), 0));

  // Seções da lista (tema escolhido ou busca): grupo → subtema → tabela → indicadores.
  const capped = query && found.length > MAX_RESULTS;
  const shownKpis = capped ? found.slice(0, MAX_RESULTS) : found;
  const kpisByTheme = new Map<string, CatalogKpi<KpiIndex>[]>();
  for (const it of shownKpis) kpisByTheme.set(it.theme.theme_id, [...(kpisByTheme.get(it.theme.theme_id) ?? []), it]);
  const pendingByTheme = new Map<string, CatalogPlanned[]>();
  for (const it of foundPending) pendingByTheme.set(it.theme.theme_id, [...(pendingByTheme.get(it.theme.theme_id) ?? []), it]);
  const listGroups = groups
    .map((g) => ({
      g,
      // Mesma ordem da grade: do subtema com mais indicadores para o com menos.
      themes: g.themes
        .filter((th) => kpisByTheme.has(th.theme_id) || pendingByTheme.has(th.theme_id))
        .sort((a, b) => kpisOf(b) - kpisOf(a)),
    }))
    .filter((x) => x.themes.length);

  return (
    <>
      <section className="home-hero">
        {!compact ? <><h1>{t("home.title")}</h1>
        <p className="lead">{t("home.lead")}</p>
        <ul className="home-stats">
          <li>
            <strong>{allItems.length.toLocaleString("pt-BR")}</strong> {t("catalog.statKpis")}
          </li>
          <li>
            <strong>{pending.length.toLocaleString("pt-BR")}</strong> {t("catalog.statPlanned")}
          </li>
          <li>
            <strong>{allGroups.length}</strong> {t("catalog.statThemes")}
          </li>
          <li>
            <strong>{tables.size}</strong> {t("catalog.statTables")}
          </li>
          {institutions.length ? (
            <li>
              <a href="/sobre#fontes" title={institutions.join(", ")}>
                <strong>{institutions.length}</strong> {t("catalog.statInstitutions", { count: institutions.length })}
              </a>
            </li>
          ) : null}
        </ul></> : null}
        <div role="search" className="home-search">
          <label htmlFor="home-busca">{t("home.searchLabel")}</label>
          <SearchGlyph />
          <input id="home-busca" type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("home.searchPlaceholder")} />
          <p aria-live="polite" className="home-search-status">
            {query
              ? foundPending.length
                ? `${t("catalog.found", { count: found.length })} · ${t("catalog.plannedCount", { count: foundPending.length })}`
                : t("catalog.found", { count: found.length })
              : t("catalog.searchHint")}
          </p>
        </div>
      </section>

      {surveys.length ? (
        <SurveyFilter entries={surveys} totalKpis={allItems.length} totalGroups={allGroups.length} selected={survey} onSelect={chooseSurvey} />
      ) : null}
      {chosen ? (
        <div className="survey-status" role="status">
          <span>
            {t("surveys.status", {
              survey: chosen.survey.label,
              kpis: t("catalog.kpiCount", { count: chosen.kpis }),
              themes: t("surveys.themeCount", { count: chosen.groups }),
            })}
          </span>
          <button type="button" className="text-btn" onClick={() => chooseSurvey(null)}>
            {t("surveys.clear")}
          </button>
          {chosen.survey.compilation ? <span className="survey-status-note">{t("surveys.compilationNote")}</span> : null}
        </div>
      ) : null}

      <section className="theme-chips" aria-label={t("catalog.filterByTheme")}>
        <h2 className="eyebrow">{t("home.themes")}</h2>
        <div>
          <Chip on={group === "all"} label={t("catalog.all")} count={items.length} onClick={() => choose("all")} />
          {groups.map((g) => {
            const v = themeVisual({ theme_id: g.id, label: g.label });
            return (
              <Chip
                key={g.id}
                on={group === g.id}
                label={g.label}
                count={countOf(g)}
                icon={THEME_ICONS[v.icon]}
                style={themeStyle(v.family)}
                onClick={() => choose(g.id)}
              />
            );
          })}
        </div>
      </section>

      {grid ? (
        <div className="theme-grid">
          {groups.map((g) => {
            const v = themeVisual({ theme_id: g.id, label: g.label });
            const subs = [...g.themes].sort((a, b) => kpisOf(b) - kpisOf(a));
            return (
              <section key={g.id} className="theme-card" aria-labelledby={`tema-${g.id}`} style={themeStyle(v.family)}>
                <div className="theme-card-head">
                  <ThemeIcon icon={v.icon} />
                  <div>
                    <h2 id={`tema-${g.id}`}>{g.label}</h2>
                    <span>
                      {cardSummary(g)} · {t("catalog.subthemeCount", { count: g.themes.length })}
                    </span>
                  </div>
                </div>
                <ul className="subtheme-list">
                  {subs.slice(0, SAMPLE).map((th) => (
                    <li key={th.theme_id}>
                      <button type="button" className="kpi-link" onClick={() => choose(g.id, th.theme_id)}>
                        <span>{th.label}</span>
                        <span className="subtheme-count">{kpisOf(th).toLocaleString("pt-BR")}</span>
                      </button>
                    </li>
                  ))}
                </ul>
                <div className="theme-card-foot">
                  <button type="button" className="text-btn" onClick={() => choose(g.id)}>
                    {g.themes.length > SAMPLE ? t("catalog.seeSubthemes", { count: g.themes.length }) : t("catalog.seeTheme")}
                  </button>
                </div>
              </section>
            );
          })}
        </div>
      ) : listGroups.length ? (
        <>
          {capped ? <p className="home-search-status" role="status">{t("catalog.tooMany", { shown: MAX_RESULTS, total: found.length })}</p> : null}
          {listGroups.map(({ g, themes }) => {
            const v = themeVisual({ theme_id: g.id, label: g.label });
            const published = themes.reduce((n, th) => n + (kpisByTheme.get(th.theme_id)?.length ?? 0), 0);
            const planned = themes.reduce((n, th) => n + (pendingByTheme.get(th.theme_id)?.length ?? 0), 0);
            return (
              <section key={g.id} className="theme-panel" aria-labelledby={`lista-${g.id}`} style={themeStyle(v.family)}>
                <div className="theme-panel-head">
                  <ThemeIcon icon={v.icon} size={24} box={46} />
                  <div>
                    <h2 id={`lista-${g.id}`}>{g.label}</h2>
                    <span>
                      {summary(published, planned)} · {t("catalog.subthemeCount", { count: themes.length })}
                    </span>
                  </div>
                </div>
                {themes.map((th) => {
                  const kpis = kpisByTheme.get(th.theme_id) ?? [];
                  const plannedItems = pendingByTheme.get(th.theme_id) ?? [];
                  const expanded = Boolean(query) || openSub === th.theme_id || themes.length === 1;
                  const body = `subtema-${th.theme_id}`;
                  return (
                    <div key={th.theme_id} className="subtheme-block">
                      <button
                        type="button"
                        className="subtheme-head"
                        aria-expanded={expanded}
                        aria-controls={body}
                        onClick={() => setOpenSub(openSub === th.theme_id ? null : th.theme_id)}
                      >
                        <span className="subtheme-title">{th.label}</span>
                        <span className="subtheme-count">{summary(kpis.length, plannedItems.length)}</span>
                        <span aria-hidden="true">{expanded ? "▾" : "▸"}</span>
                      </button>
                      {expanded ? (
                        <div id={body} className="theme-panel-cols">
                          {th.subthemes.map((s) => {
                            const list = kpis.filter((it) => it.subthemeLabel === s.label);
                            const waiting = plannedItems.filter((it) => it.subthemeLabel === s.label);
                            if (!list.length && !waiting.length) return null;
                            return (
                              <div key={s.subtheme_id}>
                                {s.label ? <h3>{s.label}</h3> : null}
                                <ul>
                                  {list.map((it) => (
                                    <li key={it.kpi.kpi_id}>
                                      <button type="button" className="kpi-link" aria-haspopup="dialog" onClick={() => setOpen(it)}>
                                        {it.kpi.label}
                                      </button>
                                    </li>
                                  ))}
                                  {waiting.map((it) => (
                                    <li key={it.planned.kpi_id}>
                                      <span
                                        className="kpi-pending"
                                        title={t("dashboard.plannedSource", { table: it.planned.source_table_id, survey: it.planned.survey })}
                                      >
                                        {it.planned.label}
                                        <span className="planned-badge">{t("dashboard.planned")}</span>
                                      </span>
                                    </li>
                                  ))}
                                </ul>
                              </div>
                            );
                          })}
                        </div>
                      ) : null}
                    </div>
                  );
                })}
              </section>
            );
          })}
        </>
      ) : (
        <p className="empty">
          {group !== "all" && query && everywhere > 0 ? (
            <>
              {t("catalog.emptyInTheme", { theme: groups.find((g) => g.id === group)?.label ?? "", count: everywhere })}{" "}
              <button type="button" className="text-btn" onClick={() => choose("all")}>
                {t("catalog.searchAll")}
              </button>
            </>
          ) : (
            t("catalog.empty")
          )}
        </p>
      )}

      {open ? <KpiPreview item={open} releaseId={releaseId} onClose={() => setOpen(null)} /> : null}
    </>
  );
}

function Chip({
  on,
  label,
  count,
  icon = THEME_ICONS.generico,
  style,
  onClick,
}: {
  on: boolean;
  label: string;
  count: number;
  icon?: FaDef;
  style?: CSSProperties;
  onClick: () => void;
}) {
  return (
    <button type="button" className="theme-chip" aria-pressed={on} onClick={onClick} style={style}>
      <span className="theme-chip-icon" aria-hidden="true">
        <FaIcon icon={icon} size={14} />
      </span>
      {label}
      <span className="theme-chip-count">{count.toLocaleString("pt-BR")}</span>
    </button>
  );
}

export function SearchGlyph() {
  return (
    <svg className="search-glyph" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" aria-hidden="true">
      <circle cx="11" cy="11" r="7" />
      <path d="M20 20l-3.5-3.5" />
    </svg>
  );
}
