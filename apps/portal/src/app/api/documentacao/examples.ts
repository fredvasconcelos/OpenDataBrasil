import type { CodeSample } from "@/components/docs/CodeTabs";
import { buildPowerQuery } from "@/lib/powerQuery";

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
kpi_id, nivel = "populacao_sexo_idade", "uf"
# Opcionais, em texto: period ou periods, within, dimensions (Detalhar por) e categories.
opcoes = {"periods": "2010,2022", "dimensions": "c2"}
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
        params={**opcoes, "level": nivel, "limit": 1000, "offset": offset},
        timeout=30,
    )
    pagina = resposta.json()
    territorios = pagina["rows"]
    for territorio in territorios:
        for coluna in pagina["columns"]:
            celula = territorio["cells"].get(coluna["key"], {})
            periodo = coluna.get("period") or pagina["period"]
            rotulo = coluna["label"]
            # "2022 › Homens" vira "Homens"; a coluna só com o ano é o Total.
            if rotulo == periodo:
                categoria = "Total"
            elif rotulo.startswith(f"{periodo} › "):
                categoria = rotulo.split(" › ", 1)[1]
            else:
                categoria = rotulo
            linhas.append({
                "geography_key": territorio["geography_key"],
                "name": territorio["name"],
                "uf_abbreviation": territorio["uf_abbreviation"],
                "periodo": periodo,
                "categoria": categoria,
                "categoria_key": coluna["key"].split("~")[-1],
                "profundidade": coluna["depth"],
                "e_total": coluna["depth"] == 0,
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
kpi_id <- "populacao_sexo_idade"
nivel <- "uf"
# Opcionais, em texto: period ou periods, within, dimensions (Detalhar por) e categories.
opcoes <- list(periods = "2010,2022", dimensions = "c2")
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
    req_url_query(!!!opcoes, level = nivel, limit = 1000L, offset = offset) |>
    requisitar() |>
    resp_body_json()
  territorios <- pagina$rows
  por_territorio <- lapply(territorios, function(territorio) {
    lapply(pagina$columns, function(coluna) {
      celula <- territorio$cells[[coluna$key]]
      periodo <- if (is.null(coluna$period)) pagina$period else coluna$period
      prefixo <- paste0(periodo, " › ")
      # "2022 › Homens" vira "Homens"; a coluna só com o ano é o Total.
      categoria <- if (identical(coluna$label, periodo)) {
        "Total"
      } else if (startsWith(coluna$label, prefixo)) {
        substring(coluna$label, nchar(prefixo) + 1)
      } else {
        coluna$label
      }
      list(
        geography_key = territorio$geography_key, name = territorio$name,
        uf_abbreviation = territorio$uf_abbreviation,
        periodo = periodo, categoria = categoria,
        categoria_key = sub("^.*~", "", coluna$key),
        profundidade = coluna$depth, e_total = coluna$depth == 0,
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
modelo = "plano"  # ou "estrela": tabela fato e dimensões (não há em JSON)
resposta = requisitar(
    "POST", f"{base}/exports",
    json={"kpi_id": kpi_id, "level": nivel, "format": formato, "modelo": modelo,
          "periods": opcoes["periods"].split(","), "dimensions": opcoes["dimensions"].split(",")},
    timeout=120,
)
Path(f"populacao_{formato}_{modelo}.zip").write_bytes(resposta.content)`,
  },
  {
    language: "r",
    code: `# Reaproveita a função requisitar e as variáveis do exemplo anterior.
formato <- "xlsx"
modelo <- "plano" # ou "estrela": tabela fato e dimensões (não há em JSON)
resposta <- pedido |>
  req_url_path_append("exports") |>
  req_body_json(list(
    kpi_id = kpi_id, level = nivel, format = formato, modelo = modelo,
    # as.list: com um só item, o JSON ainda precisa ser uma lista.
    periods = as.list(strsplit(opcoes$periods, ",")[[1]]),
    dimensions = as.list(strsplit(opcoes$dimensions, ",")[[1]])
  )) |>
  req_timeout(120) |>
  requisitar()
writeBin(resp_body_raw(resposta), paste0("populacao_", formato, "_", modelo, ".zip"))`,
  },
];

// Dados planos (ADR-0067): o mesmo endereço do Power BI, sem paginação.
export const FLAT_QUERY = buildPowerQuery({
  kpiId: "sinesp_homicidio_doloso",
  level: "municipio",
  dimensions: ["sexosinesp"],
});

export const FLAT_SAMPLES: CodeSample[] = [
  {
    language: "python",
    code: `import io
import os

import polars as pl
import requests

resposta = requests.get(
    "https://api.opendatabrasil.org/api/v1/kpis/sinesp_homicidio_doloso/dados.parquet",
    params={"level": "uf", "dimensions": "sexosinesp"},
    headers={"Authorization": f"Bearer {os.environ['ODB_CHAVE']}"},
    timeout=300,
)
resposta.raise_for_status()
dados = pl.read_parquet(io.BytesIO(resposta.content))
# Para somar categorias, deixe de fora a linha do Total.
categorias = dados.filter(~pl.col("sexosinesp_e_total"))
print(categorias.group_by("ano", "Sexo").agg(pl.col("valor").sum()).sort("ano", "Sexo"))`,
  },
  {
    language: "r",
    code: `library(httr2)
library(arrow)

resposta <- request("https://api.opendatabrasil.org/api/v1/kpis/sinesp_homicidio_doloso/dados.parquet") |>
  req_url_query(level = "uf", dimensions = "sexosinesp") |>
  req_auth_bearer_token(Sys.getenv("ODB_CHAVE")) |>
  req_timeout(300) |>
  req_perform()

dados <- read_parquet(resp_body_raw(resposta))
# Para somar categorias, deixe de fora a linha do Total.
categorias <- dados[!dados$sexosinesp_e_total, ]
aggregate(valor ~ ano + Sexo, data = categorias, FUN = sum)`,
  },
];
