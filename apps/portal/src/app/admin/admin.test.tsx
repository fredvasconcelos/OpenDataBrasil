import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createFormatter, createTranslator, NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AdminApiError } from "@/lib/admin/api";

import messages from "../../../messages/pt-BR.json";
import AuditPage from "./auditoria/page";
import AccountPage from "./contas/[id]/page";
import AdminLayout from "./layout";
import AccountsPage from "./page";
import PlansPage from "./planos/page";
import UsagePage from "./uso/page";

const server = vi.hoisted(() => ({
  session: null as unknown,
  refresh: false,
  refreshRouter: vi.fn(),
  getUser: vi.fn(),
  listAccounts: vi.fn(),
  listKeys: vi.fn(),
  listAudit: vi.fn(),
  listUsage: vi.fn(),
  getPlans: vi.fn(),
}));
vi.mock("next/headers", () => ({ cookies: async () => ({ get: () => undefined }) }));
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("404");
  },
  redirect: (url: string) => {
    throw new Error(`redirect:${url}`);
  },
  useRouter: () => ({ refresh: server.refreshRouter }),
}));
vi.mock("next-intl/server", () => ({
  getTranslations: async (namespace: "admin") => createTranslator({ locale: "pt-BR", messages, namespace }),
  getFormatter: async () => createFormatter({ locale: "pt-BR", timeZone: "America/Sao_Paulo" }),
}));
vi.mock("@/lib/admin/config", () => ({
  adminEnabled: () => process.env.ODB_PORTAL_ADMIN_ENABLED === "true",
  adminConfig: () => ({}),
  ADMIN_CLIENT: { id: "odb-admin", callbackPath: "/admin/retorno" },
}));
vi.mock("@/lib/identity/session", () => ({
  sessionCookie: () => "odb_admin_sessao",
  readSession: async () => server.session,
  needsRefresh: () => server.refresh,
  clearSession: () => {},
  writeSession: async () => {},
  refreshSession: async () => null,
  PORTAL_SESSION: {},
}));
vi.mock("@/lib/admin/api", async (original) => ({
  ...(await original<typeof import("@/lib/admin/api")>()),
  getUser: () => server.getUser(),
  listAccounts: () => server.listAccounts(),
  listKeys: () => server.listKeys(),
  listAudit: (_c: unknown, _t: string, limit: number) => server.listAudit(limit),
  listUsage: () => server.listUsage(),
  getPlans: () => server.getPlans(),
}));

const texts = messages.admin;
const ACCOUNT = { account_id: "c1", email: "ana@exemplo.org", display_name: "Ana", plan: "piloto", status: "ativa", created_at: "2026-12-01T12:00:00Z", active_keys: 1 };
const SUSPENDED = { ...ACCOUNT, account_id: "c2", email: "bia@exemplo.org", display_name: "Bia", status: "suspensa", active_keys: 0 };
const KEY_ROW = { prefix: "abcdefgh", email: ACCOUNT.email, label: "Planilha", created_at: "2026-12-01T12:00:00Z", expires_at: "2099-01-01T00:00:00Z", revoked_at: null, revoked_reason: null, last_used_at: null };
const PLANS = {
  plans: [{ name: "piloto", description: "Convidados", requests_per_minute: 30, burst: 5, requests_per_day: 2000, rows_per_day: 500000 }, { name: "padrao", description: "Cadastro", requests_per_minute: 20, burst: 5, requests_per_day: 1000, rows_per_day: 100000 }],
  global: { requests_per_minute: 300, requests_per_day: 100000, expensive_concurrent: 2 },
};
const NEW_KEY = `odb_novachav_${"k".repeat(43)}`;

const wrap = (ui: React.ReactNode) =>
  render(
    <NextIntlClientProvider locale="pt-BR" messages={messages} timeZone="America/Sao_Paulo">
      {ui}
    </NextIntlClientProvider>,
  );
const query = (q: Record<string, string> = {}) => ({ searchParams: Promise.resolve(q) });
const account = (id = "c1", q: Record<string, string> = {}) => AccountPage({ params: Promise.resolve({ id }), ...query(q) });

