"""Acrescenta séries unificadas (ADR-0052) à Gold combinada, numa versão Delta nova.

Entradas: a saída de ``gerar_series_unificadas.py`` (fases, medidas e categorias
unificadas), as capturas isoladas de cada fase (``carga_sidra_contratos.py``) e o
manifesto do release combinado de base.

Regras:
- **nenhum valor muda.** Cada observação é a linha original da fase, com a tabela, a
  variável, o artefato Bronze e o valor bruto de origem. Mudam só ``indicator_id`` (o da
  série) e ``breakdown_key`` (a categoria unificada). A prova é refeita linha a linha;
- U2: um valor por indicador, território, período e categoria; o período fica na fase
  que o publica;
- as tabelas compartilhadas ganham **uma versão nova** (append). A versão fixada no
  release de base não muda, e o release novo fixa a nova;
- os fatos temáticos das fases são promovidos para ``<gold>/sidra_nativo`` por cópia
  conferida por hash, como na M1;
- uma chave nova que já existe na Gold interrompe tudo antes de escrever.

Uso (no contêiner, com a Gold em ``/lakehouse/gold`` e as capturas em ``/capturas``):

    python -I acrescentar_series_unificadas.py --series /m/series-unificadas.json \
        --capturas /capturas --base /b/manifesto-combinado.json \
        --nativo /lakehouse/gold/sidra_nativo --saida /m/acrescimo
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import unicodedata
from pathlib import Path
from typing import Any

import deltalake as dl
import polars as pl
import pyarrow as pa

from odb_modeling import contracts
from odb_processing.quality import CheckStatus, check_contract, check_required, check_unique

APPENDED = (
    "indicator_observation",
    "dim_breakdown",
    "dim_category",
    "dim_classification",
    "dim_indicator",
    "dim_indicator_node",
)
KEYS = {
    "dim_breakdown": "breakdown_key",
    "dim_category": "category_key",
    "dim_classification": "classification_id",
    "dim_indicator": "indicator_id",
    "dim_indicator_node": "node_key",
}
IO_KEY = ("indicator_id", "geography_key", "period", "breakdown_key")
GROUP = ("industria", "Indústria")


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(msg)


def local(uri: str) -> str:
    return uri.removeprefix("file://")


def tree_hash(folder: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(p for p in folder.rglob("*") if p.is_file()):
        h.update(str(f.relative_to(folder)).encode())
        h.update(f.read_bytes())
    return h.hexdigest()


def slug(text: str) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")


def candidate(capturas: Path, tabela: str) -> dict[str, Any]:
    found = sorted(capturas.glob(f"t{tabela}-*/candidate.json"))
    require(len(found) == 1, f"captura isolada ausente ou ambígua para {tabela}: {found}")
    data: dict[str, Any] = json.loads(found[0].read_text())
    require(data.get("state", "gold_isolada_reconciliada") != "impedido_execucao", tabela)
    return data


def read(version: dict[str, Any]) -> pl.DataFrame:
    return pl.read_delta(local(version["uri"]), version=version["delta_version"])


def observations(serie: dict[str, Any], capturas: Path) -> tuple[pl.DataFrame, dict[str, Any]]:
    """Linhas originais de cada fase, só com o indicador e a categoria da série."""
    native: dict[str, str] = {}
    for cat in serie["categorias"]:
        for m in cat["members"]:
            fase = next(f for f in serie["fases"] if f["tabela"] == m["tabela"])
            native[f"t{m['tabela']}c{fase['classificacao']}:{m['categoria']}"] = cat["key"]
    require(
        all(c["key"].startswith(serie["classificacao_id"] + ":") for c in serie["categorias"]),
        "chave de categoria fora da classificação da série",
    )
    frames, proof = [], {}
    for fase in serie["fases"]:
        t = fase["tabela"]
        io = read(candidate(capturas, t)["versions"]["indicator_observation"])
        ini, fim = fase["periodos"]
        require(io["period"].is_between(ini, fim).all(), f"{t}: período fora da fase (U2)")
        for medida in serie["medidas"]:
            var = medida["variaveis"].get(t)
            if var is None:
                continue
            orig = io.filter(pl.col("source_variable_id") == var)
            require(orig.height > 0, f"{t}: variável {var} sem observações")
            require((orig["unit"] == medida["unidade"]).all(), f"{t}: unidade diferente em {var}")
            unmapped = set(orig["breakdown_key"]) - set(native)
            require(not unmapped, f"{t}: categorias sem chave unificada: {sorted(unmapped)[:5]}")
            mapped = orig.with_columns(
                pl.lit(f"{serie['id']}_{medida['id']}").alias("indicator_id"),
                pl.col("breakdown_key").replace_strict(native).alias("breakdown_key"),
            )
            # Prova: fora o indicador e a categoria, cada linha é idêntica à original.
            same = [c for c in orig.columns if c not in ("indicator_id", "breakdown_key")]
            require(mapped.select(same).equals(orig.select(same)), f"{t}/{var}: linha alterada")
            proof[f"{t}/{var}"] = {"linhas": orig.height, "medida": medida["id"]}
            frames.append(mapped)
    obs = pl.concat(frames)
    require(obs.select(IO_KEY).is_unique().all(), "duas linhas na mesma coordenada (U2)")
    return obs, proof


def caveats(serie: dict[str, Any], notas_oficiais: list[str]) -> list[str]:
    """Notas do ⓘ: mudanças na série, o que não se soma e as tabelas anteriores (U5)."""
    fases = "; ".join(
        f"{f['periodos'][0]} a {f['periodos'][1]}: tabela {f['tabela']} ({f['regime']})"
        if f["periodos"][0] != f["periodos"][1]
        else f"{f['periodos'][0]}: tabela {f['tabela']} ({f['regime']})"
        for f in serie["fases"]
    )
    out = [f"Série unificada (ADR-0052). Fases: {fases}. Cada valor é o da tabela original."]
    out += [
        f"Mudança na série em {f['periodos'][0]}: {f['quebra']}"
        for f in serie["fases"]
        if f.get("quebra")
    ]
    produtos = (
        "produtos unidos com código e descrição iguais ou, com descrição diferente, quando a "
        "correspondência oficial da CONCLA mostra o mesmo conteúdo (só alteração de descrição "
        "ou de unidade de medida)"
        if serie.get("correspondencia")
        else "produtos unidos só com código e descrição iguais"
    )
    out.append(
        f"Categorias: classes da CNAE 2.0 unidas pelo código; {produtos}. Os demais aparecem "
        "separados, com a lista indicada no nome. O nome original de cada fase está na "
        "exportação."
    )
    out.append(serie["nao_somar"])
    out += [
        f"Tabela anterior não incluída ({', '.join(a['tabelas'])}): {a['motivo']} "
        + " ".join(f"https://sidra.ibge.gov.br/tabela/{t}" for t in a["tabelas"][:1])
        for a in serie.get("anteriores", [])
    ]
    return out + notas_oficiais


def dimensions(
    serie: dict[str, Any], obs: pl.DataFrame, capturas: Path, sort_base: int
) -> dict[str, pl.DataFrame]:
    """Linhas novas das dimensões, no formato das tabelas nativas."""
    sid = serie["classificacao_id"]
    cls_name = "Classes da CNAE 2.0 e produtos (Prodlist)"
    by_code = {c["code"]: c for c in serie["categorias"] if c["code"].count(".") == 0}
    keys_by_code: dict[str, list[str]] = {}
    for c in serie["categorias"]:
        keys_by_code.setdefault(c["code"], []).append(c["key"])
    total_key = f"{sid}:0000"

    def parent_key(c: dict[str, Any]) -> str | None:
        if c["code"] == "0000":
            return None
        if "." not in c["code"]:
            return total_key
        return str(by_code[c["parent_code"]]["key"])

    def partition(c: dict[str, Any]) -> str | None:
        parent = parent_key(c)
        return None if parent is None else "p" + parent.split(":")[1]

    cats = sorted(serie["categorias"], key=lambda c: (c["code"], c["key"]))
    category = pl.DataFrame(
        [
            {
                "category_key": c["key"],
                "classification_id": sid,
                "category_id": c["key"].split(":")[1],
                "name": c["label"],
                "is_total": c["code"] == "0000",
                "parent_category_key": parent_key(c),
                "partition_id": partition(c),
                "partition_label": None if c["code"] == "0000" else cls_name,
                "partition_exhaustive": None if c["code"] == "0000" else False,
                "depth": 0 if c["code"] == "0000" else (1 if "." not in c["code"] else 2),
                "sort_order": n,
            }
            for n, c in enumerate(cats)
        ]
    )
    partitions = sorted({p for p in category["partition_id"] if p})
    classification = pl.DataFrame(
        [
            {
                "classification_id": sid,
                "name": cls_name,
                "source_dimension": cls_name,
                "total_category_key": total_key,
                "partition_ids": partitions,
            }
        ]
    )
    breakdown = pl.DataFrame(
        [
            {
                "breakdown_key": c["key"],
                "label": "Total" if c["code"] == "0000" else f"{cls_name}: {c['label']}",
                "category_keys": [c["key"]],
                "classification_ids": [sid],
                "non_total_classifications": [] if c["code"] == "0000" else [sid],
                "non_total_count": 0 if c["code"] == "0000" else 1,
            }
            for c in cats
        ]
    )
    group_key = f"{GROUP[0]}/{slug(serie['pesquisa'])}"
    notas = [
        f"Nota oficial da tabela {fase['tabela']}: {nota}"
        for fase in serie["fases"]
        for nota in fase.get("notas_oficiais", [])
    ]
    indicators, nodes = (
        [],
        [
            {
                "node_key": group_key,
                "parent_key": GROUP[0],
                "node_type": "group",
                "label": serie["pesquisa"],
                "depth": 1,
                "path_labels": [GROUP[1], serie["pesquisa"]],
                "indicator_id": None,
                "classification_id": None,
                "category_key": None,
                "sort_order": sort_base,
            }
        ],
    )
    order = sort_base + 1
    for medida in serie["medidas"]:
        iid = f"{serie['id']}_{medida['id']}"
        rows = obs.filter(pl.col("indicator_id") == iid)
        tabelas = [f["tabela"] for f in serie["fases"] if f["tabela"] in medida["variaveis"]]
        ultima = tabelas[-1]
        indicators.append(
            {
                "indicator_id": iid,
                "name": medida["label"],
                "description": f"{medida['label']} — {serie['label']}",
                "scope": "demografia",
                "dataset_id": f"ibge-onda-t{ultima}",
                "source_table_id": ultima,
                "source_variable_id": medida["variaveis"][ultima],
                "source_variable_name": medida["label"],
                "unit": medida["unidade"],
                "additivity": "non_additive",
                "concept": iid,
                "fact_table": f"fact_onda_t{ultima}",
                "fact_column": f"v{medida['variaveis'][ultima]}",
                "theme_path": [GROUP[1], serie["pesquisa"]],
                "node_key": f"{group_key}/{iid}",
                "classification_ids": [sid],
                "available_levels": sorted(set(rows["level_id"])),
                "periods": sorted(set(rows["period"])),
                "observation_count": rows.height,
                "caveats": caveats(
                    {**serie, "fases": [f for f in serie["fases"] if f["tabela"] in tabelas]},
                    notas,
                ),
                "incompatible_with": [],
                "reference_url": f"https://sidra.ibge.gov.br/tabela/{ultima}",
                "license_id": "ibge-reuso-com-citacao",
                "time_aggregation": None,
                "time_grains": ["ano"],
            }
        )
        ind_node = f"{group_key}/{iid}"
        cls_node = f"{ind_node}/{sid}"
        path = [GROUP[1], serie["pesquisa"], medida["label"]]
        nodes.append(
            {
                "node_key": ind_node,
                "parent_key": group_key,
                "node_type": "indicator",
                "label": medida["label"],
                "depth": 2,
                "path_labels": path,
                "indicator_id": iid,
                "classification_id": None,
                "category_key": None,
                "sort_order": order,
            }
        )
        nodes.append(
            {
                "node_key": cls_node,
                "parent_key": ind_node,
                "node_type": "classification",
                "label": cls_name,
                "depth": 3,
                "path_labels": [*path, cls_name],
                "indicator_id": iid,
                "classification_id": sid,
                "category_key": None,
                "sort_order": order + 1,
            }
        )
        order += 2
        present = set(rows["breakdown_key"])
        for c in cats:
            if c["code"] == "0000" or c["key"] not in present:
                continue
            parent = parent_key(c)
            parent_node = (
                cls_node if parent == total_key else f"{cls_node}/{parent.split(':')[1]}"  # type: ignore[union-attr]
            )
            nodes.append(
                {
                    "node_key": f"{cls_node}/{c['key'].split(':')[1]}",
                    "parent_key": parent_node,
                    "node_type": "category",
                    "label": c["label"],
                    "depth": 4 if "." not in c["code"] else 5,
                    "path_labels": [*path, cls_name, c["label"]],
                    "indicator_id": iid,
                    "classification_id": sid,
                    "category_key": c["key"],
                    "sort_order": order,
                }
            )
            order += 1
    return {
        "dim_category": category,
        "dim_classification": classification,
        "dim_breakdown": breakdown,
        "dim_indicator": pl.DataFrame(indicators),
        "dim_indicator_node": pl.DataFrame(nodes),
    }


def conform(frame: pl.DataFrame, table: dl.DeltaTable) -> pa.Table:
    """Mesmas colunas, ordem e tipos físicos da tabela de destino."""
    schema = pa.schema(table.schema().to_arrow())
    arrow = frame.select(schema.names).to_arrow()
    return arrow.cast(schema)


def main() -> None:  # noqa: PLR0912, PLR0915 - etapas sequenciais com provas explícitas
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--series", type=Path, required=True)
    p.add_argument("--capturas", type=Path, required=True)
    p.add_argument("--base", type=Path, required=True)
    p.add_argument("--nativo", type=Path, required=True)
    p.add_argument("--saida", type=Path, required=True)
    p.add_argument("--executar", action="store_true", help="sem ela, só verifica")
    p.add_argument(
        "--restaurar-base",
        action="store_true",
        help="restaura as tabelas à versão do manifesto de base antes do acréscimo "
        "(refazer uma rodada; o histórico Delta é preservado)",
    )
    a = p.parse_args()
    require(not a.saida.exists(), f"saída já existe: {a.saida}")
    series = json.loads(a.series.read_text())["series"]
    base = json.loads(a.base.read_text())
    shared = {t["table_id"]: t for t in base if t["table_id"] in APPENDED}
    require(set(shared) == set(APPENDED), "manifesto de base sem as tabelas compartilhadas")
    tables = {n: dl.DeltaTable(local(t["uri"])) for n, t in shared.items()}
    for n, table in tables.items():
        if table.version() != shared[n]["version"]:
            require(a.restaurar_base and a.executar, f"{n}: versão {table.version()} ≠ base")
    restaurar = {n for n, t in tables.items() if t.version() != shared[n]["version"]}
    existing_nodes = pl.read_delta(
        local(shared["dim_indicator_node"]["uri"]), version=shared["dim_indicator_node"]["version"]
    )
    sort_base = int(existing_nodes.select(pl.col("sort_order").max()).item()) + 1
    new: dict[str, list[pl.DataFrame]] = {n: [] for n in APPENDED}
    report: dict[str, Any] = {"series": {}}
    facts = []
    for serie in series:
        obs, proof = observations(serie, a.capturas)
        dims = dimensions(serie, obs, a.capturas, sort_base)
        sort_base += dims["dim_indicator_node"].height + 1
        new["indicator_observation"].append(obs)
        for n, frame in dims.items():
            new[n].append(frame)
        report["series"][serie["id"]] = {
            "observacoes": obs.height,
            "prova_linha_a_linha": proof,
            **{n: f.height for n, f in dims.items()},
        }
        for fase in serie["fases"]:
            cand = candidate(a.capturas, fase["tabela"])
            fact = f"fact_onda_t{fase['tabela']}"
            facts.append((fact, Path(local(cand["versions"][fact]["uri"])), cand["versions"][fact]))
    frames = {n: pl.concat(v, how="diagonal_relaxed") for n, v in new.items()}
    # Chaves novas não podem existir na Gold.
    for n, key in KEYS.items():
        old = pl.read_delta(local(shared[n]["uri"]), version=shared[n]["version"], columns=[key])
        clash = set(frames[n][key]) & set(old[key])
        require(not clash, f"{n}: chaves já existentes: {sorted(clash)[:5]}")
    old_ind = set(
        pl.scan_delta(
            local(shared["indicator_observation"]["uri"]),
            version=shared["indicator_observation"]["version"],
        )
        .select("indicator_id")
        .unique()
        .collect()["indicator_id"]
    )
    require(
        not set(frames["indicator_observation"]["indicator_id"]) & old_ind, "indicador já existe"
    )
    # Contratos sobre as linhas novas.
    checks = {}
    for n, frame in frames.items():
        ct = getattr(contracts, n.upper())
        # Tipos da tabela de destino; ordem do contrato (a física põe a partição no fim).
        conformed = pl.DataFrame(pl.from_arrow(conform(frame, tables[n]))).select(
            list(ct.frame_schema())
        )
        res = [
            check_contract(conformed, ct),
            check_required(conformed, ct),
            check_unique(conformed, ct),
        ]
        checks[n] = {r.check_id: r.status.value for r in res}
        require(
            all(r.status is not CheckStatus.FAIL for r in res), f"{n}: contrato reprovado {res}"
        )
    report["checks"] = checks
    a.saida.mkdir(parents=True)
    if not a.executar:
        report["executado"] = False
        (a.saida / "relatorio.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
        print(json.dumps(report, ensure_ascii=False)[:2000])
        return
    manifest = [dict(t) for t in base]
    for fact, src, version in facts:
        dest = a.nativo / fact
        if not dest.exists():
            shutil.copytree(src, dest)
        require(tree_hash(src) == tree_hash(dest), f"{fact}: cópia diferente")
        manifest.append(
            {
                "table_id": fact,
                "uri": f"file://{dest}",
                "version": version["delta_version"],
                "contract": version.get("contract_version", "1.0.0"),
                "quality": "passed",
            }
        )
    for n in APPENDED:
        uri = local(shared[n]["uri"])
        if n in restaurar:
            dl.DeltaTable(uri).restore(shared[n]["version"])
            report.setdefault("restaurado", {})[n] = shared[n]["version"]
        before = dl.DeltaTable(uri).version()
        dl.write_deltalake(uri, conform(frames[n], tables[n]), mode="append")
        new_version = dl.DeltaTable(uri).version()
        require(new_version == before + 1, f"{n}: escrita concorrente?")
        for entry in manifest:
            if entry["table_id"] == n:
                entry["version"] = new_version
        report.setdefault("versoes", {})[n] = {"base": shared[n]["version"], "nova": new_version}
    report["executado"] = True
    (a.saida / "manifesto.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1))
    (a.saida / "relatorio.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    print(json.dumps({k: v for k, v in report.items() if k != "series"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
