import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createTranslator, NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Header } from "@/components/Header";
import { ApiExternaError, ERROR_CODES, type Account } from "@/lib/identity/apiExterna";

import messages from "../../../messages/pt-BR.json";
import { AccountPanel } from "./AccountPanel";
import ContaPage from "./page";

const server = vi.hoisted(() => ({ session: null as unknown, account: vi.fn(), refresh: false }));
vi.mock("next/headers", () => ({ cookies: async () => ({ get: () => undefined }) }));
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("404");
  },
  redirect: (url: string) => {
    throw new Error(`redirect:${url}`);
  },
  usePathname: () => "/",
  useRouter: () => ({ push: () => {} }),
}));
vi.mock("next-intl/server", () => ({
  getTranslations: async (namespace: "conta") => createTranslator({ locale: "pt-BR", messages, namespace }),
}));
vi.mock("@/lib/identity/config", () => ({
  identityEnabled: () => process.env.ODB_IDENTITY_ENABLED === "true",
  identityConfig: () => ({}),
}));
vi.mock("@/lib/identity/session", () => ({
  sessionCookie: () => "odb_sessao",
  readSession: async () => server.session,
  needsRefresh: () => server.refresh,
}));
vi.mock("@/lib/identity/apiExterna", async (original) => ({
  ...(await original<typeof import("@/lib/identity/apiExterna")>()),
  getAccount: () => server.account(),
}));

const texts = messages.conta;
const KEY = `odb_novachav_${"k".repeat(43)}`;
const ACTIVE = {
  prefix: "abcdefgh",
  label: "Planilha",
  created_at: "2026-12-01T12:00:00Z",
  expires_at: "2027-12-01T12:00:00Z",
  revoked_at: null,
  last_used_at: null,
  state: "active" as const,
};
const account = (patch: Partial<Account> = {}): Account => ({
  email: "pessoa@exemplo.org",
  display_name: "Pessoa Convidada",
  plan: "piloto",
  status: "ativa",
  terms: { required_version: null, accepted_version: null },
  quotas: { requests_per_minute: 30, burst: 5, requests_per_day: 2000, rows_per_day: 500000 },
  usage_today: { requests: 12, rows: 3400 },
  keys: [ACTIVE],
  ...patch,
});

const wrap = (ui: React.ReactNode) =>
  render(
    <NextIntlClientProvider locale="pt-BR" messages={messages} timeZone="America/Sao_Paulo">
      {ui}
    </NextIntlClientProvider>,
  );
const panel = (initial = account()) => wrap(<AccountPanel initialAccount={initial} contactUrl={null} />);
const page = async (erro?: string) => wrap(await ContaPage({ searchParams: Promise.resolve({ erro }) }));

const answer = (body: unknown, status = 200) => vi.fn().mockImplementation(async () => Response.json(body, { status }));
// O foco é movido num efeito, depois do commit que o findBy* já enxerga: é preciso esperar.
const focused = (element: () => Element | null) => waitFor(() => expect(document.activeElement).toBe(element()));
const submit = () => {
  fireEvent.change(screen.getByLabelText(texts.create.label), { target: { value: "Power BI" } });
  fireEvent.click(screen.getByRole("button", { name: texts.create.submit }));
};

