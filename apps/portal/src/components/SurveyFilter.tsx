"use client";

import { useTranslations } from "next-intl";
import { useRef } from "react";

import type { SurveyEntry } from "@/lib/surveys";

/**
 * Carrossel "Pesquisa de origem" (DS 2.27, ADR-0058): fica entre a busca e as etiquetas de
 * tema das Estatísticas. Cada cartão é uma pesquisa (ou família, ou sistema de fora do IBGE);
 * escolher um filtra os temas e a grade abaixo. O primeiro cartão tira o filtro.
 */
export function SurveyFilter({
  entries,
  totalKpis,
  totalGroups,
  selected,
  onSelect,
}: {
  entries: SurveyEntry[];
  totalKpis: number;
  totalGroups: number;
  selected: number | null;
  onSelect: (position: number | null) => void;
}) {
  const t = useTranslations();
  const track = useRef<HTMLDivElement>(null);
  const scroll = (direction: number) => {
    const el = track.current;
    if (!el) return;
    const reduce = typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    el.scrollBy({ left: direction * Math.max(el.clientWidth * 0.8, 200), behavior: reduce ? "auto" : "smooth" });
  };
  const meta = (kpis: number, groups: number) => `${t("catalog.kpiCount", { count: kpis })} · ${t("surveys.themeCount", { count: groups })}`;
  return (
    <section className="survey-filter" aria-labelledby="pesquisa-titulo">
      <div className="survey-filter-head">
        <h2 id="pesquisa-titulo" className="eyebrow">
          {t("surveys.title")}
        </h2>
        <p>{t("surveys.hint")}</p>
        <div className="survey-filter-arrows">
          <button type="button" aria-label={t("surveys.prev")} onClick={() => scroll(-1)}>
            <Chevron left />
          </button>
          <button type="button" aria-label={t("surveys.next")} onClick={() => scroll(1)}>
            <Chevron />
          </button>
        </div>
      </div>
      <div ref={track} className="survey-track" role="group" aria-label={t("surveys.filterLabel")}>
        <button type="button" className="survey-card" aria-pressed={selected === null} onClick={() => onSelect(null)}>
          <span className="survey-card-name">{t("surveys.all")}</span>
          <span className="survey-card-sub">{t("surveys.allSub", { count: entries.length })}</span>
          <span className="survey-card-meta">{meta(totalKpis, totalGroups)}</span>
        </button>
        {entries.map((e) => {
          const on = selected === e.position;
          const sub = [e.survey.short, e.survey.compilation ? t("surveys.compilation") : "", e.survey.institution].filter(Boolean).join(" · ");
          return (
            <button key={e.survey.id} type="button" className="survey-card" aria-pressed={on} onClick={() => onSelect(on ? null : e.position)}>
              <span className="survey-card-name">{e.survey.label}</span>
              <span className="survey-card-sub">{sub}</span>
              <span className="survey-card-meta">{meta(e.kpis, e.groups)}</span>
            </button>
          );
        })}
      </div>
    </section>
  );
}

function Chevron({ left = false }: { left?: boolean }) {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={left ? "M15 18l-6-6 6-6" : "M9 18l6-6-6-6"} />
    </svg>
  );
}
