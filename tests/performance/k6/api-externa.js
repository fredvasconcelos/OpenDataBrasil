// Ensaio de carga da API externa (modo "externa", ADR-0066, E2), com k6.
//
// Autentica cada usuário virtual (VU) com uma chave pessoal odb_ no cabeçalho
// Authorization: Bearer <chave>, respeita Retry-After e diferencia recusas
// esperadas (429 com Retry-After, 503 com Retry-After de consulta cara e 503 "busy" com
// Retry-After do motor em qualquer rota) de
// erros reais (5xx sem Retry-After, 401/403, timeout, JSON inválido, ZIP vazio
// ou cabeçalhos de quota negativos/crescentes).
//
// Nunca imprime chaves completas: nos logs aparece apenas o prefixo de 8 caracteres.
//
// Exemplos de execução (não execute contra produção sem autorização):
//   docker run --rm --network host -v "$PWD/tests/performance/k6":/w -v "$SEGREDO":/s:ro \
//     -v "$OUT":/out -w /w \
//     grafana/k6@sha256:2dd4756ec6e14e62778916e1eb850108e4b499304c02df56760fa0bdb0fba0b8 \
//     run -e BASE=http://127.0.0.1:18081 -e CHAVES=/s/chaves.txt -e PERFIL=conformidade \
//     --summary-export=/out/resumo-conformidade.json api-externa.js
//
// Variáveis de ambiente:
//   BASE     URL base da API externa (padrão: http://127.0.0.1:18081).
//   CHAVES   Caminho de arquivo texto com uma chave odb_ por linha (obrigatória).
//   PERFIL   conformidade (padrão) | escada | bi.
//   ALVOS    Degraus de VUs da escada separados por vírgula (padrão: 2,4,8,16,32).
//   RAMPA    Duração da rampa de cada degrau (padrão: 30s).
//   PLATO    Duração do platô de cada degrau (padrão: 2m).
//   VUS      VUs para perfis constantes (padrão: 8 em conformidade, 2 em bi).
//   DURACAO  Duração para perfis constantes (padrão: 3m em conformidade, 2m em bi).
//   AMOSTRA  Quantidade máxima de KPIs consultados no setup() (padrão: 10/20/10).

import http from "k6/http";
import { check, sleep } from "k6";
import { Counter, Trend } from "k6/metrics";

const BASE = (__ENV.BASE || "http://127.0.0.1:18081").replace(/\/+$/, "");
const PERFIL = __ENV.PERFIL || "conformidade";
const UA = "Mozilla/5.0 (compatible; odb-loadtest-bot/2026-12; k6)";

const CAMINHO_CHAVES = __ENV.CHAVES;
if (!CAMINHO_CHAVES) {
  throw new Error("Defina a variável de ambiente CHAVES com o caminho do arquivo de chaves.");
}
const CHAVES = open(CAMINHO_CHAVES)
  .split(/\r?\n/)
  .map((linha) => linha.trim())
  .filter((linha) => linha.length > 0 && !linha.startsWith("#"));
if (CHAVES.length === 0) {
  throw new Error(`Nenhuma chave encontrada no arquivo informado em CHAVES (${CAMINHO_CHAVES}).`);
}

const prefixoChave = (chave) => chave.slice(0, 8);
const chaveDoVu = () => CHAVES[(__VU - 1) % CHAVES.length];

for (const chave of CHAVES) {
  if (!chave.startsWith("odb_")) {
    console.warn(`Aviso: chave com prefixo ${prefixoChave(chave)} não começa com "odb_".`);
  }
}

const RAMPA = __ENV.RAMPA || "30s";
const PLATO = __ENV.PLATO || "2m";
const degrau = (alvo) => [
  { duration: RAMPA, target: alvo },
  { duration: PLATO, target: alvo },
];
const alvosEscada = __ENV.ALVOS
  ? __ENV.ALVOS.split(",")
      .map((s) => Number(s.trim()))
      .filter((n) => Number.isFinite(n) && n > 0)
  : [2, 4, 8, 16, 32];
if (PERFIL === "escada" && alvosEscada.length === 0) {
  throw new Error("ALVOS deve conter ao menos um número positivo de VUs.");
}

