"use client";

import { useTranslations } from "next-intl";

import { LICENSE_URLS } from "@/lib/licenses";

/** Nome humano da licença com o link oficial; identificador desconhecido aparece como veio. */
export function License({ id }: { id: string | null | undefined }) {
  const t = useTranslations("licenses");
  if (!id) return <>—</>;
  const label = id !== "newTab" && t.has(id) ? t(id) : id;
  const url = LICENSE_URLS[id];
  return url ? (
    <a href={url} target="_blank" rel="noopener noreferrer">
      {label}
      <span className="sr-only"> {t("newTab")}</span>
    </a>
  ) : (
    <>{label}</>
  );
}