beforeEach(() => {
  vi.stubEnv("ODB_PORTAL_ADMIN_ENABLED", "true");
  server.session = { at: "t" };
  server.refresh = false;
  server.refreshRouter.mockReset();
  server.getUser.mockReset().mockResolvedValue({ username: "mantenedor", email: "m@exemplo.org", roles: ["odb-admin"] });
  server.listAccounts.mockReset().mockResolvedValue([ACCOUNT, SUSPENDED]);
  server.listKeys.mockReset().mockResolvedValue([KEY_ROW, { ...KEY_ROW, prefix: "bcdefghi", label: "Antiga", revoked_at: "2026-12-10T00:00:00Z", revoked_reason: "vazou" }]);
  server.listUsage.mockReset().mockResolvedValue([
    { day: "2026-12-01", email: ACCOUNT.email, requests: 10, rows: 100 },
    { day: "2026-12-02", email: ACCOUNT.email, requests: 5, rows: 50 },
    { day: "2026-12-02", email: SUSPENDED.email, requests: 40, rows: 1 },
  ]);
  server.getPlans.mockReset().mockResolvedValue(PLANS);
  server.listAudit.mockReset().mockResolvedValue([{ event_id: 1, at: "2026-12-01T12:00:00Z", actor: "admin:mantenedor", action: "conta_criada", email: ACCOUNT.email, prefix: null, detail: { plan: "piloto" } }]);
});
afterEach(() => {
  cleanup();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe("telas de /admin", () => {
  it("desligada, o layout e todas as telas dão 404 sem chamar a API", async () => {
    vi.stubEnv("ODB_PORTAL_ADMIN_ENABLED", "false");
    expect(() => AdminLayout({ children: null })).toThrow("404");
    for (const page of [() => AccountsPage(query()), () => account(), () => UsagePage(query()), () => PlansPage(query()), () => AuditPage(query())]) {
      await expect(page()).rejects.toThrow("404");
    }
    expect(server.getUser).not.toHaveBeenCalled();
  });

  it("sem sessão mostra só a entrada, com o erro do login", async () => {
    server.session = null;
    wrap(await AccountsPage(query({ erro: "segundo_fator", aviso: "conta_criada" })));
    expect(screen.getByRole("link", { name: texts.signIn }).getAttribute("href")).toBe("/admin/entrar");
    expect(screen.getByRole("alert").textContent).toBe(texts.errors.segundo_fator);
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.queryByText(texts.notices.conta_criada)).toBeNull();
    expect(server.listAccounts).not.toHaveBeenCalled();
  });

  it("perto do vencimento, pede a renovação e guarda a tela", async () => {
    server.refresh = true;
    await expect(account()).rejects.toThrow("redirect:/admin/renovar?volta=%2Fadmin%2Fcontas%2Fc1");
  });

  it("falha da API vira texto, com tentar de novo e sair", async () => {
    server.listAccounts.mockRejectedValue(new AdminApiError("indisponivel", 502));
    wrap(await AccountsPage(query()));
    expect(screen.getByRole("alert").textContent).toBe(texts.errors.indisponivel);
    expect(screen.getByRole("link", { name: texts.retry }).getAttribute("href")).toBe("/admin");
    expect(screen.getByRole("button", { name: texts.signOut })).toBeTruthy();
  });

  it("lista contas, com suspender e reativar confirmados na linha e criação por POST", async () => {
    const { container } = wrap(await AccountsPage(query({ aviso: "plano_alterado", erro: "<b>" })));
    expect(screen.getByText(texts.notices.plano_alterado)).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("link", { name: "Ana" }).getAttribute("href")).toBe("/admin/contas/c1");
    const forms = [...container.querySelectorAll('form[action="/admin/acoes/situacao"]')];
    expect(forms.map((f) => Object.fromEntries(new FormData(f as HTMLFormElement)))).toEqual([
      { email: ACCOUNT.email, status: "suspensa", volta: "/admin", reason: "" },
      { email: SUSPENDED.email, status: "ativa", volta: "/admin", reason: "" },
    ]);
    expect(forms.every((f) => f.getAttribute("method") === "post")).toBe(true);
    // A confirmação começa fechada: o botão só aparece depois de abrir.
    expect([...container.querySelectorAll("details")].every((d) => !d.open)).toBe(true);
    expect(container.querySelector('form[action="/admin/acoes/conta"]')).toBeTruthy();
    expect([...screen.getByLabelText<HTMLSelectElement>(texts.create.plan).options].map((o) => o.value)).toEqual(["piloto", "padrao"]);
  });

  it("conta: chaves, revogação com motivo, uso só dela e e-mail fora da URL", async () => {
    const { container } = wrap(await account());
    const revokeForms = container.querySelectorAll('form[action="/admin/acoes/revogar"]');
    expect(revokeForms).toHaveLength(1);
    expect(Object.fromEntries(new FormData(revokeForms[0] as HTMLFormElement))).toEqual({ prefix: "abcdefgh", volta: "/admin/contas/c1", reason: "" });
    expect(screen.getByText("vazou")).toBeTruthy();
    const usage = screen.getByRole("table", { name: texts.usage.accountTitle });
    expect(within(usage).getAllByRole("rowheader").map((th) => th.textContent)).toEqual(["02/12/2026", "01/12/2026"]);
    for (const link of container.querySelectorAll("a[href]")) expect(link.getAttribute("href")).not.toContain("@");
  });

  it("conta inexistente e conta suspensa", async () => {
    wrap(await account("nada"));
    expect(screen.getByRole("alert").textContent).toContain(texts.errors.conta_inexistente);
    expect(server.listKeys).not.toHaveBeenCalled();
    cleanup();
    wrap(await account("c2"));
    expect(screen.getByText(texts.issue.blocked)).toBeTruthy();
    expect(screen.queryByRole("button", { name: texts.issue.submit })).toBeNull();
  });

  it("emite a chave, mostra uma vez com foco e relê a lista", async () => {
    const fetch = vi.fn().mockResolvedValue(Response.json({ created: { prefix: "novachav", key: NEW_KEY, expires_at: "2027-12-01T00:00:00Z" } }, { status: 201 }));
    vi.stubGlobal("fetch", fetch);
    wrap(await account());
    fireEvent.change(screen.getByLabelText(texts.issue.label), { target: { value: "Power BI" } });
    fireEvent.click(screen.getByRole("button", { name: texts.issue.submit }));
    const card = await screen.findByRole("group", { name: /Power BI/ });
    expect(card.textContent).toContain(NEW_KEY);
    await waitFor(() => expect(document.activeElement).toBe(card));
    expect(server.refreshRouter).toHaveBeenCalledTimes(1);
    expect(JSON.parse(String(fetch.mock.calls[0]![1].body))).toEqual({ email: ACCOUNT.email, label: "Power BI", days: 365 });
    fireEvent.click(screen.getByRole("button", { name: texts.issue.done }));
    expect(screen.queryByText(NEW_KEY)).toBeNull();
  });

  it("uso soma por conta, da que mais pediu para a que menos pediu", async () => {
    wrap(await UsagePage(query()));
    const rows = screen.getAllByRole("row").slice(1).map((r) => [...r.children].map((c) => c.textContent));
    expect(rows).toEqual([
      [SUSPENDED.email, "1", "40", "1"],
      [ACCOUNT.email, "2", "15", "150"],
    ]);
  });

  it("planos e teto global são só leitura", async () => {
    const { container } = wrap(await PlansPage(query()));
    expect(screen.getByText("Convidados")).toBeTruthy();
    expect(screen.getAllByText("100.000")).toHaveLength(2);
    expect(container.querySelectorAll('form:not([action="/admin/sair"])')).toHaveLength(0);
  });

  it("auditoria pede 50 por padrão e 200 quando escolhido; outro valor vira 50", async () => {
    for (const [limite, limit] of [[undefined, 50], ["200", 200], ["9999", 50]] as const) {
      server.listAudit.mockClear();
      wrap(await AuditPage({ searchParams: Promise.resolve({ limite }) }));
      expect(server.listAudit).toHaveBeenCalledWith(limit);
      expect(screen.getByText('{"plan":"piloto"}')).toBeTruthy();
      cleanup();
    }
  });
});