const PERFIS = {
  conformidade: {
    executor: "constant-vus",
    vus: Number(__ENV.VUS || 8),
    duration: __ENV.DURACAO || "3m",
    exec: "mistura",
  },
  escada: {
    executor: "ramping-vus",
    startVUs: 0,
    stages: alvosEscada.flatMap(degrau).concat([{ duration: "30s", target: 0 }]),
    gracefulRampDown: "30s",
    exec: "mistura",
  },
  bi: {
    executor: "constant-vus",
    vus: Number(__ENV.VUS || 2),
    duration: __ENV.DURACAO || "2m",
    exec: "exportacaoBi",
  },
};
if (!PERFIS[PERFIL]) {
  throw new Error(
    `PERFIL inválido: "${PERFIL}". Use um de: ${Object.keys(PERFIS).join(", ")}.`,
  );
}

const ROTAS_MISTURA = [
  "release",
  "sources",
  "datasets",
  "indicators",
  "geographies",
  "kpi",
  "kpi_map",
  "kpi_series",
  "kpi_table",
  "kpi_pivot",
  "query",
  "contas_table",
];
const ROTAS_BI = ["exports_bi", "contas_export_bi"];
const ROTAS_ATIVAS = PERFIL === "bi" ? ROTAS_BI : ROTAS_MISTURA;

// Métricas próprias da API externa.
const recusa429 = new Counter("recusa_429");
const recusa503Cara = new Counter("recusa_503_cara");
const recusa503Ocupado = new Counter("recusa_503_ocupado");
const erroReal = new Counter("erro_real");
const resposta4xxInesperada = new Counter("resposta_4xx_inesperada");
const aceitas = new Counter("aceitas");
const quotaNegativa = new Counter("quota_negativa");
const quotaSubiu = new Counter("quota_subiu");
const latenciaRota = new Trend("latencia_rota", true);

// Respostas HTTP consideradas esperadas por tipo de rota (para não inflar http_req_failed).
// Ainda assim, 429 ou 503 sem Retry-After (ou 503 em rota leve que não seja "busy") caem
// em erro_real. Rotas leves como séries, mapa e geografias também passam pelo motor e
// recebem 503 "busy" quando a fila do DuckDB enche (E2, 29/12/2026).
const ESPERADAS_LEVE = http.expectedStatuses({ min: 200, max: 299 }, 429, 503);
const ESPERADAS_CARA = http.expectedStatuses({ min: 200, max: 299 }, 429, 503);

export const options = {
  scenarios: { [PERFIL]: PERFIS[PERFIL] },
  thresholds: {
    erro_real: ["count==0"],
    quota_negativa: ["count==0"],
    quota_subiu: ["count==0"],
    // Força a exportação do p95 por rota no resumo (--summary-export).
    ...Object.fromEntries(ROTAS_ATIVAS.map((rota) => [`latencia_rota{rota:${rota}}`, ["p(95)<600000"]])),
  },
  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "p(99)", "max"],
  setupTimeout: "120s",
  userAgent: UA,
};

// Estado de quota por VU (no k6, variáveis globais de módulo não são compartilhadas entre VUs).
let ultimoQuotaDia = null;
let ultimoRowsDia = null;

const UFS = [
  11, 12, 13, 14, 15, 16, 17, 21, 22, 23, 24, 25, 26, 27, 28, 29, 31, 32, 33, 35, 41, 42, 43, 50,
  51, 52, 53,
];
const sorteio = (lista) => lista[Math.floor(Math.random() * lista.length)];
const AMOSTRA_PADRAO = PERFIL === "escada" ? 20 : 10;
const AMOSTRA = Number(__ENV.AMOSTRA || AMOSTRA_PADRAO);
const LIMITE_RETRY_AFTER_S = 60;
const TIMEOUT_PADRAO = "30s";
const TIMEOUT_BI = "90s";

function lerCabecalho(headers, nome) {
  if (!headers) return null;
  const alvo = nome.toLowerCase();
  for (const [k, v] of Object.entries(headers)) {
    if (k.toLowerCase() === alvo) {
      return Array.isArray(v) ? v[0] : v;
    }
  }
  return null;
}

function parseRetryAfter(headers) {
  const bruto = lerCabecalho(headers, "Retry-After");
  if (bruto === null || bruto === undefined || String(bruto).trim() === "") {
    return null;
  }
  const texto = String(bruto).trim();
  const segundos = Number(texto);
  if (Number.isFinite(segundos)) {
    return Math.max(0, Math.min(LIMITE_RETRY_AFTER_S, segundos));
  }
  const dataMs = Date.parse(texto);
  if (!Number.isNaN(dataMs)) {
    return Math.max(0, Math.min(LIMITE_RETRY_AFTER_S, (dataMs - Date.now()) / 1000));
  }
  return null;
}

