import { describe, expect, it, vi } from "vitest";

import { GET } from "./route";

describe("healthz (V9)", () => {
  it("responde sem chamar a API", async () => {
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    const response = GET();
    expect(response.status).toBe(200);
    expect(await response.text()).toBe("ok");
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(fetch).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });
});
