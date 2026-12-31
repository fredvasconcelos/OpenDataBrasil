import type { Metadata } from "next";
import Link from "next/link";
import { getTranslations } from "next-intl/server";
import type { ReactNode } from "react";

import { Callout } from "@/components/docs/Callout";
import { CodeBlock } from "@/components/docs/CodeBlock";
import { CodeTabs, type CodeSample } from "@/components/docs/CodeTabs";
import { DocsLayout } from "@/components/docs/DocsLayout";
import { EndpointList } from "@/components/docs/EndpointList";
import { License } from "@/components/License";
import { apiRoutes } from "@/lib/apiRoutes";
import { LICENSE_URLS } from "@/lib/licenses";
import externalOpenApi from "@/lib/openapi-externa.json";

import { EXPORT_SAMPLES, FLAT_QUERY, FLAT_SAMPLES, tableSamples } from "./examples";
import { PowerQuerySteps } from "./PowerQuerySteps";

export const dynamic = "force-static";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("apiDocs");
  return { title: t("metaTitle"), description: t("description") };
}

const API = "https://api.opendatabrasil.org";
const SWAGGER = `${API}/docs`;
const ROUTES = apiRoutes(externalOpenApi, SWAGGER);
const PYTHON_DOWNLOAD = "/downloads/opendatabrasil_api.py";

// Só rotas que existem em tests/contracts/openapi-externa.json.
const FIRST_CALL: CodeSample[] = [
  {
    language: "curl",
    code: `curl -H "Authorization: Bearer $ODB_CHAVE" ${API}/api/v1/release`,
  },
  {
    language: "python",
    code: `import os

import requests

resposta = requests.get(
    "${API}/api/v1/release",
    headers={"Authorization": f"Bearer {os.environ['ODB_CHAVE']}"},
    timeout=30,
)
resposta.raise_for_status()
print(resposta.json()["release_id"])`,
  },
  {
    language: "r",
    code: `library(httr2)

resposta <- request("${API}/api/v1/release") |>
  req_auth_bearer_token(Sys.getenv("ODB_CHAVE")) |>
  req_perform()

resp_body_json(resposta)$release_id`,
  },
];

const PAGE_CALL = `curl -i -H "Authorization: Bearer $ODB_CHAVE" \\
  "${API}/api/v1/indicators?limit=100&offset=100"`;

const ERROR_BODY = `{"error": {"code": "quota_excedida", "message": "Quota excedida."}}`;

const HEADERS = [
  ["RateLimit-Limit", "limit"],
  ["RateLimit-Remaining", "remaining"],
  ["RateLimit-Reset", "reset"],
  ["X-ODB-Quota-Day-Remaining", "dayRequests"],
  ["X-ODB-Rows-Day-Remaining", "dayRows"],
  ["Retry-After", "retryAfter"],
] as const;

// Conferidos em apps/api/src/odb_api/errors.py, external/service.py e external/account.py.
const ERRORS = [
  ["400", "chave_na_url, rejected", "e400"],
  ["401", "nao_autorizado", "e401"],
  ["404", "not_found, not_in_release", "e404"],
  ["413", "resposta_grande, too_large", "e413"],
  ["422", "invalid_request, semantic_rule", "e422"],
  ["429", "quota_excedida", "e429"],
  ["500", "erro_interno", "e500"],
  ["503", "ocupado, busy, release_unavailable, catalog_unavailable", "e503"],
  ["504", "timeout", "e504"],
  [
    "401, 403, 404, 409, 503",
    "token_invalido, email_nao_verificado, sem_conta, conta_vinculada_a_outro, conta_suspensa, chave_nao_encontrada, termos_divergentes, termos_pendentes, limite_de_chaves, plano_indisponivel",
    "account",
  ],
] as const;

const SECTIONS = [
  ["inicio-rapido", "quickstart"],
  ["autenticacao-e-quotas", "auth"],
  ["release", "release"],
  ["paginacao-e-erros", "paging"],
  ["rotas", "routes"],
  ["o-que-vem-no-pacote", "package"],
  ["power-bi", "powerBi"],
  ["excel-python-r", "tools"],
  ["termos-e-licencas", "terms"],
] as const;

function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section id={id} className="docs-section" aria-labelledby={`${id}-titulo`}>
      <h2 id={`${id}-titulo`}>{title}</h2>
      {children}
    </section>
  );
}

