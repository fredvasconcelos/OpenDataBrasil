import type { CodeSample } from "@/components/docs/CodeTabs";

export function tableSamples(texts: { dailyQuota: string; incompletePage: string }): CodeSample[] {
  const dailyQuota = JSON.stringify(texts.dailyQuota);
  const incompletePage = JSON.stringify(texts.incompletePage);

  return [
    {
      language: "python",
      code: `import os
import time

import requests
from urllib3.util.retry import Retry

base = "https://api.opendatabrasil.org/api/v1"
kpi_id, nivel = "populacao_estimada", "uf"
sessao = requests.Session()
sessao.headers["Authorization"] = f"Bearer {os.environ['ODB_CHAVE']}"

def requisitar(metodo, url, **opcoes):
    # Uma chamada inicial e até três repetições em caso de 429 ou 503.
    for tentativa in range(4):
        resposta = sessao.request(metodo, url, **opcoes)
        if resposta.status_code in (429, 503):
            espera = Retry().get_retry_after(resposta.raw)
            if espera is not None and espera > 120:
                raise RuntimeError(${dailyQuota})
            if tentativa < 3:
                resposta.close()
                time.sleep(1 if espera is None else espera)
                continue
        resposta.raise_for_status()
        return resposta

linhas, offset = [], 0
while True:
    resposta = requisitar(
        "GET", f"{base}/kpis/{kpi_id}/table",
        params={"level": nivel, "limit": 1000, "offset": offset},
        timeout=30,
    )
    pagina = resposta.json()
    territorios = pagina["rows"]
    for territorio in territorios:
        for coluna in pagina["columns"]:
            celula = territorio["cells"].get(coluna["key"], {})
            linhas.append({
                "geography_key": territorio["geography_key"],
                "name": territorio["name"],
                "uf_abbreviation": territorio["uf_abbreviation"],
                "coluna": coluna["key"],
                "rotulo": coluna["label"],
                "periodo": coluna.get("period") or pagina["period"],
                "value": celula.get("value"),
                "status": celula.get("status"),
                "unit": pagina["unit"],
                "kpi_id": pagina["kpi_id"],
                "level": pagina["level"],
            })
    offset += len(territorios)
    if offset >= pagina["total_rows"]:
        break
    if not territorios:
        raise RuntimeError(${incompletePage})

print(linhas[:3])`,
    },
    {
      language: "r",
      code: `library(httr2)

base <- "https://api.opendatabrasil.org/api/v1"
kpi_id <- "populacao_estimada"
nivel <- "uf"
pedido <- request(base) |>
  req_auth_bearer_token(Sys.getenv("ODB_CHAVE")) |>
  req_timeout(30)

requisitar <- function(req) {
  req <- req_error(req, is_error = function(resp) FALSE)
  # Uma chamada inicial e até três repetições em caso de 429 ou 503.
  for (tentativa in 0:3) {
    resposta <- req_perform(req)
    if (resp_status(resposta) %in% c(429L, 503L)) {
      espera <- resp_retry_after(resposta)
      if (!is.na(espera) && espera > 120) {
        stop(${dailyQuota})
      }
      if (tentativa < 3) {
        Sys.sleep(if (is.na(espera)) 1 else espera)
        next
      }
    }
    return(resp_check_status(resposta))
  }
}

tabela <- pedido |> req_url_path_append("kpis", kpi_id, "table")
linhas <- list()
offset <- 0L
repeat {
  pagina <- tabela |>
    req_url_query(level = nivel, limit = 1000L, offset = offset) |>
    requisitar() |>
    resp_body_json()
  territorios <- pagina$rows
  por_territorio <- lapply(territorios, function(territorio) {
    lapply(pagina$columns, function(coluna) {
      celula <- territorio$cells[[coluna$key]]
      list(
        geography_key = territorio$geography_key, name = territorio$name,
        uf_abbreviation = territorio$uf_abbreviation,
        coluna = coluna$key, rotulo = coluna$label, periodo = if (is.null(coluna$period)) pagina$period else coluna$period,
        value = celula$value, status = celula$status,
        unit = pagina$unit, kpi_id = pagina$kpi_id, level = pagina$level
      )
    })
  })
  linhas <- c(linhas, do.call(c, por_territorio))
  offset <- offset + length(territorios)
  if (offset >= pagina$total_rows) break
  if (length(territorios) == 0L) stop(${incompletePage})
}

head(linhas, 3)`,
    },
  ];
}

export const EXPORT_SAMPLES: CodeSample[] = [
  {
    language: "python",
    code: `from pathlib import Path

# Reaproveita a função requisitar e as variáveis do exemplo anterior.
formato = "xlsx"
extensao = {"xlsx": "xlsx", "parquet": "parquet", "bi": "zip"}[formato]
resposta = requisitar(
    "POST", f"{base}/exports",
    json={"kpi_id": kpi_id, "level": nivel, "format": formato},
    timeout=120,
)
Path(f"populacao.{extensao}").write_bytes(resposta.content)`,
  },
  {
    language: "r",
    code: `# Reaproveita a função requisitar e as variáveis do exemplo anterior.
formato <- "xlsx"
extensao <- c(xlsx = "xlsx", parquet = "parquet", bi = "zip")[[formato]]
resposta <- pedido |>
  req_url_path_append("exports") |>
  req_body_json(list(kpi_id = kpi_id, level = nivel, format = formato)) |>
  req_timeout(120) |>
  requisitar()
writeBin(resp_body_raw(resposta), paste0("populacao.", extensao))`,
  },
];