function cabecalhosComChave(chave, extra = {}) {
  return {
    Authorization: `Bearer ${chave}`,
    "Accept-Encoding": "gzip",
    ...extra,
  };
}

function verificarQuota(headers, rota, prefixo) {
  const campos = [
    {
      nome: "X-ODB-Quota-Day-Remaining",
      lerUltimo: () => ultimoQuotaDia,
      gravarUltimo: (v) => {
        ultimoQuotaDia = v;
      },
    },
    {
      nome: "X-ODB-Rows-Day-Remaining",
      lerUltimo: () => ultimoRowsDia,
      gravarUltimo: (v) => {
        ultimoRowsDia = v;
      },
    },
  ];
  for (const campo of campos) {
    const bruto = lerCabecalho(headers, campo.nome);
    if (bruto === null || bruto === undefined || String(bruto).trim() === "") {
      continue;
    }
    const valor = Number(String(bruto).trim());
    if (!Number.isInteger(valor)) {
      erroReal.add(1, { rota, motivo: "cabecalho_quota_invalido" });
      console.error(`[${prefixo}] Cabeçalho ${campo.nome} inválido em ${rota}: "${bruto}".`);
      check(valor, { [`${campo.nome} inteiro`]: () => false });
      continue;
    }
    const naoNegativo = check(valor, {
      [`${campo.nome} não negativo`]: (v) => v >= 0,
    });
    if (!naoNegativo) {
      quotaNegativa.add(1, { rota, cabecalho: campo.nome });
      erroReal.add(1, { rota, motivo: "quota_negativa" });
      console.error(`[${prefixo}] ${campo.nome} negativo em ${rota}: ${valor}.`);
    }
    const anterior = campo.lerUltimo();
    if (anterior !== null) {
      const naoSubiu = check(valor, {
        [`${campo.nome} não subiu`]: (v) => v <= anterior,
      });
      if (!naoSubiu) {
        quotaSubiu.add(1, { rota, cabecalho: campo.nome });
        console.warn(`[${prefixo}] ${campo.nome} subiu em ${rota}: ${anterior} -> ${valor}.`);
      }
    }
    campo.gravarUltimo(valor);
  }
}

function requisicaoSetup(caminho, chave) {
  const prefixo = prefixoChave(chave);
  const url = `${BASE}/api/v1/${caminho}`;
  for (let tentativa = 1; tentativa <= 3; tentativa += 1) {
    const r = http.get(url, {
      timeout: "60s",
      responseType: "text",
      headers: cabecalhosComChave(chave),
      tags: { rota: "setup", cara: "nao" },
      responseCallback: ESPERADAS_LEVE,
    });
    if (r.status === 429) {
      const espera = parseRetryAfter(r.headers);
      const dormir = espera === null ? 1 : Math.max(1, espera);
      console.warn(`[setup/${prefixo}] 429 em ${caminho}; aguardando ${dormir}s (tentativa ${tentativa}/3).`);
      sleep(dormir);
      continue;
    }
    return r;
  }
  return null;
}