// Documentação da API externa (ADR-0066, DS 2.30). Página estática: nada aqui depende de
// sessão nem da API, e as quotas de cada pessoa ficam em "Minhas chaves" (/conta).
export default async function ApiDocsPage() {
  const t = await getTranslations("apiDocs");
  const tags = {
    code: (chunks: ReactNode) => <code>{chunks}</code>,
    strong: (chunks: ReactNode) => <strong>{chunks}</strong>,
    // Rotas de sessão e a própria /conta: <a> comum, sem pré-carregamento do Next.
    entrar: (chunks: ReactNode) => <a href="/conta/entrar">{chunks}</a>,
    conta: (chunks: ReactNode) => <a href="/conta">{chunks}</a>,
    termos: (chunks: ReactNode) => <Link href="/termos">{chunks}</Link>,
    sobre: (chunks: ReactNode) => <Link href="/sobre#fontes">{chunks}</Link>,
    pacoteBi: (chunks: ReactNode) => <a href="#pacote-bi">{chunks}</a>,
    conexaoBi: (chunks: ReactNode) => <a href="#conexao-direta">{chunks}</a>,
    paginacao: (chunks: ReactNode) => <a href="#paginacao-e-erros">{chunks}</a>,
  };
  const rich = (key: Parameters<typeof t.rich>[0]) => t.rich(key, tags);
  const title = (key: (typeof SECTIONS)[number][1]) => t(`${key}.title`);
  const sections = SECTIONS.map(([id, key]) => ({ id, title: title(key) }));

  return (
    <main className="page page-wide docs-page">
      <section className="page-intro">
        <h1>{t("title")}</h1>
        <p className="lead">{t("lead")}</p>
      </section>

      <DocsLayout sections={sections}>
        <Section id="inicio-rapido" title={title("quickstart")}>
          <p>{t("quickstart.intro")}</p>
          <ol>
            <li>{rich("quickstart.account")}</li>
            <li>{rich("quickstart.terms")}</li>
            <li>{rich("quickstart.key")}</li>
            <li>{rich("quickstart.call")}</li>
          </ol>
          <p>{rich("quickstart.env")}</p>
          <CodeBlock language="shell" code={t.raw("quickstart.shellEnv")} />
          <CodeBlock language="powershell" code={t.raw("quickstart.powerShellEnv")} />
          <CodeTabs label={t("quickstart.tabs")} samples={FIRST_CALL} />
          <Callout>
            <p>{rich("quickstart.windows")}</p>
          </Callout>
        </Section>

        <Section id="autenticacao-e-quotas" title={title("auth")}>
          <p>{rich("auth.bearer")}</p>
          <CodeBlock language="shell" code={`Authorization: Bearer $ODB_CHAVE`} />
          <Callout kind="danger">
            <p>{rich("auth.url")}</p>
          </Callout>
          <h3>{t("auth.quotasTitle")}</h3>
          <p>{rich("auth.quotas")}</p>
          <h3>{t("auth.headersTitle")}</h3>
          <p>{t("auth.headersIntro")}</p>
          <dl className="docs-defs">
            {HEADERS.map(([header, key]) => (
              <div key={header}>
                <dt>
                  <code>{header}</code>
                </dt>
                <dd>{t(`auth.headers.${key}`)}</dd>
              </div>
            ))}
          </dl>
          <h3>{t("auth.revokeTitle")}</h3>
          <p>{rich("auth.revoke")}</p>
        </Section>

        <Section id="release" title={title("release")}>
          <p>{rich("release.what")}</p>
          <p>{rich("release.header")}</p>
          <CodeBlock language="curl" code={FIRST_CALL[0]!.code} />
          <p>{rich("release.cite")}</p>
          <Callout kind="warning">
            <p>{t("release.noPin")}</p>
          </Callout>
        </Section>

        <Section id="paginacao-e-erros" title={title("paging")}>
          <h3>{t("paging.pagingTitle")}</h3>
          <p>{t("paging.intro")}</p>
          <ul>
            <li>{rich("paging.indicators")}</li>
            <li>{rich("paging.table")}</li>
            <li>{rich("paging.query")}</li>
            <li>{rich("paging.contas")}</li>
          </ul>
          <CodeBlock language="curl" code={PAGE_CALL} />
          <h3>{t("paging.errorsTitle")}</h3>
          <p>{rich("paging.errorFormat")}</p>
          <CodeBlock language="json" code={ERROR_BODY} />
          <div className="docs-table" tabIndex={0} role="group" aria-label={t("paging.tableLabel")}>
            <table>
              <thead>
                <tr>
                  <th scope="col">{t("paging.columns.status")}</th>
                  <th scope="col">{t("paging.columns.code")}</th>
                  <th scope="col">{t("paging.columns.meaning")}</th>
                </tr>
              </thead>
              <tbody>
                {ERRORS.map(([status, codes, key]) => (
                  <tr key={status}>
                    <th scope="row">{status}</th>
                    <td>
                      <code>{codes}</code>
                    </td>
                    <td>{rich(`paging.errors.${key}`)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Section>

        <Section id="rotas" title={title("routes")}>
          <p>{t("routes.text")}</p>
          <p>
            <a className="btn-outline" href={SWAGGER}>
              {t("routes.interactive")}
            </a>
          </p>
          <EndpointList groups={ROUTES} />
        </Section>

        <Section id="o-que-vem-no-pacote" title={title("package")}>
          <p>{rich("package.intro")}</p>
          <ul>
            {(["readme", "data", "workbook", "json", "sums"] as const).map((item) => (
              <li key={item}>{rich(`package.${item}`)}</li>
            ))}
          </ul>
          {(["model", "alias", "contas", "flat"] as const).map((item) => (
            <p key={item}>{rich(`package.${item}`)}</p>
          ))}
        </Section>

        <Section id="power-bi" title={title("powerBi")}>
          <h3 id="modelo-pbit">{t("powerBi.model.title")}</h3>
          <p>{t("powerBi.model.intro")}</p>
          <ol>
            {(["download", "server", "credentials", "refresh"] as const).map((step) => (
              <li key={step}>{rich(`powerBi.model.${step}`)}</li>
            ))}
          </ol>
          <h4>{t("powerBi.model.classesTitle")}</h4>
          <ul>
            {(["confirmed", "divergent", "other"] as const).map((item) => (
              <li key={item}>{rich(`powerBi.model.${item}`)}</li>
            ))}
          </ul>
          <h4>{t("powerBi.model.statusTitle")}</h4>
          <ul>
            <li>{rich("powerBi.model.derived")}</li>
            <li>{rich("powerBi.model.partial")}</li>
          </ul>

          <h3 id="conexao-direta">{t("powerBi.direct.title")}</h3>
          <p>{rich("powerBi.direct.portal")}</p>
          <p>{rich("powerBi.direct.buffer")}</p>
          <CodeBlock language="powerquery" code={FLAT_QUERY.code} />
          <PowerQuerySteps />
          <p>{rich("powerBi.direct.privacy")}</p>
          <p>{rich("powerBi.direct.address")}</p>
          <p>{rich("powerBi.direct.columns")}</p>
          <Callout kind="warning">
            <p>{rich("powerBi.direct.totals")}</p>
          </Callout>
          <p>{rich("powerBi.direct.oneCut")}</p>
          <p>{rich("powerBi.direct.limit")}</p>
          <Callout kind="danger">
            <p>{rich("powerBi.keyWarning")}</p>
          </Callout>
          <Callout>
            <p>{rich("powerBi.quotaWarning")}</p>
          </Callout>

          <Callout kind="warning">
            <p>{t("powerBi.validationWarning")}</p>
          </Callout>
          <h4>{t("powerBi.schedule.title")}</h4>
          <ol>
            <li>{rich("powerBi.schedule.credentials")}</li>
            <li>{rich("powerBi.schedule.connectionTest")}</li>
          </ol>
          <Callout>
            <p>{rich("powerBi.mac")}</p>
          </Callout>

          <h3 id="pacote-bi">{t("powerBi.package.title")}</h3>
          <ol>
            <li>{rich("powerBi.package.export")}</li>
            <li>{rich("powerBi.package.extract")}</li>
            <li>{rich("powerBi.package.import")}</li>
            <li>{rich("powerBi.package.types")}</li>
            <li>{rich("powerBi.package.relations")}</li>
          </ol>
          <p>{rich("powerBi.package.limit")}</p>
          <Callout kind="warning">
            <p>{rich("powerBi.package.combine")}</p>
          </Callout>
        </Section>

        <Section id="excel-python-r" title={title("tools")}>
          <h3>{t("tools.excel.title")}</h3>
          <p>{rich("tools.excel.windows")}</p>
          <p>{rich("tools.excel.mac")}</p>

          <h3>{t("tools.scripts.title")}</h3>
          <p>{rich("tools.scripts.setup")}</p>
          <p>
            <a className="btn-outline" href={PYTHON_DOWNLOAD} download>
              {t("tools.scripts.download")}
            </a>
          </p>
          <h4>{t("tools.scripts.flatTitle")}</h4>
          <p>{rich("tools.scripts.flat")}</p>
          <CodeTabs label={t("tools.scripts.flatTitle")} samples={FLAT_SAMPLES} />
          <h4>{t("tools.scripts.tableTitle")}</h4>
          <p>{rich("tools.scripts.table")}</p>
          <CodeTabs
            label={t("tools.scripts.tableTitle")}
            samples={tableSamples({
              dailyQuota: t("tools.scripts.dailyQuota"),
              incompletePage: t("tools.scripts.incompletePage"),
            })}
          />
          <h4>{t("tools.scripts.exportTitle")}</h4>
          <p>{rich("tools.scripts.export")}</p>
          <CodeTabs
            label={t("tools.scripts.exportTitle")}
            samples={EXPORT_SAMPLES}
          />
        </Section>

        <Section id="termos-e-licencas" title={title("terms")}>
          <p>{rich("terms.use")}</p>
          <p>{rich("terms.licenses")}</p>
          <ul>
            {Object.keys(LICENSE_URLS).map((id) => (
              <li key={id}>
                <License id={id} />
              </li>
            ))}
          </ul>
        </Section>
      </DocsLayout>
    </main>
  );
}
