"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";
import { useEffect, useRef } from "react";

import { ThemeIcon } from "@/components/ThemeIcon";
import { type CatalogKpi, periodRange } from "@/lib/catalog";
import { previewOf } from "@/lib/catalogLayers";
import { themeStyle, themeVisual } from "@/lib/themes";
import type { KpiIndex } from "@/lib/types";
import { useThemeDetails } from "@/lib/useCatalog";
import { License } from "@/components/License";

interface Props {
  item: CatalogKpi<KpiIndex>;
  releaseId: string | null;
  onClose: () => void;
}

// Prévia do indicador (pop-up do Início, Design System ODBr v2.3): faixa na cor do tema
// com caminho e situação, nome, descrição, metadados, limitações e "Abrir no painel".
// Diálogo modal: foco vai para "Fechar", Esc ou clique no véu fecham, o foco volta ao botão de origem.
// Catálogo em camadas (ADR-0046, E1): o nome vem da L1; os metadados, do tema (L2), sob demanda.
export function KpiPreview({ item, releaseId, onClose }: Props) {
  const t = useTranslations();
  const close = useRef<HTMLButtonElement>(null);
  const details = useThemeDetails(releaseId, [item.theme.theme_id]);
  const detail = details[item.theme.theme_id] ?? null;
  const kpi = previewOf(item.kpi, detail);
  const visual = themeVisual(item.theme);
  const [main, ...others] = kpi.dimensions;
  const pending = detail ? null : "…";
  const level = (l: string) => (t.has(`levels.${l}`) ? t(`levels.${l}`) : l);

  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    close.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      before?.focus?.();
    };
  }, [onClose]);

  return (
    <div className="modal-layer">
      <div className="modal-veil" onClick={onClose} aria-hidden="true" />
      <div className="kpi-preview" role="dialog" aria-modal="true" aria-labelledby="kpi-preview-title" aria-busy={!detail} style={themeStyle(visual.family)}>
        <div className="kpi-preview-band">
          <ThemeIcon icon={visual.icon} size={20} />
          <span className="kpi-preview-path">
            {item.themeLabel}
            {item.subthemeLabel ? ` › ${item.subthemeLabel}` : ""}
          </span>
          <span className="status ok">{t("catalog.published")}</span>
          <button ref={close} type="button" className="modal-close" aria-label={t("catalog.close")} onClick={onClose}>
            ×
          </button>
        </div>
        <div className="kpi-preview-body">
          <h2 id="kpi-preview-title">{kpi.label}</h2>
          {kpi.description ? <p className="kpi-preview-desc">{kpi.description}</p> : null}
          <dl className="meta">
            <dt>{t("catalog.source")}</dt>
            <dd>
              {t("catalog.table", { id: kpi.source_table_id })}
              {kpi.reference_url ? (
                <>
                  {" · "}
                  <a href={kpi.reference_url} target="_blank" rel="noopener noreferrer">
                    {t("catalog.officialSource")}
                  </a>
                </>
              ) : null}
            </dd>
            <dt>{t("catalog.mainDimension")}</dt>
            <dd>{pending ?? main ?? t("catalog.totalOnly")}</dd>
            <dt>{t("catalog.otherDimensions")}</dt>
            <dd>{pending ?? (others.length ? others.join("; ") : "—")}</dd>
            <dt>{t("catalog.unit")}</dt>
            <dd>{pending ?? (kpi.unit || "—")}</dd>
            <dt>{t("catalog.periods")}</dt>
            <dd>{pending ?? periodRange(kpi.periods)}</dd>
            <dt>{t("catalog.mapLevels")}</dt>
            <dd className="pills">
              {pending ?? (kpi.map_levels.length ? kpi.map_levels.map((l) => <span key={l}>{level(l)}</span>) : "—")}
            </dd>
            <dt>{t("catalog.license")}</dt>
            <dd>{pending ?? <License id={kpi.license_id} />}</dd>
            {releaseId ? (
              <>
                <dt>{t("catalog.version")}</dt>
                <dd className="mono">{releaseId}</dd>
              </>
            ) : null}
          </dl>
          {kpi.caveats.length ? (
            <div className="kpi-preview-caveats">
              <h3>{t("catalog.caveats")}</h3>
              <ul>
                {kpi.caveats.map((c) => (
                  <li key={c}>{c}</li>
                ))}
              </ul>
            </div>
          ) : null}
          <div className="kpi-preview-actions">
            <Link className="btn-primary" href={`/estatisticas/painel?kpi=${encodeURIComponent(kpi.kpi_id)}`}>
              {t("home.open")}
            </Link>
            <span className="muted small">{t("catalog.escCloses")}</span>
          </div>
        </div>
      </div>
    </div>
  );
}
