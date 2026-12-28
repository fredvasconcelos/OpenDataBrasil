import { describe, expect, it } from "vitest";

import { MACROTEMAS } from "@/lib/themes";

// DS 2.27.1, seção 8 "Cores dos temas": na grade das Estatísticas (ordem alfabética, como em
// catalogGroups), dois temas vizinhos — lado a lado ou um sobre o outro — não repetem a família,
// em 4, 3, 2 e 1 coluna; e nenhuma família tem mais de 3 macrotemas.
const ordem = [...MACROTEMAS].sort((a, b) => a[1].localeCompare(b[1], "pt-BR", { sensitivity: "base" }));

describe("famílias de cor dos macrotemas", () => {
  it.each([4, 3, 2, 1])("não repetem a família entre vizinhos com %i coluna(s)", (cols) => {
    const pares: string[] = [];
    ordem.forEach(([, label, family], i) => {
      const lado = i % cols ? ordem[i - 1] : undefined;
      const cima = i >= cols ? ordem[i - cols] : undefined;
      if (lado?.[2] === family) pares.push(`${lado[1]} | ${label}`);
      if (cima?.[2] === family) pares.push(`${cima[1]} / ${label}`);
    });
    expect(pares).toEqual([]);
  });

  it("usam no máximo 3 macrotemas por família", () => {
    const porFamilia = new Map<string, number>();
    for (const [, , family] of MACROTEMAS) porFamilia.set(family, (porFamilia.get(family) ?? 0) + 1);
    expect([...porFamilia].filter(([, n]) => n > 3)).toEqual([]);
  });

  it("não usam a família cinza, reservada ao tema desconhecido", () => {
    expect(MACROTEMAS.filter(([, , family]) => family === "cinza")).toEqual([]);
  });
});
