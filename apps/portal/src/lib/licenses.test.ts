import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

import messages from "../../messages/pt-BR.json";
import { LICENSE_URLS } from "./licenses";

// As licenças vêm de configs/sources/*.toml ([[licenses]]); o portal só guarda o link e o nome
// curto. Este teste impede que o mapa do portal divirja das configurações das fontes.
function configLicenses(): Map<string, string> {
  const dir = path.join(process.cwd(), "..", "..", "configs", "sources");
  const found = new Map<string, string>();
  for (const file of readdirSync(dir).filter((f) => f.endsWith(".toml"))) {
    const text = readFileSync(path.join(dir, file), "utf8");
    for (const block of text.split("[[licenses]]").slice(1)) {
      const id = /^id\s*=\s*"([^"]+)"/m.exec(block)?.[1];
      const url = /^url\s*=\s*"([^"]+)"/m.exec(block)?.[1];
      if (id && url) found.set(id, url);
    }
  }
  return found;
}

describe("licenças das fontes", () => {
  it("o link de cada licença é o mesmo das configurações, e toda licença configurada tem nome", () => {
    const configured = configLicenses();
    expect(configured.size).toBeGreaterThan(0);
    for (const [id, url] of configured) {
      expect(LICENSE_URLS[id], id).toBe(url);
      expect((messages.licenses as Record<string, string>)[id], id).toBeTruthy();
    }
    for (const id of Object.keys(LICENSE_URLS)) expect(configured.has(id), id).toBe(true);
  });
});
