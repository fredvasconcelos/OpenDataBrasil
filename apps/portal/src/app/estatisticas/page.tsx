import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";
import { HomeExplorer } from "@/components/HomeExplorer";
import { catalogVersion, currentRelease } from "@/lib/catalogServer";
import { CatalogVersion } from "@/lib/useCatalog";

export const dynamic = "force-dynamic";

// Explorar os dados (ADR-0049): os dois blocos (ADR-0039), com busca, etiquetas de tema e
// grade de temas, que antes ficavam na Início. O catálogo chega em camadas (ADR-0046, E1):
// o HTML leva só o release; o índice (L1) é baixado no navegador quando o bloco abre.
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("blocks");
  return { title: t("metaTitle") };
}

export default async function Explore() {
  const releaseId = await currentRelease();
  const version = await catalogVersion(releaseId);
  return (
    <main className="page page-wide">
      <CatalogVersion version={version}>
        <HomeExplorer releaseId={releaseId} institutions={[]} />
      </CatalogVersion>
    </main>
  );
}
