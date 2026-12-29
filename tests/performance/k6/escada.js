// Teste de capacidade em escada da Vitrine (2026-11-17), com k6. Estende vitrine.js.
// Autorizado pelo mantenedor, contra o próprio servidor doméstico, pela rede local.
//
// Perfil de visita medido num navegador real: HTML do painel, prefetches RSC dos links do
// menu, navegação/metadados, geometria, mapa por região, série do Brasil e tabela dinâmica.
// Parte dos visitantes troca para UF ou município e consulta alguns detalhes. Só usa
// combinações de nível e período que cada KPI publica. O user agent contém "bot", então o
// agregador de métricas (ADR-0027) descarta estas linhas.
//
//   docker run --rm -i --network host -v "$OUT":/out grafana/k6:2.3.0 run \
//     -e BASE=https://vitrine.example -e PERFIL=escada \
//     --out csv=/out/raw.csv.gz --summary-export=/out/resumo.json - < escada.js
//
// PERFIL: escada (10→2000 VUs), borda (25→100, curto), pesadas (rotas sem cache), rajada.
import http from "k6/http";
import { check, sleep } from "k6";
import { Counter } from "k6/metrics";

const BASE = __ENV.BASE;
if (!BASE) throw new Error("defina BASE com a URL da origem antes de executar o teste");
const PERFIL = __ENV.PERFIL || "escada";
const UA = "Mozilla/5.0 (compatible; odb-loadtest-bot/2026-11; k6)";

const RAMPA = __ENV.RAMPA || "30s";
const PLATO = __ENV.PLATO || "2m";
const degrau = (alvo) => [
  { duration: RAMPA, target: alvo },
  { duration: PLATO, target: alvo },
];
const PERFIS = {
  escada: {
    executor: "ramping-vus",
    startVUs: 0,
    // Alvos padrão, ou a lista de ALVOS="2,5,8,..." para refinar o joelho.
    stages: (__ENV.ALVOS ? __ENV.ALVOS.split(",").map(Number) : [10, 50, 100, 200, 400, 700, 1000, 1500, 2000])
      .flatMap(degrau)
      .concat([{ duration: "30s", target: 0 }]),
    gracefulRampDown: "30s",
    exec: "visita",
  },
  borda: {
    executor: "ramping-vus",
    startVUs: 0,
    stages: [25, 50, 100].flatMap(degrau).concat([{ duration: "20s", target: 0 }]),
    gracefulRampDown: "20s",
    exec: "visita",
  },
  pesadas: {
    executor: "constant-vus",
    vus: Number(__ENV.VUS || 12),
    duration: __ENV.DURACAO || "3m",
    exec: "pesadas",
  },
  rajada: {
    executor: "constant-vus",
    vus: Number(__ENV.VUS || 4),
    duration: __ENV.DURACAO || "90s",
    exec: "rajada",
  },
};

export const options = {
  scenarios: { [PERFIL]: PERFIS[PERFIL] },
  thresholds: {
    // Interrompe a escada se a falha passar de 30% (já saturado; nada mais a aprender).
    http_req_failed: [
      { threshold: "rate<0.30", abortOnFail: PERFIL === "escada", delayAbortEval: "3m" },
    ],
  },
  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "p(99)", "max"],
  discardResponseBodies: true,
  userAgent: UA,
};

const falhaHttp = new Counter("falha_http");
const recusaEsperada = new Counter("recusa_esperada");
const resposta503 = new Counter("resposta_503");
const P = { timeout: "30s" };
const sorteio = (lista) => lista[Math.floor(Math.random() * lista.length)];
const UFS = [11, 12, 13, 14, 15, 16, 17, 21, 22, 23, 24, 25, 26, 27, 28, 29, 31, 32, 33, 35, 41, 42, 43, 50, 51, 52, 53];

function origem503(r) {
  const corpo = r.body || "";
  if (
    corpo.includes("<h1>Portal temporariamente indisponível</h1>") ||
    corpo.includes("<h1>Manutenção em andamento</h1>")
  ) return "caddy_indisponivel";

  let codigo;
  try {
    codigo = r.json()?.error?.code;
  } catch {
    return "outro_503";
  }
  if (codigo === "service_unavailable") return "caddy_indisponivel";
  if (codigo === "busy" && /^\d+$/.test(r.headers["Retry-After"]?.trim() || "")) {
    return "api_ocupada";
  }
  return "outro_503";
}

function medir(r, tags) {
  const { status } = r;
  if (status === 503) resposta503.add(1, { ...tags, origem_503: origem503(r) });
  if (status >= 500 || status === 0) falhaHttp.add(1, tags);
  if (status === 422 || status === 413) recusaEsperada.add(1, tags);
  return r;
}

function get(url, params) {
  // O k6 precisa reter o corpo para identificar a origem do 503.
  return medir(http.get(url, { ...params, responseType: "text" }), params.tags);
}

function api(caminho, nome, extra = {}) {
  return get(`${BASE}/odb-api/${caminho}`, {
    ...P,
    headers: { "Accept-Encoding": "gzip, zstd", ...(extra.headers || {}) },
    tags: { name: nome, tipo: "api" },
  });
}
function pagina(caminho, nome) {
  return get(`${BASE}${caminho}`, {
    ...P,
    headers: { "Accept-Encoding": "gzip, zstd" },
    tags: { name: nome, tipo: "pagina" },
  });
}
function prefetch(caminho) {
  return get(`${BASE}${caminho}?_rsc=${Math.random().toString(36).slice(2, 7)}`, {
    ...P,
    headers: { Rsc: "1", "Next-Router-Prefetch": "1", "Accept-Encoding": "gzip, zstd" },
    tags: { name: "prefetch_rsc", tipo: "pagina" },
  });
}

