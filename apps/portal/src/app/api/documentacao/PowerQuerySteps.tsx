"use client";

import { useTranslations } from "next-intl";

/** A janela e a documentação ensinam a mesma importação, com a chave fora do código. */
export function PowerQuerySteps() {
  const t = useTranslations("apiDocs.powerBi.direct");
  return (
    <ol>
      {(["getData", "editor", "credentials", "cache"] as const).map((step) => (
        <li key={step}>
          {t.rich(step, {
            strong: (text) => <strong>{text}</strong>,
            conta: (text) => <a href="/conta">{text}</a>,
            code: (text) => <code>{text}</code>,
          })}
        </li>
      ))}
    </ol>
  );
}
