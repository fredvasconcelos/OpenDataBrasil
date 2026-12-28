"use client";

// Peças do Painel das contas (ADR-0039, seção 4): destaques, composição, ranking, situação
// do período e estados. Tudo é apresentação: os números vêm prontos da API.
import Link from "next/link";
import { useTranslations } from "next-intl";
import { type CSSProperties, type ReactNode } from "react";

import { FaIcon } from "@/components/FaIcon";
import { ContasInfo } from "@/components/contas/ContasInfo";
import { periodAlerts } from "@/lib/contas/adapt";
import { brl, brlShort, periodLabel, seat, share } from "@/lib/contas/format";
import type { ContasProvenance, ContasTable } from "@/lib/contas/types";
import { functionVisual } from "@/lib/contas/visual";
import { FA } from "@/lib/faIcons";
import { themeStyle } from "@/lib/themes";

const TYPE_CONSTITUTIONAL = "Constitucionais e Royalties";
const TYPE_LEGAL = "Legais, Voluntárias e Específicas";

/** Quanto: total do território e a divisão por tipo, como a API entrega. */
export function ContasHighlights({ total, byType }: {
  total: number;
  byType: ContasTable;
}) {
  const t = useTranslations("contas.highlights");
  const types = [
    { key: "constitutional", code: TYPE_CONSTITUTIONAL },
    { key: "legal", code: TYPE_LEGAL },
  ];
  return (
    <ul className="contas-highlights">
      <li className="contas-kpi is-main">
        <span className="contas-kpi-label">{t("total")}</span>
        <span className="contas-kpi-value">{brlShort(total)}</span>
        <span className="contas-kpi-note">{brl(total)}</span>
      </li>
      {types.map(({ key, code }) => {
        const value = byType.rows.find((r) => r.key === code)?.value;
        return <li key={key} className="contas-kpi">
          <span className="contas-kpi-label">{t(key)}</span>
          <span className="contas-kpi-value">{value === undefined ? "—" : brlShort(value)}</span>
          <span className="contas-kpi-note">{value === undefined ? t("noRecords") : brl(value)}</span>
        </li>;
      })}
      {["applied", "appliedShare"].map((key) => <li key={key} className="contas-kpi is-unavailable">
        <ContasInfo className="chart-head contas-kpi-head" label={t("whyUnavailable")} title={<span className="contas-kpi-label">{t(key)}</span>}>
          <p>{t("applicationNote")}</p>
        </ContasInfo>
        <span className="contas-kpi-status">{t("unavailable")}</span>
      </li>)}
    </ul>
  );
}

function Bar({ rank, label, value, width, note, icon, style, pressed, onClick }: {
  rank: number;
  label: string;
  value: number;
  width: number;
  note?: string;
  icon?: ReactNode;
  style?: CSSProperties;
  pressed?: boolean;
  onClick?: () => void;
}) {
  // DS 2.26: nome numa linha; barra, valor e % na de baixo, para caber na coluna estreita.
  const body = (
    <>
      <span className="contas-bar-head">
        <span className="contas-bar-rank" aria-hidden="true">{rank}</span>
        {icon ? <span className="contas-area-icon" aria-hidden="true">{icon}</span> : null}
        <span className="contas-bar-label">{label}</span>
      </span>
      <span className="contas-bar-row">
        <span className="contas-bar-track" aria-hidden="true">
          <span style={{ width: `${Math.max(width * 100, 0.6)}%` }} />
        </span>
        <span className="contas-bar-value">{brlShort(value)}</span>
        {note ? <span className="contas-bar-share">{note}</span> : null}
      </span>
    </>
  );
  return (
    <li style={style}>
      {onClick ? (
        <button type="button" className="contas-bar" aria-pressed={pressed} title={`${label}: ${brl(value)}`} onClick={onClick}>{body}</button>
      ) : (
        <div className="contas-bar">{body}</div>
      )}
    </li>
  );
}

