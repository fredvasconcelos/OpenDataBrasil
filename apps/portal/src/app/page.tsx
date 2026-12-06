import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { Landing } from "@/components/landing/Landing";
import { api } from "@/lib/api";
import { loadShell } from "@/lib/catalogServer";
import { cachedInstitutions } from "@/lib/institutionsServer";

export const dynamic = "force-dynamic";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations();
  return { title: t("landing.metaTitle"), description: t("site.description") };
}

// Início (ADR-0049): landing do projeto. O HTML leva só números prontos: a casca do catálogo
// do release (L0, ADR-0046) com o contador de linhas (ADR-0048) e os temas principais
// (ADR-0050), o resumo de acessos e as UFs de origem (ADR-0027) quando houver coleta e as
// instituições com dados. A busca e os temas ficam em
// /estatisticas.
export default async function Home() {
  const [shell, metrics, ufs, institutions] = await Promise.all([
    loadShell(),
    api.metricsSummary({ period: "all" }).catch(() => null),
    api.metricsGeo("uf", "pais:BR", { period: "all" }).catch(() => null),
    cachedInstitutions(),
  ]);
  // As UFs de onde vêm as visualizações, como na página Métricas: só as não suprimidas.
  const origins = (ufs?.items ?? [])
    .filter((i) => i.status === "ok" && i.views !== null && i.share_pct !== null)
    .sort((a, b) => (b.views ?? 0) - (a.views ?? 0))
    .slice(0, 5)
    .map((i) => ({ name: i.name, share: i.share_pct ?? 0 }));
  return (
    <main className="landing-page">
      <Landing
        counts={shell?.counts ?? null}
        contador={shell?.contador ?? null}
        releaseId={shell?.release_id ?? null}
        // Sem o agrupamento em temas principais (lista vazia), o fluxo usa os temas do catálogo.
        mainThemes={shell?.macrothemes?.length || null}
        metrics={
          metrics && metrics.views > 0
            ? { views: metrics.views, countries: metrics.countries, since: metrics.collection_started_at, origins }
            : null
        }
        institutions={institutions.map((i) => ({ key: i.id, mark: i.acronym ?? i.name, name: i.name }))}
      />
    </main>
  );
}
