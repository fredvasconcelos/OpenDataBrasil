"use client";

import { useTranslations } from "next-intl";
import { useEffect, useState } from "react";

/**
 * Botão "Copiar citação" (canvas de layout do painel, propostas 1 e 3). Copia o texto pronto
 * com fonte, tabela, versão dos dados, data de acesso e link da tela. O texto é montado no
 * clique (o link é o endereço atual, com os filtros). Sem acesso à área de transferência,
 * mostra o texto para a pessoa selecionar.
 */
export function CopyCitation({
  build,
  indicator = false,
}: {
  build: (url: string) => string;
  /** Selo do indicador: o botão diz que cita o indicador, não o território. */
  indicator?: boolean;
}) {
  const t = useTranslations("citation");
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const [fallback, setFallback] = useState("");
  useEffect(() => {
    if (state !== "copied") return;
    const timer = setTimeout(() => setState("idle"), 2500);
    return () => clearTimeout(timer);
  }, [state]);
  const copy = async () => {
    const text = build(window.location.href);
    try {
      if (!navigator.clipboard) throw new Error("clipboard");
      await navigator.clipboard.writeText(text);
      setState("copied");
    } catch {
      setFallback(text);
      setState("failed");
    }
  };
  return (
    <div className="copy-citation">
      <button type="button" className="primary" onClick={copy}>
        {t(indicator ? "copyIndicator" : "copy")}
      </button>
      <span role="status" className="copy-citation-status">
        {state === "copied" ? t("copied") : ""}
      </span>
      {state === "failed" ? (
        <p className="copy-citation-fallback">
          {t("failed")} <span className="copy-citation-text">{fallback}</span>
        </p>
      ) : null}
    </div>
  );
}
