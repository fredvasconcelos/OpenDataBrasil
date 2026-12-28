"use client";

import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { CopyCitation } from "@/components/CopyCitation";
import { formatScaled, isConverted, nounAfter, type UnitDisplay } from "@/lib/displayUnits";
import { formatShare, formatValue, unitShort } from "@/lib/format";
import { accessDate, rankOf, shareOf, sourceTableText } from "@/lib/summary";
import type { Kpi } from "@/lib/types";

interface MapValue {
  geography_key: string;
  name: string;
  value: number | null;
  status: string;
}

/**
 * Cartão-resumo do território selecionado (canvas de layout do painel, proposta 1).
 * Valor na escala de exibição (ADR-0047) com o valor publicado ao lado quando houve
 * conversão, posição entre os territórios do mapa, participação na soma (só quando a soma
 * tem sentido; ver `shareOf`) e "Copiar citação". No celular, também os atalhos do painel.
 */
export function TerritorySummary({
  kpi,
  picked,
  values,
  measure,
  measureLabel,
  periodLabel,
  valueDisplay,
  releaseId,
  children,
}: {
  kpi: Kpi;
  picked: MapValue;
  values: readonly MapValue[];
  measure: "total" | "share";
  measureLabel?: string | null;
  periodLabel: string;
  valueDisplay: UnitDisplay | null;
  releaseId: string;
  /** Ações do painel (aproximar, ver série, ver tabela). */
  children?: ReactNode;
}) {
  const t = useTranslations("summary");
  const tc = useTranslations("citation");
  const isShare = measure === "share";
  const shown = isShare
    ? `${formatValue(picked.value, picked.status)}${picked.value === null ? "" : "%"}`
    : valueDisplay
      ? formatScaled(picked.value, picked.status, valueDisplay)
      : formatValue(picked.value, picked.status);
  const noun = picked.value === null
    ? ""
    : isShare
      ? (measureLabel ?? "")
      : valueDisplay
        ? nounAfter(shown, valueDisplay)
        : unitShort(kpi.unit);
  const published =
    !isShare && valueDisplay && picked.value !== null && isConverted(picked.value, valueDisplay)
      ? `${formatValue(picked.value, picked.status)} ${kpi.unit.toLowerCase()}`
      : null;
  const rank = rankOf(picked.geography_key, values);
  const share = shareOf(picked.geography_key, values, { additivity: kpi.additivity, measure });
  const institution = kpi.source.institution ?? "IBGE";
  const datum =
    picked.value === null
      ? ""
      : `${tc("datum", {
          territory: picked.name,
          period: periodLabel,
          value: isShare ? `${formatValue(picked.value, picked.status)}%` : formatValue(picked.value, picked.status),
          unit: isShare ? (measureLabel ?? "") : kpi.unit.toLowerCase(),
        }).trim()} `;
  const build = (url: string) =>
    `${datum}${tc("text", {
      institution,
      label: kpi.label,
      table: sourceTableText(kpi.source),
      release: releaseId.slice(0, 8),
      date: accessDate(),
      url,
    })}`;
  return (
    <section className="area-picked" aria-label={t("title", { name: picked.name })} aria-live="polite">
      <div className="picked-main">
        <strong>{picked.name}</strong>
        <span className="picked-value">
          {shown}
          {noun ? <span className="picked-noun"> {noun}</span> : null}
        </span>
        <span className="picked-sub">
          {periodLabel}
          {published ? ` · ${t("published", { value: published })}` : ""}
        </span>
      </div>
      {rank ? (
        <div className="picked-fact">
          <span className="picked-label">{t("position")}</span>
          <span className="picked-number">{t("rank", { position: rank.position, total: rank.total })}</span>
          <span className="picked-sub">{t("rankOrder")}</span>
        </div>
      ) : null}
      {share !== null ? (
        <div className="picked-fact">
          <span className="picked-label">{t("share")}</span>
          <span className="picked-number">{formatShare(share * 100)}</span>
          <span className="picked-sub">{t("shareNote", { total: values.length })}</span>
        </div>
      ) : null}
      <div className="picked-actions">
        {picked.value !== null ? <CopyCitation build={build} /> : null}
        {children}
      </div>
    </section>
  );
}
