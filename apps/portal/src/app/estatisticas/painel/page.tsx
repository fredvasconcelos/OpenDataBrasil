import { Suspense } from "react";

import { Dashboard } from "@/components/Dashboard";
import { api, ApiRequestError } from "@/lib/api";
import { catalogVersion, currentRelease, firstKpiId } from "@/lib/catalogServer";
import { CatalogVersion } from "@/lib/useCatalog";

export const dynamic = "force-dynamic";

// O HTML do painel leva só o release e o indicador inicial (ADR-0046, E1). O índice da barra
// lateral vem da L1 do catálogo em camadas, no navegador, em vez dos 5,7 MB de /portal/index.
export default async function DashboardPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const params = await searchParams;
  const requested = typeof params.kpi === "string" && /^[a-z][a-z0-9_]{0,63}$/.test(params.kpi) ? params.kpi : null;
  const [releaseId, snapshot] = await Promise.all([
    currentRelease(),
    requested
      ? api.kpiSnapshot(requested).catch((error: unknown) => {
          if (error instanceof ApiRequestError && error.status === 404) return null;
          throw error;
        })
      : null,
  ]);
  const id = snapshot ? requested : releaseId ? await firstKpiId(releaseId) : null;
  const initialKpi = !id
    ? null
    : snapshot && snapshot.kpi.kpi_id === id && snapshot.releaseId === releaseId
      ? snapshot.kpi
      : await api.kpi(id, releaseId ?? undefined).catch(() => null);
  return (
    <Suspense>
      <CatalogVersion version={await catalogVersion(releaseId)}>
        <Dashboard releaseId={releaseId} initialKpi={initialKpi} />
      </CatalogVersion>
    </Suspense>
  );
}
