"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import { downloadContasBi, type ContasBiFilters } from "@/lib/contas/export";
import { saveBlob } from "@/lib/download";

/** "Exportar para BI" da tabela das contas, com os filtros da tela. */
export function ContasExport({ filters }: { filters: ContasBiFilters }) {
  const t = useTranslations("export");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function run() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const { blob, filename } = await downloadContasBi(filters);
      saveBlob(blob, filename);
    } catch (e) {
      setError(t("failed", { message: e instanceof Error ? e.message : String(e) }));
    }
    setBusy(false);
  }
  return (
    <div className="contas-export">
      {/* aria-busy, e não disabled: o foco do teclado fica no botão durante a geração. */}
      <button type="button" aria-busy={busy} onClick={run}>
        {t("toBi")}
      </button>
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
