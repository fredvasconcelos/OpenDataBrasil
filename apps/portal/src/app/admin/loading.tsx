import { useTranslations } from "next-intl";

export default function AdminLoading() {
  const t = useTranslations("admin");
  return (
    <main className="page page-wide conta-page admin-page" aria-busy="true">
      <p role="status">{t("loading")}</p>
    </main>
  );
}
