import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { AboutCatalog } from "@/components/AboutCatalog";
import { SourceList } from "@/components/SourceList";
import { api } from "@/lib/api";
import { catalogVersion } from "@/lib/catalogServer";
import { groupInstitutions } from "@/lib/sources";
import { CatalogVersion } from "@/lib/useCatalog";

export const dynamic = "force-dynamic";

// Sobre os dados (Design System ODBr v2.4.2): instituições e fontes, release ativo, números e catálogo por tema com
// todos os metadados de cada indicador. A situação da licença vem de /datasets.
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("about");
  return { title: t("title") };
}

export default async function About() {
  const t = await getTranslations("about");
  // O catálogo chega em camadas no navegador (ADR-0046, E1): a página não leva mais a navegação.
  const [release, datasets, sources] = await Promise.all([
    api.release(),
    api.datasets(),
    api.sources(),
  ]);
  const activated = release.activated_at
    ? new Intl.DateTimeFormat("pt-BR", { dateStyle: "long", timeStyle: "short", timeZone: "America/Sao_Paulo" }).format(
        new Date(release.activated_at),
      )
    : null;
  // Situação das licenças em uma frase: basta uma em revisão para o selo dizer "algumas em revisão".
  const statuses = new Set(datasets.map((d) => d.license.review_status));
  const reviews = statuses.has("requires_review") ? [t("reviewStatus.requires_review")] : statuses.size ? [t("reviewStatus.approved")] : [];
  return (
    <main className="page page-wide">
      <section className="page-intro">
        <h1>{t("title")}</h1>
        <p className="lead">{t("lead")}</p>
        <nav className="page-toc" aria-label={t("toc")}>
          <a href="#fontes">{t("tocSources")}</a>
          <a href="#catalogo">{t("tocCatalog")}</a>
        </nav>
      </section>
      <div id="fontes" className="page-anchor">
        <SourceList institutions={groupInstitutions(sources, datasets)} />
      </div>
      <div id="catalogo" className="page-anchor">
        <CatalogVersion version={await catalogVersion(release.release_id)}>
          <AboutCatalog releaseId={release.release_id} activated={activated} licenseReview={reviews.length ? reviews.join(", ") : null} />
        </CatalogVersion>
      </div>
      <p className="contas-hint">{t("iconsCredit")} <a href="/licencas/font-awesome.txt">{t("iconsLicense")}</a>{" "}
        <a href="/licencas/material-symbols.txt">{t("iconsLicenseMaterial")}</a></p>
    </main>
  );
}