export function setup() {
  console.log(
    `Iniciando setup() do perfil "${PERFIL}" contra ${BASE} com ${CHAVES.length} chave(s) ` +
      `(prefixos: ${CHAVES.map(prefixoChave).join(", ")}), amostra máxima de ${AMOSTRA} KPI(s).`,
  );

  // A API externa não expõe /portal/index; usamos /dictionaries + /kpis/{id}.
  const respDic = requisicaoSetup("dictionaries", CHAVES[0]);
  if (!respDic || respDic.status !== 200) {
    const status = respDic ? respDic.status : "sem_resposta";
    throw new Error(`Falha ao consultar /api/v1/dictionaries no setup (status: ${status}).`);
  }
  let entries = [];
  try {
    entries = respDic.json("entries") || [];
  } catch (_e) {
    throw new Error("JSON inválido recebido de /api/v1/dictionaries no setup.");
  }

  const preferidos = entries
    .filter((e) => e && e.kpi_id && e.snapshot_status === "disponivel_snapshot")
    .map((e) => e.kpi_id);
  const todosIds = Array.from(
    new Set(
      (preferidos.length ? preferidos : entries.filter((e) => e && e.kpi_id).map((e) => e.kpi_id)),
    ),
  );
  if (todosIds.length === 0) {
    throw new Error("Nenhum kpi_id encontrado em /api/v1/dictionaries.");
  }

  const passo = Math.max(1, Math.floor(todosIds.length / Math.max(1, AMOSTRA)));
  const escolhidos = todosIds.filter((_, i) => i % passo === 0).slice(0, AMOSTRA);

  const kpis = [];
  for (let i = 0; i < escolhidos.length; i += 1) {
    const id = escolhidos[i];
    const chave = CHAVES[i % CHAVES.length];
    const r = requisicaoSetup(`kpis/${id}`, chave);
    if (!r || r.status !== 200) continue;
    let k = null;
    try {
      k = r.json();
    } catch (_e) {
      continue;
    }
    if (!k || !k.kpi_id || !k.indicator_id) continue;
    const pb = k.periods_by_level || {};
    const ultimoPorNivel = {};
    for (const nivel of k.levels || []) {
      const lista = pb[nivel] && pb[nivel].length ? pb[nivel] : k.periods || [];
      if (lista.length) ultimoPorNivel[nivel] = lista[lista.length - 1];
    }
    const niveisMapa = (k.map_levels || []).filter((n) => ultimoPorNivel[n]);
    const niveis = (k.levels || []).filter((n) => ultimoPorNivel[n]);
    if (niveis.length === 0) continue;
    kpis.push({
      id: k.kpi_id,
      indicador: k.indicator_id,
      niveis,
      mapa: niveisMapa,
      ultimo: ultimoPorNivel,
    });
  }

  if (kpis.length === 0) {
    throw new Error(
      "Nenhum KPI válido carregado no setup() a partir de /api/v1/dictionaries e /api/v1/kpis/{id}.",
    );
  }

  // Descobre metadados do bloco de contas (períodos e agrupamentos válidos).
  let contasDisponivel = false;
  let contasPeriodo = null;
  let contasAgrupamentos = ["territory"];
  const respContas = requisicaoSetup("contas/meta", CHAVES[CHAVES.length > 1 ? 1 : 0]);
  if (respContas && respContas.status === 200) {
    try {
      const meta = respContas.json();
      const lenteA = ((meta && meta.lenses) || []).find((l) => l.lens === "A");
      if (lenteA) {
        contasPeriodo =
          lenteA.latest_period ||
          (lenteA.periods && lenteA.periods.length ? lenteA.periods[lenteA.periods.length - 1] : null);
        if (lenteA.group_by && lenteA.group_by.length) {
          contasAgrupamentos = lenteA.group_by.map((g) => g.id);
        }
        contasDisponivel = Boolean(contasPeriodo);
      }
    } catch (_e) {
      console.warn("Aviso: JSON inválido em /api/v1/contas/meta; rotas de contas serão omitidas.");
    }
  } else {
    const status = respContas ? respContas.status : "sem_resposta";
    console.warn(`Aviso: /api/v1/contas/meta indisponível (status: ${status}); rotas de contas serão omitidas.`);
  }

  console.log(
    `Setup concluído: ${kpis.length} KPI(s) pronto(s); contas=${contasDisponivel ? `disponível (período ${contasPeriodo})` : "indisponível"}.`,
  );
  return { kpis, contasDisponivel, contasPeriodo, contasAgrupamentos };
}

// Código de erro do corpo JSON da API ({"error": {"code": ...}}), ou null.
function codigoErro(r) {
  try {
    const corpo = r.json();
    return corpo && corpo.error ? corpo.error.code || null : null;
  } catch (_erro) {
    return null;
  }
}

