"use client";

import { useTranslations } from "next-intl";
import { useId, useState } from "react";

import { CONTAS_FORMATS, downloadContasBi, type ContasBiFilters, type ContasBiFormat } from "@/lib/contas/export";
import { saveBlob } from "@/lib/download";

/** "Exportar para BI" da tabela das contas, com os filtros da tela. */
export function ContasExport({ filters }: { filters: ContasBiFilters }) {
  const t = useTranslations("export");
  const noteId = useId();
  const formatName = useId();
  const [format, setFormat] = useState<ContasBiFormat>("csv");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function run() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const { blob, filename } = await downloadContasBi(filters, format);
      saveBlob(blob, filename);
    } catch (e) {
      setError(t("failed", { message: e instanceof Error ? e.message : String(e) }));
    }
    setBusy(false);
  }
  return (
    <div className="contas-export">
      <fieldset>
        <legend>{t("contasFormat")}</legend>
        {CONTAS_FORMATS.map((id) => (
          <label key={id} className="check small">
            <input type="radio" name={formatName} checked={format === id} onChange={() => setFormat(id)} />
            {id === "parquet" ? "Parquet" : id.toUpperCase()}
          </label>
        ))}
      </fieldset>
      {/* aria-busy, e não disabled: o foco do teclado fica no botão durante a geração. */}
      <button type="button" aria-busy={busy} aria-describedby={noteId} onClick={run}>
        {t("toBi")}
      </button>
      <p id={noteId} className="muted small">
        {t("toBiNote")}
      </p>
      <span role="status" className="muted small">
        {busy ? t("running") : ""}
      </span>
      {error ? (
        <p className="error" role="alert">
          {error}
        </p>
      ) : null}
    </div>
  );
}