/** Em que área: todas as áreas do território no período, numeradas, numa lista que rola. */
export function ContasComposition({ composition, area, onArea }: {
  composition: ContasTable;
  area?: string | null;
  onArea?: (code: string) => void;
}) {
  const t = useTranslations("contas.how");
  // Largura relativa à maior barra: só desenho, não é dado novo.
  const maxArea = Math.max(...composition.rows.map((r) => r.value), 1);
  return (
    <ol className="contas-bars contas-area-scroll" tabIndex={0} aria-label={t("byArea")}>
      {composition.rows.map((r, i) => {
        const v = functionVisual(r.key);
        return (
          <Bar
            key={r.key}
            rank={i + 1}
            label={r.label}
            value={r.value}
            width={r.value / maxArea}
            note={share(r.share)}
            icon={<FaIcon icon={v.icon} size={13} />}
            style={themeStyle(v.family)}
            pressed={area === r.key}
            onClick={onArea ? () => onArea(r.key) : undefined}
          />
        );
      })}
    </ol>
  );
}

/** Quem recebeu: posição, favorecido (com sede e tipo), valor e % do recorte. Valores e %
 *  vêm da API (share sobre o total do recorte); a ordenação é do servidor e vale para todas
 *  as páginas. A barra do % é só desenho, relativa à maior linha da página. */
export function ContasRankingTable({ table, scope, order, onOrder, hrefOf, onPage, actions }: {
  table: ContasTable;
  scope: string;
  order: "value" | "name";
  onOrder: (order: "value" | "name") => void;
  hrefOf?: (id: string) => string;
  onPage?: (page: number) => void;
  /** Ações da tabela (exportação), na linha da paginação. */
  actions?: ReactNode;
}) {
  const t = useTranslations("contas.who");
  const shown = table.rows.length ? (table.page - 1) * table.page_size : 0;
  const maxShare = Math.max(...table.rows.map((r) => r.share ?? 0), 0) || 1;
  return (
    <div className="contas-ranking">
      <div className="table-wrap contas-table-wrap">
        <table className="data-table contas-table">
          <caption className="sr-only">{t("caption", { scope })}</caption>
          <thead>
            <tr>
              <th scope="col" className="num" aria-sort={order === "value" ? "descending" : undefined}>
                <button type="button" onClick={() => onOrder("value")} aria-label={t("rank")}>{t("rankShort")}</button>
              </th>
              <th scope="col" aria-sort={order === "name" ? "ascending" : undefined}>
                <button type="button" onClick={() => onOrder("name")} aria-label={t("sortByName")}>{t("name")}{order === "name" ? " ↑" : ""}</button>
              </th>
              <th scope="col" className="num contas-col-value" aria-sort={order === "value" ? "descending" : undefined}>
                <button type="button" onClick={() => onOrder("value")} aria-label={t("sortByValue")}>{t("value")}{order === "value" ? " ↓" : ""}</button>
              </th>
              <th scope="col" className="num contas-col-share"><span aria-hidden="true">%</span><span className="sr-only">{t("share")}</span></th>
            </tr>
          </thead>
          <tbody>
            {table.rows.map((r, index) => {
              const name = r.recipient?.name ?? r.label;
              const where = r.recipient?.seat_municipality || r.recipient?.seat_uf ? seat(r.recipient?.seat_municipality, r.recipient?.seat_uf) : null;
              const detail = [where, r.recipient?.class_label].filter(Boolean).join(" · ");
              return (
                <tr key={r.key}>
                  {/* Posição só existe na ordem por valor; em ordem alfabética, fica em branco. */}
                  <td className="num rank">{order === "value" ? `${shown + index + 1}º` : "—"}</td>
                  <th scope="row" title={[name, detail].filter(Boolean).join(" · ")}>
                    <span className="contas-recipient-name">{hrefOf && r.recipient ? <Link href={hrefOf(r.recipient.recipient_id)}>{name}</Link> : name}</span>
                    {detail ? <span className="contas-recipient-detail">{detail}</span> : null}
                  </th>
                  <td className="num"><span className="cell-value" title={brl(r.value)}>{brlShort(r.value)}</span></td>
                  <td className="num">
                    <span className="contas-share-cell">{share(r.share)}<span className="contas-share-bar" aria-hidden="true"><span style={{ width: `${Math.max(((r.share ?? 0) / maxShare) * 100, 2)}%` }} /></span></span>
                  </td>
                </tr>
              );
            })}
          </tbody>
          <tfoot>
            <tr>
              <th scope="row" colSpan={2}>{t("total")}</th>
              <td className="num"><span className="cell-value" title={brl(table.value_total)}>{brlShort(table.value_total)}</span></td>
              <td className="num">{table.value_total > 0 ? share(1) : ""}</td>
            </tr>
          </tfoot>
        </table>
      </div>
      <div className="contas-ranking-foot">
        {actions}
        <div className="contas-pager">
          <button type="button" disabled={!onPage || table.page <= 1} aria-label={t("previous")} onClick={() => onPage?.(table.page - 1)}>‹</button>
          {t("page", { page: table.page, pages: Math.max(table.pages, 1) })}
          <button type="button" disabled={!onPage || table.page >= table.pages} aria-label={t("next")} onClick={() => onPage?.(table.page + 1)}>›</button>
        </div>
      </div>
    </div>
  );
}

