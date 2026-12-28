import type { EndpointGroup } from "@/components/docs/EndpointList";

const METHODS = ["get", "put", "post", "delete", "options", "head", "patch", "trace"] as const;

interface Operation {
  tags: readonly string[];
  operationId: string;
  summary: string;
}

interface ExternalOpenApi {
  paths: Record<string, Partial<Record<(typeof METHODS)[number], Operation>>>;
}

function fragmentSegment(value: string) {
  return encodeURIComponent(value.trim().replace(/\s/g, " "));
}

/** Agrupa as operações do contrato externo na ordem em que as tags aparecem. */
export function apiRoutes(spec: ExternalOpenApi, swaggerUrl: string): EndpointGroup[] {
  const groups = new Map<string, EndpointGroup>();
  for (const [path, item] of Object.entries(spec.paths)) {
    if (path === "/health") continue;
    for (const method of METHODS) {
      const operation = item[method];
      if (!operation) continue;
      for (const title of operation.tags) {
        let group = groups.get(title);
        if (!group) {
          group = { title, routes: [] };
          groups.set(title, group);
        }
        group.routes.push({
          method: method.toUpperCase(),
          path,
          summary: operation.summary,
          href: `${swaggerUrl}#/${fragmentSegment(title)}/${fragmentSegment(operation.operationId)}`,
        });
      }
    }
  }
  return [...groups.values()];
}
