"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import { BlockCards } from "@/components/BlockCards";
import { HomeCatalog } from "@/components/HomeCatalog";
import { ContasCatalog } from "@/components/contas/ContasCatalog";
import type { BlockId } from "@/lib/blocks";
import { useCatalogIndex } from "@/lib/useCatalog";

/**
 * Abre o catálogo do bloco escolhido sem misturar suas fontes (ADR-0039). Desde a ADR-0049
 * fica em /estatisticas. O índice das Estatísticas vem da L1 do catálogo em camadas
 * (ADR-0046, E1), baixado só quando o bloco é aberto e guardado em cache pelo release.
 */
export function HomeExplorer({ releaseId, institutions }: { releaseId: string | null; institutions: string[] }) {
  const t = useTranslations();
  const [block, setBlock] = useState<BlockId | null>(null);
  const [retry, setRetry] = useState(0);
  const index = useCatalogIndex(block === "estatisticas" ? releaseId : null, retry);
  return (
    <>
      <BlockCards selected={block} onSelect={setBlock} />
      <section id="indicadores-do-bloco" className="block-catalog" hidden={!block} aria-labelledby="catalogo-titulo" aria-busy={index.loading}>
        {block ? <h2 id="catalogo-titulo">{t(`blocks.${block}.name`)}</h2> : null}
        {block === "estatisticas" ? (
          index.data ? (
            <HomeCatalog nav={index.data} releaseId={releaseId} institutions={institutions} compact />
          ) : index.error || !releaseId ? (
            <p className="empty" role="alert">
              {t("catalog.loadError")}{" "}
              <button type="button" className="text-btn" onClick={() => setRetry((n) => n + 1)}>
                {t("catalog.retry")}
              </button>
            </p>
          ) : (
            <p className="empty" role="status">{t("catalog.loading")}</p>
          )
        ) : null}
        {block === "contas" ? <ContasCatalog /> : null}
      </section>
    </>
  );
}
