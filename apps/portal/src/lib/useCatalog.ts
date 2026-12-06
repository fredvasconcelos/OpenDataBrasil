"use client";

// Hooks do catálogo em camadas (ADR-0046, E1): a L1 vira o índice do portal uma vez por
// release; os detalhes de tema (L2) chegam sob demanda, só dos temas abertos.
import { createContext, createElement, type ReactNode, useContext, useEffect, useMemo, useState } from "react";

import { type CatalogIndex, type CatalogSearch, type ThemeDetail, fetchLayer, toIndex } from "./catalogLayers";
import { type AsyncState, useAsync } from "./useAsync";

/** Versão do catálogo (hash do manifesto), vinda do servidor pela página. */
const CatalogVersionContext = createContext<string | null>(null);

export function CatalogVersion({ version, children }: { version: string | null; children: ReactNode }) {
  return createElement(CatalogVersionContext.Provider, { value: version }, children);
}

const indexes = new Map<string, Promise<CatalogIndex>>();

/** Índice do portal (forma de /portal/index) montado da L1 do release. */
export function loadCatalogIndex(release: string, version: string | null = null): Promise<CatalogIndex> {
  const key = `${release}?${version ?? ""}`;
  let found = indexes.get(key);
  if (!found) {
    found = fetchLayer<CatalogSearch>(release, "search.json", version).then(toIndex);
    found.catch(() => indexes.delete(key));
    indexes.set(key, found);
  }
  return found;
}

export function useCatalogIndex(release: string | null, retry = 0): AsyncState<CatalogIndex> {
  const version = useContext(CatalogVersionContext);
  return useAsync(release ? () => loadCatalogIndex(release, version) : null, [release, version], retry);
}

/** Detalhes (L2) dos temas pedidos; os que ainda não chegaram ficam de fora do mapa. */
export function useThemeDetails(release: string | null, themeIds: readonly string[]): Record<string, ThemeDetail> {
  const version = useContext(CatalogVersionContext);
  const [loaded, setLoaded] = useState<Record<string, ThemeDetail>>({});
  const wanted = useMemo(() => [...new Set(themeIds)].sort().join("|"), [themeIds]);
  useEffect(() => {
    if (!release || !wanted) return;
    let active = true;
    for (const id of wanted.split("|")) {
      fetchLayer<ThemeDetail>(release, `themes/${id}.json`, version).then(
        (detail) => active && setLoaded((prev) => (prev[id] === detail ? prev : { ...prev, [id]: detail })),
        () => undefined,
      );
    }
    return () => {
      active = false;
    };
  }, [release, wanted, version]);
  return loaded;
}
