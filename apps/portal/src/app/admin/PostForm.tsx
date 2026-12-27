"use client";

import { useTranslations } from "next-intl";
import { useEffect, useState, type ReactNode } from "react";

/**
 * Formulário POST comum (funciona sem JavaScript; o navegador envia a origem, que a rota
 * confere). Com JavaScript, mostra o envio em andamento e não repete o pedido.
 */
export function PostForm({ action, className, children }: { action: string; className?: string; children: ReactNode }) {
  const t = useTranslations("admin");
  const [sending, setSending] = useState(false);
  // Voltar pelo histórico pode restaurar a página como estava, ainda "enviando".
  useEffect(() => {
    const reset = () => setSending(false);
    window.addEventListener("pageshow", reset);
    return () => window.removeEventListener("pageshow", reset);
  }, []);
  return (
    <form
      method="post"
      action={action}
      className={className}
      aria-busy={sending}
      onSubmit={(event) => {
        if (sending) event.preventDefault();
        else setSending(true);
      }}
    >
      {children}
      <span role="status" className="muted small">
        {sending ? t("sending") : ""}
      </span>
    </form>
  );
}
