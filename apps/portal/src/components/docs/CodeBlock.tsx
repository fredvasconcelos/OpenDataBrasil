"use client";

import { useTranslations } from "next-intl";
import { useEffect, useRef, useState } from "react";

export type CodeLanguage = "curl" | "python" | "r" | "powerquery" | "shell" | "powershell" | "json";

/** Bloco de código com o nome da linguagem e botão de copiar (DS 2.30). */
export function CodeBlock({ code, language }: { code: string; language: CodeLanguage }) {
  const t = useTranslations("apiDocs");
  const source = useRef<HTMLElement>(null);
  const [copy, setCopy] = useState<"idle" | "copied" | "failed">("idle");
  const name = t(`languages.${language}`);

  // O aviso "Copiado" some sozinho, para o próximo clique ser anunciado de novo. A falha
  // fica na tela, porque pede uma ação da pessoa.
  useEffect(() => {
    if (copy !== "copied") return;
    const timer = window.setTimeout(() => setCopy("idle"), 3000);
    return () => window.clearTimeout(timer);
  }, [copy]);

  async function copyCode() {
    try {
      await navigator.clipboard.writeText(code);
      setCopy("copied");
    } catch {
      // Sem acesso à área de transferência: o trecho fica selecionado para copiar à mão.
      if (source.current) window.getSelection()?.selectAllChildren(source.current);
      setCopy("failed");
    }
  }

  return (
    <div className="code-block">
      <div className="code-block-head">
        <span className="code-block-lang">
          {name}
        </span>
        <span className="code-block-status" aria-live="polite">
          {copy === "copied" ? t("copied") : copy === "failed" ? t("copyFailed") : ""}
        </span>
        <button type="button" onClick={copyCode} aria-label={t("copyLabel", { language: name })}>
          {t("copy")}
        </button>
      </div>
      {/* Focável para a rolagem horizontal funcionar pelo teclado. */}
      <pre tabIndex={0} role="group" aria-label={t("codeRegion", { language: name })}>
        <code ref={source}>{code}</code>
      </pre>
    </div>
  );
}