beforeEach(() => {
  vi.stubEnv("ODB_IDENTITY_ENABLED", "true");
  server.session = { at: "t" };
  server.refresh = false;
  server.account.mockReset().mockResolvedValue(account());
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe("painel da conta", () => {
  it("mostra plano, quotas e uso de hoje", () => {
    panel();
    expect(screen.getByText("12 de 2.000")).toBeTruthy();
    expect(screen.getByText("3.400 de 500.000")).toBeTruthy();
    expect(screen.getByText("30 requisições (rajada de 5)")).toBeTruthy();
  });

  it("mostra nome e e-mail, e o e-mail uma vez só quando o nome é o próprio e-mail", () => {
    panel();
    expect(screen.getByText("Pessoa Convidada")).toBeTruthy();
    expect(screen.getByText("pessoa@exemplo.org")).toBeTruthy();
    cleanup();
    panel(account({ display_name: "pessoa@exemplo.org" }));
    expect(screen.getAllByText("pessoa@exemplo.org")).toHaveLength(1);
  });

  it("criar mostra a chave uma vez, leva o foco a ela e não a guarda em lugar nenhum", async () => {
    const created = { prefix: "novachav", key: KEY, expires_at: "2027-12-27T12:00:00Z" };
    const updated = account({ keys: [ACTIVE, { ...ACTIVE, prefix: "novachav", label: "Power BI" }] });
    const fetch = answer({ created, account: updated }, 201);
    vi.stubGlobal("fetch", fetch);
    const writes = vi.spyOn(Storage.prototype, "setItem");
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    panel();
    submit();

    const group = await screen.findByRole("group", { name: "Chave “Power BI” criada" });
    await focused(() => group);
    const warning = document.getElementById(group.getAttribute("aria-describedby")!)!;
    expect(warning.textContent).toBe(texts.created.warning);
    expect(screen.getAllByText(KEY)).toHaveLength(1);
    expect(fetch.mock.calls[0]![0]).toBe("/conta/chaves");
    expect(JSON.parse(fetch.mock.calls[0]![1].body)).toEqual({ label: "Power BI", days: 365 });
    // O formulário sai de cena: uma segunda criação não pode apagar a chave ainda não copiada.
    expect(screen.queryByRole("button", { name: texts.create.submit })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: texts.created.copy }));
    await within(group).findByText(texts.created.copied);
    expect(writeText).toHaveBeenCalledWith(KEY);

    fireEvent.click(screen.getByRole("button", { name: texts.created.done }));
    expect(screen.queryByText(KEY)).toBeNull();
    expect(document.body.innerHTML).not.toContain(KEY);
    expect(writes).not.toHaveBeenCalled();
    expect(document.cookie).not.toContain("odb_");
    expect(window.location.href).not.toContain(KEY);
    expect(screen.getByRole("rowheader", { name: "Power BI" })).toBeTruthy();
  });

  it("sem área de transferência, seleciona a chave e avisa", async () => {
    vi.stubGlobal("fetch", answer({ created: { prefix: "novachav", key: KEY, expires_at: "2027-01-01T00:00:00Z" }, account: null }, 201));
    Object.defineProperty(navigator, "clipboard", { value: { writeText: vi.fn().mockRejectedValue(new Error()) }, configurable: true });
    panel();
    submit();
    await focused(() => document.getElementById("conta-nova"));
    fireEvent.click(screen.getByRole("button", { name: texts.created.copy }));
    expect(await screen.findByText(texts.created.copyFailed)).toBeTruthy();
    expect(window.getSelection()?.toString()).toBe(KEY);
    // A releitura da conta falhou: a chave aparece e a página avisa que a lista está velha.
    expect(screen.getByText(texts.stale, { exact: false })).toBeTruthy();
  });

  it.each([...ERROR_CODES, "outro_codigo"])("o erro %s vira o texto certo", async (code) => {
    vi.stubGlobal("fetch", answer({ error: { code, message: "mensagem interna" } }, 400));
    panel();
    submit();
    const expected = code === "outro_codigo" ? texts.errors.generico : texts.errors[code as (typeof ERROR_CODES)[number]];
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain(expected);
    expect(document.body.textContent).not.toContain("mensagem interna");
    if (code === "token_invalido") {
      expect(within(alert).getByRole("link", { name: texts.signIn }).getAttribute("href")).toBe("/conta/entrar");
      await focused(() => alert);
    }
  });

  it("revogar pede confirmação, devolve o foco ao cancelar e anuncia o resultado", async () => {
    const revoked = account({ keys: [{ ...ACTIVE, state: "revoked", revoked_at: "2026-12-27T12:00:00Z" }] });
    const fetch = answer({ account: revoked });
    vi.stubGlobal("fetch", fetch);
    panel();
    const name = "Revogar a chave Planilha (abcdefgh)";

    fireEvent.click(screen.getByRole("button", { name }));
    await focused(() => document.getElementById("confirmar-abcdefgh"));
    fireEvent.click(screen.getByRole("button", { name: texts.keys.cancel }));
    await focused(() => screen.getByRole("button", { name }));
    expect(fetch).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name }));
    fireEvent.click(screen.getByRole("button", { name: "Confirmar revogação da chave Planilha (abcdefgh)" }));
    await screen.findByText("Chave Planilha revogada.");
    expect(fetch.mock.calls[0]![0]).toBe("/conta/chaves/abcdefgh/revogar");
    expect(screen.getByText(texts.keys.states.revoked)).toBeTruthy();
    expect(screen.queryByRole("button", { name })).toBeNull();
    await focused(() => document.getElementById("conta-chaves"));
  });

  it("revogação recusada mostra o erro e devolve o foco ao botão", async () => {
    vi.stubGlobal("fetch", answer({ error: { code: "chave_nao_encontrada" } }, 404));
    panel();
    const name = "Revogar a chave Planilha (abcdefgh)";
    fireEvent.click(screen.getByRole("button", { name }));
    fireEvent.click(screen.getByRole("button", { name: "Confirmar revogação da chave Planilha (abcdefgh)" }));
    expect((await screen.findByRole("alert")).textContent).toBe(texts.errors.chave_nao_encontrada);
    await focused(() => screen.getByRole("button", { name }));
  });

  it("com termos pendentes, só libera a criação depois do aceite", async () => {
    const fetch = answer({ account: account({ terms: { required_version: "2", accepted_version: "2" } }) });
    vi.stubGlobal("fetch", fetch);
    panel(account({ terms: { required_version: "2", accepted_version: "1" } }));
    expect(screen.getByRole("link", { name: texts.terms.read }).getAttribute("href")).toBe("/termos");
    expect((screen.getByRole("button", { name: texts.create.submit }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("checkbox", { name: "Li e aceito os termos de uso, versão 2" }));
    fireEvent.click(screen.getByRole("button", { name: texts.terms.accept }));
    await screen.findByText(texts.terms.accepted);
    expect(JSON.parse(fetch.mock.calls[0]![1].body)).toEqual({ version: "2" });
    await waitFor(() => expect((screen.getByRole("button", { name: texts.create.submit }) as HTMLButtonElement).disabled).toBe(false));
  });
});

