"use client";

import { useTranslations } from "next-intl";

export default function AdminError({ reset }: { error: Error; reset: () => void }) {
  const t = useTranslations("admin");
  return (
    <main className="page page-wide conta-page admin-page">
      <section className="page-intro">
        <h1>{t("title")}</h1>
      </section>
      <p className="table-alert is-danger" role="alert">
        {t("errors.generico")}
      </p>
      <div className="conta-actions">
        <button type="button" className="primary" onClick={reset}>
          {t("retry")}
        </button>
      </div>
    </main>
  );
}