function executar(metodo, caminho, rota, opcoes = {}) {
  const cara = Boolean(opcoes.cara);
  const esperadoBinario = Boolean(opcoes.binario);
  const corpo = opcoes.corpo !== undefined ? JSON.stringify(opcoes.corpo) : null;
  const chave = chaveDoVu();
  const prefixo = prefixoChave(chave);
  const headers = cabecalhosComChave(
    chave,
    corpo !== null ? { "Content-Type": "application/json" } : {},
  );
  const params = {
    timeout: esperadoBinario ? TIMEOUT_BI : TIMEOUT_PADRAO,
    responseType: esperadoBinario ? "binary" : "text",
    headers,
    tags: { rota, cara: cara ? "sim" : "nao" },
    responseCallback: cara ? ESPERADAS_CARA : ESPERADAS_LEVE,
  };

  const url = `${BASE}/api/v1/${caminho}`;
  const r = metodo === "POST" ? http.post(url, corpo, params) : http.get(url, params);

  latenciaRota.add(r.timings.duration, { rota });
  verificarQuota(r.headers, rota, prefixo);

  const retryAfter = parseRetryAfter(r.headers);

  // Timeout ou falha de rede.
  if (r.status === 0) {
    const motivo = r.error_code === 1050 ? "timeout" : "erro_rede";
    erroReal.add(1, { rota, motivo });
    console.error(`[${prefixo}] ${motivo} em ${rota} (código ${r.error_code}: ${r.error}).`);
    check(r, { [`${rota} sem erro de rede/timeout`]: () => false });
    return { status: 0, dormir: 1 };
  }

  // Recusa esperada: 429 com Retry-After.
  if (r.status === 429) {
    if (retryAfter !== null) {
      recusa429.add(1, { rota });
      const dormir = Math.max(1, retryAfter);
      sleep(dormir);
      return { status: 429, dormir };
    }
    erroReal.add(1, { rota, motivo: "429_sem_retry_after" });
    console.error(`[${prefixo}] 429 sem Retry-After em ${rota}.`);
    check(r, { [`${rota} 429 com Retry-After`]: () => false });
    return { status: 429, dormir: 1 };
  }

  // Recusa esperada: 503 com Retry-After de consulta cara.
  if (r.status === 503 && cara && retryAfter !== null) {
    recusa503Cara.add(1, { rota });
    const dormir = Math.max(1, retryAfter);
    sleep(dormir);
    return { status: 503, dormir };
  }

  // Recusa esperada: motor ocupado ("busy") com Retry-After, em qualquer rota.
  if (r.status === 503 && retryAfter !== null && codigoErro(r) === "busy") {
    recusa503Ocupado.add(1, { rota });
    const dormir = Math.max(1, retryAfter);
    sleep(dormir);
    return { status: 503, dormir };
  }

  // Erro real: 5xx inesperado (sem Retry-After, ou fora de consulta cara e sem "busy").
  if (r.status >= 500) {
    erroReal.add(1, { rota, motivo: `http_${r.status}` });
    console.error(`[${prefixo}] Erro HTTP ${r.status} em ${rota}.`);
    check(r, { [`${rota} sem 5xx inesperado`]: () => false });
    return { status: r.status, dormir: 0 };
  }

  // Erro real: 401/403 com chave válida.
  if (r.status === 401 || r.status === 403) {
    erroReal.add(1, { rota, motivo: `http_${r.status}` });
    console.error(`[${prefixo}] Recusa de autenticação/autorização HTTP ${r.status} em ${rota}.`);
    check(r, { [`${rota} chave aceita`]: () => false });
    return { status: r.status, dormir: 0 };
  }

  // Respostas 2xx: valida JSON ou ZIP e contabiliza em "aceitas".
  if (r.status >= 200 && r.status < 300) {
    if (esperadoBinario) {
      const tipo = String(lerCabecalho(r.headers, "Content-Type") || "").toLowerCase();
      const tamanho = r.body ? r.body.byteLength : 0;
      const tipoZipOk = check(tipo, {
        [`${rota} content-type ZIP`]: (t) => t.includes("application/zip"),
      });
      const tamanhoOk = check(tamanho, {
        [`${rota} ZIP tamanho > 0`]: (n) => n > 0,
      });
      if (!tipoZipOk) {
        erroReal.add(1, { rota, motivo: "content_type_nao_zip" });
        console.error(`[${prefixo}] Content-Type inesperado em ${rota}: "${tipo}".`);
      }
      if (!tamanhoOk) {
        erroReal.add(1, { rota, motivo: "zip_vazio" });
        console.error(`[${prefixo}] ZIP vazio recebido em ${rota}.`);
      }
      if (tipoZipOk && tamanhoOk) {
        aceitas.add(1, { rota });
      }
    } else {
      let jsonValido = false;
      try {
        const parsed = r.json();
        jsonValido = parsed !== null && typeof parsed === "object";
      } catch (_e) {
        jsonValido = false;
      }
      const ok = check(jsonValido, {
        [`${rota} JSON válido`]: (v) => v,
      });
      if (!ok) {
        erroReal.add(1, { rota, motivo: "json_invalido" });
        console.error(`[${prefixo}] JSON inválido recebido em ${rota}.`);
      } else {
        aceitas.add(1, { rota });
      }
    }
    return { status: r.status, dormir: 0 };
  }

  // Qualquer outro 4xx (ex.: 400, 404, 413, 422) fica visível em métrica própria.
  resposta4xxInesperada.add(1, { rota, status: String(r.status) });
  check(r, { [`${rota} sem 4xx inesperado`]: () => false });
  return { status: r.status, dormir: 0 };
}