/** Situação do período: fechado, ou os meses abertos e incompletos que a API sinaliza. */
export function PeriodStatusList({ provenance }: { provenance: ContasProvenance }) {
  const t = useTranslations("contas.status");
  const alerts = periodAlerts(provenance.period_notes);
  if (!alerts.length) {
    return <span className="period-badge is-closed"><FaIcon icon={FA.registro} size={12} />{t("closed")}</span>;
  }
  return (
    <ul className="period-alerts">
      {alerts.map((n) => (
        <li key={n.period} className={`period-badge is-${n.status === "aberto" ? "open" : "incomplete"}`} title={n.note}>
          <FaIcon icon={n.status === "aberto" ? FA.transferidos : FA.semInformacao} size={12} />
          <strong>{periodLabel(n.period)}</strong> {n.status === "aberto" ? t("open") : t("incomplete")}
        </li>
      ))}
    </ul>
  );
}

/** Tooltip do mapa das contas: a mesma estrutura do DetailTooltip, com o conteúdo do bloco 2. */
export function ContasTooltip({ name, value, shareOfTotal, period, inline = false, lensLabel }: {
  name: string;
  value: number;
  shareOfTotal?: number | null;
  period: string;
  inline?: boolean;
  lensLabel?: string;
}) {
  const t = useTranslations("contas");
  return (
    <div className={inline ? "tooltip tooltip-inline" : "tooltip"} role="tooltip">
      <div className="tt-stripe" aria-hidden="true"><span /><span /><span /></div>
      <div className="tt-body">
        <div className="tt-head">
          <span className="tt-name">{name}</span>
          <span className="tt-period">{period}</span>
        </div>
        <div className="tt-total">
          <span className="tt-total-value">{brlShort(value)}</span>
          {shareOfTotal !== undefined && shareOfTotal !== null ? <span className="tt-total-share">{share(shareOfTotal)}</span> : null}
        </div>
        <p className="tt-full">{brl(value)}</p>
        <p className="tt-lens"><FaIcon icon={FA.transferidos} size={12} />{lensLabel ?? t("lensName")} · {t("source").split(".")[0]}</p>
      </div>
    </div>
  );
}

/** 503 do bloco 2: só as contas ficam fora; as Estatísticas oficiais seguem. */
export function ContasUnavailable({ onRetry }: { onRetry?: () => void }) {
  const t = useTranslations("contas.unavailable");
  return (
    <div className="contas-state is-error" role="alert">
      <span className="contas-state-icon" aria-hidden="true"><FaIcon icon={FA.contas} size={28} /></span>
      <h2>{t("title")}</h2>
      <p>{t("text")}</p>
      <div className="contas-state-actions">
        <button type="button" className="btn-primary" onClick={() => onRetry ? onRetry() : window.location.reload()}>{t("retry")}</button>
        <Link href="/estatisticas/painel" className="btn-outline">{t("goStats")}</Link>
      </div>
    </div>
  );
}

/** Recorte sem valor: a API respondeu com rows vazias e total 0. */
export function ContasEmpty() {
  const t = useTranslations("contas.empty");
  return (
    <div className="contas-state" role="status">
      <span className="contas-state-icon" aria-hidden="true"><FaIcon icon={FA.semInformacao} size={28} /></span>
      <h2>{t("title")}</h2>
      <p>{t("text")}</p>
    </div>
  );
}


/** Mantém o balão existente dentro da janela; compartilhado pelos mapas A e B. */
export function contasTooltipPosition(point: { x: number; y: number }): CSSProperties {
  return { left: Math.max(8, Math.min(point.x + 12, window.innerWidth - 320)), top: Math.max(8, Math.min(point.y + 12, window.innerHeight - 240)) };
}
