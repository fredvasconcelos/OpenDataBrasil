import { describe, expect, it } from "vitest";

import { apiRoutes } from "./apiRoutes";

const SWAGGER = "https://api.opendatabrasil.org/docs";

describe("apiRoutes", () => {
  it("agrupa por tag e codifica os segmentos do link do Swagger", () => {
    const operation = { tags: ["catálogo", "Minhas chaves"], operationId: "ler", summary: "Ler item" };
    const item = {
      get: operation,
      post: { tags: ["catálogo"], operationId: "criar", summary: "Criar item" },
      parameters: [{ name: "id", in: "path" }],
    };
    const routes = apiRoutes({
      paths: {
        "/api/v1/itens/{id}": item,
        "/health": { get: { ...operation, operationId: "health" } },
      },
    }, SWAGGER);

    expect(routes).toEqual([
      {
        title: "catálogo",
        routes: [
          { method: "GET", path: "/api/v1/itens/{id}", summary: "Ler item", href: `${SWAGGER}#/cat%C3%A1logo/ler` },
          { method: "POST", path: "/api/v1/itens/{id}", summary: "Criar item", href: `${SWAGGER}#/cat%C3%A1logo/criar` },
        ],
      },
      {
        title: "Minhas chaves",
        routes: [
          { method: "GET", path: "/api/v1/itens/{id}", summary: "Ler item", href: `${SWAGGER}#/Minhas%20chaves/ler` },
        ],
      },
    ]);
  });

  it("retorna uma lista vazia quando o contrato não tem rotas", () => {
    expect(apiRoutes({ paths: {} }, SWAGGER)).toEqual([]);
  });
});