function escolherNivel(niveis, preferencias) {
  for (const p of preferencias) {
    if (niveis.includes(p)) return p;
  }
  return niveis[0];
}

// Mistura de rotas leves e caras (perfis "conformidade" e "escada").
// Uma requisição por iteração para que o sono de Retry-After atue imediatamente.
export function mistura(dados) {
  const k = sorteio(dados.kpis);
  const nivel = escolherNivel(k.niveis, ["uf", "regiao"]);
  const periodo = k.ultimo[nivel];
  const s = Math.random();
  let resultado;

  if (s < 0.1) {
    const rotaCat = sorteio(["release", "sources", "datasets"]);
    resultado = executar("GET", rotaCat, rotaCat);
  } else if (s < 0.2) {
    resultado = executar("GET", "indicators", "indicators");
  } else if (s < 0.3) {
    resultado = executar("GET", "geographies?level=uf&limit=27", "geographies");
  } else if (s < 0.4) {
    resultado = executar("GET", `kpis/${k.id}`, "kpi");
  } else if (s < 0.5 && k.mapa.length > 0) {
    const nivelMapa = escolherNivel(k.mapa, ["regiao", "uf"]);
    const periodoMapa = k.ultimo[nivelMapa];
    resultado = executar(
      "GET",
      `kpis/${k.id}/map?level=${nivelMapa}&period=${periodoMapa}`,
      "kpi_map",
    );
  } else if (s < 0.6) {
    const geo = k.niveis.includes("brasil") ? "brasil:1" : `uf:${sorteio(UFS)}`;
    resultado = executar("GET", `kpis/${k.id}/series?geography=${geo}`, "kpi_series");
  } else if (s < 0.7) {
    resultado = executar(
      "GET",
      `kpis/${k.id}/table?level=${nivel}&period=${periodo}&limit=50`,
      "kpi_table",
      { cara: true },
    );
  } else if (s < 0.8) {
    resultado = executar(
      "GET",
      `kpis/${k.id}/pivot?level=${nivel}&rows=territorio&cols=periodo&periods=${periodo}`,
      "kpi_pivot",
      { cara: true },
    );
  } else if (s < 0.9 || !dados.contasDisponivel) {
    const payload = {
      indicators: [k.indicador],
      level: nivel,
      periods: [periodo],
      limit: 100,
    };
    if (nivel === "municipio") {
      payload.within = `uf:${sorteio(UFS)}`;
    }
    resultado = executar("POST", "query", "query", { cara: true, corpo: payload });
  } else {
    const uf = `uf:${sorteio(UFS)}`;
    const grupo = sorteio(dados.contasAgrupamentos);
    resultado = executar(
      "GET",
      `contas/table?lens=A&geography_key=${uf}&periods=${dados.contasPeriodo}&group_by=${grupo}&page=1`,
      "contas_table",
      { cara: true },
    );
  }

  // Após 429 ou 503 com Retry-After, o sono já foi aplicado dentro de executar().
  if (resultado.dormir === 0) {
    sleep(PERFIL === "escada" ? 0.2 + Math.random() * 0.5 : 0.5 + Math.random());
  }
}

// Perfil "bi": exportação em pacote ZIP para BI (KPI e contas públicas).
export function exportacaoBi(dados) {
  const usarContas = dados.contasDisponivel && Math.random() < 0.5;
  let resultado;

  if (usarContas) {
    const uf = `uf:${sorteio(UFS)}`;
    resultado = executar(
      "GET",
      `contas/export?format=bi&lens=A&geography_key=${uf}&periods=${dados.contasPeriodo}&group_by=territory`,
      "contas_export_bi",
      { cara: true, binario: true },
    );
  } else {
    const k = sorteio(dados.kpis);
    const nivel = escolherNivel(k.niveis, ["regiao", "uf"]);
    const periodo = k.ultimo[nivel];
    const payload = {
      kpi_id: k.id,
      level: nivel,
      periods: [periodo],
      dimensions: [],
      format: "bi",
    };
    if (nivel === "municipio") {
      payload.within = `uf:${sorteio(UFS)}`;
    }
    resultado = executar("POST", "exports", "exports_bi", {
      cara: true,
      binario: true,
      corpo: payload,
    });
  }

  if (resultado.dormir === 0) {
    sleep(1 + Math.random() * 2);
  }
}