// A navegação completa (~140 MB) não passa pelo portal (bloqueada no /odb-api, 14/12/2026):
// o setup lê o índice leve e a ficha de uma amostra de KPIs, como o painel faz.
const AMOSTRA = Number(__ENV.AMOSTRA || 300);

function fichasDaAmostra(prefixo) {
  const indice = get(`${prefixo}/portal/index`, { timeout: "60s" }).json();
  const ids = [];
  for (const tema of indice.themes) for (const sub of tema.subthemes) for (const k of sub.kpis) ids.push(k.kpi_id);
  const passo = Math.max(1, Math.floor(ids.length / AMOSTRA));
  const escolhidos = ids.filter((_, i) => i % passo === 0).slice(0, AMOSTRA);
  const respostas = http.batch(
    escolhidos.map((id) => ["GET", `${prefixo}/kpis/${id}`, null, { responseType: "text", timeout: "60s" }]),
  );
  respostas.forEach((r) => medir(r));
  return { release: indice.release_id, fichas: respostas.filter((r) => r.status === 200).map((r) => r.json()) };
}

export function setup() {
  const { release, fichas } = fichasDaAmostra(`${BASE}/odb-api`);
  const kpis = [];
  for (const k of fichas) {
    const pb = k.periods_by_level || {};
    // setup() é serializado em JSON pelo k6: só dados simples sobrevivem. Guardamos o
    // último período publicado por nível num mapa, não numa função.
    const ultimo = {};
    for (const n of k.map_levels || [])
      if (pb[n] && pb[n].length) ultimo[n] = pb[n][pb[n].length - 1];
    kpis.push({
      id: k.kpi_id,
      mapa: k.map_levels || [],
      niveis: k.levels || [],
      ultimo,
      dim: k.dimensions && k.dimensions.length ? k.dimensions[0].classification_id : null,
    });
  }
  return { release, kpis: kpis.filter((k) => k.mapa.length && Object.keys(k.ultimo).length) };
}

export function visita(dados) {
  const k = sorteio(dados.kpis);
  const nivel0 = k.mapa.includes("regiao") ? "regiao" : k.mapa[0];
  const p0 = k.ultimo[nivel0];

  // 1. HTML do painel + prefetch dos links do menu (como o Next faz).
  const r = pagina(`/dashboard?kpi=${k.id}`, "pagina_painel");
  check(r, { "painel 200": (x) => x.status === 200 });
  ["/", "/metricas", "/apoie", "/sobre"].forEach(prefetch);
  sleep(0.3 + Math.random() * 0.7);

  // 2. O painel carrega a busca do catálogo, metadados, geometria, mapa, série e tabela dinâmica.
  get(`${BASE}/catalogo/${dados.release}/search.json`, {
    tags: { name: "catalogo_busca", tipo: "api" },
  });
  api(`kpis/${k.id}`, "kpi");
  api(`geometries/${nivel0}`, "geometria");
  const m = api(`kpis/${k.id}/map?level=${nivel0}&period=${p0}`, "mapa");
  check(m, { "mapa 200": (x) => x.status === 200 });
  api(`kpis/${k.id}/series?geography=brasil:1`, "serie");
  api(
    `kpis/${k.id}/pivot?level=${nivel0}&rows=territorio&cols=periodo&periods=${p0}`,
    "pivot",
  );

  // 3. Parte dos visitantes troca de nível e abre detalhes.
  sleep(1 + Math.random() * 2);
  if (k.mapa.includes("uf") && Math.random() < 0.6) {
    const pu = k.ultimo["uf"];
    api(`kpis/${k.id}/map?level=uf&period=${pu}`, "mapa_uf");
    if (k.dim && k.niveis.includes("uf")) {
      for (let i = 0; i < 3; i++) {
        sleep(0.4 + Math.random());
        api(
          `kpis/${k.id}/detail?geography=uf:${sorteio(UFS)}&dimensions=${k.dim}&period=${pu}`,
          "detalhe",
        );
      }
    }
  } else if (k.mapa.includes("municipio") && Math.random() < 0.5) {
    api(`geometries/municipio`, "geometria_mun");
    api(`kpis/${k.id}/map?level=municipio&period=${k.ultimo["municipio"]}`, "mapa_mun");
  }
  sleep(2 + Math.random() * 3);
}

// Só rotas que hoje não passam pelo cache de respostas, para medir o pior caso.
export function pesadas(dados) {
  const k = sorteio(dados.kpis);
  const e = Math.random();
  if (e < 0.35) {
    api(`kpis/${k.id}/pivot?level=uf&rows=territorio&cols=periodo`, "pivot_uf_todos");
  } else if (e < 0.6) {
    api(`kpis/${k.id}/history?geography=brasil:1`, "history_br");
  } else if (e < 0.8 && k.mapa.includes("municipio")) {
    api(`kpis/${k.id}/map?level=municipio&period=${k.ultimo["municipio"]}`, "mapa_mun");
  } else {
    api(`geometries/municipio`, "geometria_mun");
  }
}

export function rajada(dados) {
  const k = sorteio(dados.kpis);
  const nivel = k.mapa.includes("regiao") ? "regiao" : k.mapa[0];
  api(`kpis/${k.id}/map?level=${nivel}&period=${k.ultimo[nivel]}`, "rajada");
}