describe("página /conta", () => {
  it("desligada, dá 404", async () => {
    vi.stubEnv("ODB_IDENTITY_ENABLED", "false");
    await expect(ContaPage({ searchParams: Promise.resolve({}) })).rejects.toThrow("404");
    expect(server.account).not.toHaveBeenCalled();
  });

  it("sem sessão, oferece a entrada e explica o erro de login", async () => {
    server.session = null;
    await page("login");
    expect(screen.getByRole("alert").textContent).toBe(texts.errors.login);
    expect(screen.getByRole("link", { name: texts.signIn }).getAttribute("href")).toBe("/conta/entrar");
    expect(screen.getByRole("link", { name: texts.signUp }).getAttribute("href")).toBe("/conta/entrar?cadastro=1");
    expect(server.account).not.toHaveBeenCalled();
  });

  it("com o token perto do vencimento, vai renovar antes de chamar a API", async () => {
    server.refresh = true;
    await expect(ContaPage({ searchParams: Promise.resolve({}) })).rejects.toThrow("redirect:/conta/renovar");
    expect(server.account).not.toHaveBeenCalled();
  });

  it.each(ERROR_CODES)("o erro %s da conta vira o texto certo, com saída", async (code) => {
    server.account.mockRejectedValue(new ApiExternaError(code, 403));
    await page();
    expect(screen.getByRole("alert").textContent).toBe(texts.errors[code]);
    expect(screen.getByRole("button", { name: texts.signOut })).toBeTruthy();
    expect(Boolean(screen.queryByRole("link", { name: texts.signIn }))).toBe(code === "token_invalido");
  });
});

describe("link no cabeçalho", () => {
  const link = () => screen.queryByRole("link", { name: texts.navLink });
  // O alternador de tema consulta a preferência do sistema, que o jsdom não implementa.
  beforeEach(() => {
    vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
  });

  it("aparece com a identidade ligada", async () => {
    const fetch = vi.fn().mockResolvedValue(new Response(null, { status: 204, headers: { "X-ODB-Identidade": "on" } }));
    vi.stubGlobal("fetch", fetch);
    wrap(<Header />);
    await waitFor(() => expect(link()?.getAttribute("href")).toBe("/conta"));
    expect(fetch).toHaveBeenCalledWith("/conta/situacao", { cache: "no-store" });
  });

  it("não aparece com a identidade desligada nem sem resposta", async () => {
    for (const fetch of [vi.fn().mockResolvedValue(new Response(null, { status: 204, headers: { "X-ODB-Identidade": "off" } })), vi.fn().mockResolvedValue(new Response("{}", { status: 404 })), vi.fn().mockRejectedValue(new Error())]) {
      vi.stubGlobal("fetch", fetch);
      wrap(<Header />);
      await waitFor(() => expect(fetch).toHaveBeenCalled());
      expect(link()).toBeNull();
      cleanup();
    }
  });
});
