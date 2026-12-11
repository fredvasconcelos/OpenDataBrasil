"""Combina a Gold curada e a Gold nativa do SIDRA num lakehouse candidato (M1 do merge).

Plano: ``docs/development/plano-merge-sidra-integral.md`` (fase M1, decisões D-1 a D-3 e D-8).

Regras desta etapa:

- **nenhum valor muda.** As observações e os recortes são copiados byte a byte (os
  Parquet ativos da versão fixada de cada release) e registrados num log Delta novo por
  ``convert_to_deltalake``. O SHA-256 de cada cópia é conferido com o original;
- as dimensões pequenas são unidas pela chave do contrato. Uma chave comum com
  atributos diferentes **interrompe** a geração, com uma exceção documentada:
  ``dim_indicator_node``. Nos grupos-raiz presentes nos dois lados vale o curado
  (rótulo e ordem); os caminhos da onda sob essas raízes recebem o rótulo curado, e a
  ordem da onda vem depois da curada. A árvore é só metadado de navegação, não valor;
- os fatos temáticos curados continuam nas URIs e versões do release curado;
- os ``fact_onda_t*`` são promovidos de ``data/logs`` para ``<gold>/sidra_nativo``
  (cópia da pasta Delta inteira, conferida por hash);
- a saída é imutável: a pasta do run não pode existir.

Para acrescentar outra onda a um release já combinado, a base entra como ``--curado`` com
``--curado-combinado``: os recortes nativos dela ficam aceitos no espaço ``t<dígito>``.

Uso (no contêiner, com a Gold principal em ``/lakehouse/gold``):

    python -I combinar_releases_sidra.py --curado curado.json --onda onda.json \
        --onda-raiz /onda --saida /lakehouse/gold/combinado/m1-20261206 \
        --nativo /lakehouse/gold/sidra_nativo --evidencias /m
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import resource
import shutil
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

import deltalake as dl
import polars as pl
import pyarrow as pa
import pyarrow.parquet as pq

from odb_modeling import contracts
from odb_modeling.model import category_column
from odb_processing.contracts import Contract
from odb_processing.quality import check_contract, check_required, check_unique
from odb_semantics import SemanticCatalog
from odb_semantics.capture_notes import merge_scope_notes

SHARED = (
    "indicator_observation",
    "dim_breakdown",
    "dim_category",
    "dim_classification",
    "dim_indicator",
    "dim_indicator_node",
    "dim_period",
    "dim_geography",
    "dim_geometry",
    "bridge_geography_ancestor",
    "bridge_period_ancestor",
)
COPIED = ("indicator_observation", "dim_breakdown")


class MergeError(RuntimeError):
    """Incompatibilidade que impede a combinação."""


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise MergeError(msg)


def require_disjoint(
    base: pl.LazyFrame, additional: pl.LazyFrame, keys: list[str], label: str
) -> None:
    """Recusa qualquer coordenada repetida, inclusive com o mesmo valor."""
    common = (
        base.select(keys)
        .join(additional.select(keys), on=keys, how="semi")
        .head(1)
        .collect(engine="streaming")
    )
    require(common.is_empty(), f"{label}: coordenadas já presentes; não sobrescrever a base")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def rss_mb() -> int:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024


def log(evid: Path, step: str, **data: Any) -> None:
    entry = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "step": step, "rss_mb": rss_mb(), **data}
    with (evid / "combinar-progresso.jsonl").open("a") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    print(json.dumps(entry, ensure_ascii=False), flush=True)


def local(uri: str, onda_raiz: str | None = None) -> str:
    path = uri.removeprefix("file://")
    if onda_raiz and path.startswith("/work/"):
        path = onda_raiz + path[len("/work") :]
    return path


def contract(name: str) -> Any:
    return getattr(contracts, name.upper())


def copy_files(
    table: dl.DeltaTable, src_root: str, dst: Path, cast_to: pa.Schema | None = None
) -> list[dict[str, Any]]:
    """Copia os Parquet ativos preservando o caminho relativo (partição hive).

    Com ``cast_to``, o arquivo é regravado nesse schema Arrow físico (por exemplo,
    ``string_view`` → ``large_string``) e conferido por igualdade de conteúdo com o
    original convertido: os valores não mudam, só a representação das strings.
    """
    out = []
    for f in table.file_uris():
        src = Path(f.removeprefix("file://"))
        rel = src.relative_to(src_root)
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        require(not target.exists(), f"Arquivo repetido na cópia: {rel}")
        if cast_to is None:
            shutil.copyfile(src, target)
            a, b = sha256(src), sha256(target)
            require(a == b, f"Cópia divergente: {rel}")
            out.append({"file": str(rel), "sha256": a, "bytes": target.stat().st_size})
            continue
        original = pq.read_table(src).select(cast_to.names).cast(cast_to)
        pq.write_table(original, target, compression="snappy")
        require(pq.read_table(target).equals(original), f"Regravação divergente: {rel}")
        out.append(
            {
                "file": str(rel),
                "sha256_origem": sha256(src),
                "sha256": sha256(target),
                "bytes": target.stat().st_size,
                "regravado": "schema Arrow físico conferido por igualdade",
                "conversoes_schema": {
                    field.name: {
                        "origem": str(field.type),
                        "destino": str(cast_to.field(field.name).type),
                    }
                    for field in pq.read_schema(src)
                    if field.name in cast_to.names and field.type != cast_to.field(field.name).type
                },
                "linhas": original.num_rows,
            }
        )
    return out


def combine_observation(cur: dict, ond: dict, args: argparse.Namespace, evid: Path) -> dict:
    name = "indicator_observation"
    a = dl.DeltaTable(local(cur[name]["uri"]), version=cur[name]["version"])
    b = dl.DeltaTable(local(ond[name]["uri"], args.onda_raiz), version=ond[name]["version"])
    for t in (a, b):
        require(t.metadata().partition_columns == ["dataset_id"], "Partição inesperada")
        require(t.protocol().min_reader_version == 1, "Protocolo Delta inesperado")
    sa = pl.scan_delta(local(cur[name]["uri"]), version=cur[name]["version"])
    sb = pl.scan_delta(local(ond[name]["uri"], args.onda_raiz), version=ond[name]["version"])
    ca = sa.group_by("dataset_id").agg(pl.len().alias("n")).collect(engine="streaming")
    cb = sb.group_by("dataset_id").agg(pl.len().alias("n")).collect(engine="streaming")
    common = set(ca["dataset_id"]) & set(cb["dataset_id"])
    append = getattr(args, "append_coordinates", False)
    require(append or not common, f"Datasets nos dois lados: {sorted(common)[:5]}")
    ia = set(sa.select("indicator_id").unique().collect(engine="streaming")["indicator_id"])
    ib = set(sb.select("indicator_id").unique().collect(engine="streaming")["indicator_id"])
    require(append or not ia & ib, "Indicadores nos dois lados")
    shared_ids = sorted(ia & ib)
    if shared_ids:
        maps = [
            source.filter(pl.col("indicator_id").is_in(shared_ids))
            .select("indicator_id", "dataset_id")
            .unique()
            .sort("indicator_id", "dataset_id")
            .collect(engine="streaming")
            for source in (sa, sb)
        ]
        require(maps[0].equals(maps[1]), "Indicador com dataset diferente no acréscimo")
        datasets = maps[0]["dataset_id"].unique().to_list()
        require_disjoint(
            sa.filter(pl.col("dataset_id").is_in(datasets)),
            sb.filter(pl.col("dataset_id").is_in(datasets)),
            list(contract(name).key),
            name,
        )
    dst = Path(args.saida) / name
    # Os dois escritores gravaram strings Arrow diferentes; vale o schema físico da onda.
    target = pq.read_schema(b.file_uris()[0]).remove_metadata()
    files = copy_files(b, local(ond[name]["uri"], args.onda_raiz), dst) + copy_files(
        a, local(cur[name]["uri"]), dst, cast_to=target
    )
    log(evid, "observacao_copiada", files=len(files))
    dl.convert_to_deltalake(
        str(dst),
        partition_by=dl.Schema([dl.Field("dataset_id", "string")]),
        partition_strategy="hive",
        collect_stats=True,
    )
    out = pl.scan_delta(str(dst), version=0)
    co = out.group_by("dataset_id").agg(pl.len().alias("n")).collect(engine="streaming")
    expected = pl.concat([ca, cb]).group_by("dataset_id").agg(pl.col("n").sum()).sort("dataset_id")
    require(co.sort("dataset_id").equals(expected), "Contagem por dataset diverge")
    return {
        "files": files,
        "rows": int(co["n"].sum()),
        "rows_curado": int(ca["n"].sum()),
        "rows_onda": int(cb["n"].sum()),
        "datasets": co.height,
        "indicators": len(ia | ib),
        "indicadores_comuns": len(ia & ib),
        "coordenadas_disjuntas": True,
    }


def combine_indicator_metadata(base: pl.DataFrame, additional: pl.DataFrame) -> pl.DataFrame:
    """Amplia só cobertura e contagem; nomes, unidades e métodos devem coincidir."""
    key = "indicator_id"
    both = base.join(additional, on=key, how="inner", suffix="_o")
    mutable = {"available_levels", "periods", "observation_count", "caveats"}
    fixed = [c for c in base.columns if c != key and c not in mutable]
    require(
        both.filter(
            pl.any_horizontal([~pl.col(c).eq_missing(pl.col(c + "_o")) for c in fixed])
        ).is_empty(),
        "dim_indicator: identidade, unidade ou método divergente no acréscimo",
    )
    rank = {"brasil": 0, "regiao": 1, "uf": 2, "municipio": 3}
    updated = []
    for row in both.iter_rows(named=True):
        levels = set(row["available_levels"]) | set(row["available_levels_o"])
        require(levels <= rank.keys(), "dim_indicator: nível fora do contrato de acréscimo")
        record = {c: row[c] for c in base.columns}
        record.update(
            available_levels=sorted(levels, key=rank.__getitem__),
            periods=sorted(set(row["periods"]) | set(row["periods_o"])),
            observation_count=row["observation_count"] + row["observation_count_o"],
            caveats=merge_scope_notes(row["caveats"], row["caveats_o"]),
        )
        updated.append(record)
    keys = both.select(key)
    return pl.concat(
        [
            base.join(keys, on=key, how="anti"),
            pl.DataFrame(updated, schema=base.schema),
            additional.join(base.select(key), on=key, how="anti"),
        ]
    )


def combine_breakdown_on_base(cur: dict, ond: dict, args: argparse.Namespace) -> dict:
    """Recortes sobre uma base já combinada (dezenas de milhões de linhas).

    Inverte os papéis da M1: os arquivos da base são copiados (regravados no schema
    físico da onda, conferidos por igualdade) e só as chaves novas da onda, pequena, são
    gravadas à parte. A base nunca é lida inteira em memória.
    """
    name = "dim_breakdown"
    key = list(contract(name).key)
    b = pl.read_delta(local(ond[name]["uri"], args.onda_raiz), version=ond[name]["version"])
    at = dl.DeltaTable(local(cur[name]["uri"]), version=cur[name]["version"])
    sa = pl.scan_delta(local(cur[name]["uri"]), version=cur[name]["version"])
    na = sa.select(pl.len()).collect(engine="streaming").item()
    in_a = sa.filter(pl.col(key[0]).is_in(b[key[0]].implode())).collect(engine="streaming")
    both = b.join(in_a, on=key, how="inner", suffix="_c")
    for col in (c for c in b.columns if c not in key):
        require(
            both.filter(~pl.col(col).eq_missing(pl.col(col + "_c"))).is_empty(),
            f"{name}: chave comum com {col} diferente",
        )
    only_b = b.join(in_a.select(key), on=key, how="anti")
    bt = dl.DeltaTable(local(ond[name]["uri"], args.onda_raiz), version=ond[name]["version"])
    schema = pq.read_schema(bt.file_uris()[0].removeprefix("file://")).remove_metadata()
    dst = Path(args.saida) / name
    files = copy_files(at, local(cur[name]["uri"]), dst, cast_to=schema)
    # A base já combinada pode conter arquivos de acréscimos anteriores. Um nome
    # fixo apagaria um deles na cópia candidata (caso de 10/12/2026, 44.625 recortes).
    extra = dst / f"part-onda-{uuid4().hex}.parquet"
    require(not extra.exists(), "Arquivo adicional de recortes já existe")
    pq.write_table(only_b.to_arrow().select(schema.names).cast(schema), extra)
    files.append({"file": extra.name, "sha256": sha256(extra), "bytes": extra.stat().st_size})
    dl.convert_to_deltalake(str(dst), collect_stats=True)
    out = pl.scan_delta(str(dst), version=0)
    n, uniq = (
        out.select(pl.len(), pl.col(key[0]).n_unique().alias("u"))
        .collect(engine="streaming")
        .row(0)
    )
    require(n == na + only_b.height, "Contagem de dim_breakdown diverge")
    require(uniq == n, "dim_breakdown com chave repetida")
    return {
        "files": files,
        "rows": n,
        "rows_onda_novas": only_b.height,
        "chaves_comuns": both.height,
    }


def combine_breakdown(cur: dict, ond: dict, args: argparse.Namespace, evid: Path) -> dict:
    name = "dim_breakdown"
    if getattr(args, "curado_combinado", False):
        return combine_breakdown_on_base(cur, ond, args)
    key = list(contract(name).key)
    a = pl.read_delta(local(cur[name]["uri"]), version=cur[name]["version"])
    bt = dl.DeltaTable(local(ond[name]["uri"], args.onda_raiz), version=ond[name]["version"])
    sb = pl.scan_delta(local(ond[name]["uri"], args.onda_raiz), version=ond[name]["version"])
    nb = sb.select(pl.len()).collect(engine="streaming").item()
    in_b = sb.filter(pl.col(key[0]).is_in(a[key[0]].implode())).collect(engine="streaming")
    both = a.join(in_b, on=key, how="inner", suffix="_o")
    for col in (c for c in a.columns if c not in key):
        require(
            both.filter(~pl.col(col).eq_missing(pl.col(col + "_o"))).is_empty(),
            f"{name}: chave comum com {col} diferente",
        )
    # O espaço "t<dígito>…" é dos recortes nativos (poda em odb_semantics.query). Uma base
    # já combinada (--curado-combinado) segue por combine_breakdown_on_base.
    reserved = a.filter(pl.col(key[0]).str.contains(r"^t[0-9]"))
    require(reserved.is_empty(), f"{name}: chave curada no espaço nativo: {reserved.head(3)}")
    only_a = a.join(in_b.select(key), on=key, how="anti")
    dst = Path(args.saida) / name
    files = copy_files(bt, local(ond[name]["uri"], args.onda_raiz), dst)
    first = next(dst.glob("*.parquet"))
    schema = pq.read_schema(first)
    extra = dst / f"part-curado-{uuid4().hex}.parquet"
    require(not extra.exists(), "Arquivo adicional de recortes já existe")
    pq.write_table(only_a.to_arrow().select(schema.names).cast(schema), extra)
    files.append({"file": extra.name, "sha256": sha256(extra), "bytes": extra.stat().st_size})
    dl.convert_to_deltalake(str(dst), collect_stats=True)
    n = pl.scan_delta(str(dst), version=0).select(pl.len()).collect(engine="streaming").item()
    require(n == nb + only_a.height, "Contagem de dim_breakdown diverge")
    uniq = (
        pl.scan_delta(str(dst), version=0)
        .select(pl.col(key[0]).n_unique())
        .collect(engine="streaming")
        .item()
    )
    require(uniq == n, "dim_breakdown com chave repetida")
    return {
        "files": files,
        "rows": n,
        "rows_curado_novas": only_a.height,
        "chaves_comuns": both.height,
    }


def combine_small(
    name: str, cur: dict, ond: dict, args: argparse.Namespace
) -> tuple[pl.DataFrame, dict]:
    key = list(contract(name).key)
    a = pl.read_delta(local(cur[name]["uri"]), version=cur[name]["version"])
    b = pl.read_delta(local(ond[name]["uri"], args.onda_raiz), version=ond[name]["version"])
    require(a.schema == b.schema, f"{name}: schema diferente")
    if name == "dim_indicator" and getattr(args, "append_coordinates", False):
        combined = combine_indicator_metadata(a, b)
        return combined, {
            "curado": a.height,
            "onda": b.height,
            "comuns": a.join(b.select(key), on=key, how="semi").height,
            "combinado": combined.height,
        }
    both = a.join(b, on=key, how="inner", suffix="_o")
    cols = [c for c in a.columns if c not in key]
    diff = (
        both.filter(pl.any_horizontal([~pl.col(c).eq_missing(pl.col(c + "_o")) for c in cols]))
        if cols
        else both.head(0)
    )
    info: dict[str, Any] = {"curado": a.height, "onda": b.height, "comuns": both.height}
    if name == "dim_indicator_node":
        roots = diff.filter(pl.col("depth") == 0)
        inner = diff.filter(pl.col("depth") > 0)
        if getattr(args, "curado_combinado", False):
            # Base já combinada: um nó interno comum às duas ondas (a pesquisa sob um
            # assunto) só pode diferir na ordem e no caminho herdado do rótulo da raiz;
            # vale o da base, como nas raízes.
            fixed = [c for c in cols if c not in ("sort_order", "path_labels")]
            require(
                inner.filter(
                    pl.any_horizontal([~pl.col(c).eq_missing(pl.col(c + "_o")) for c in fixed])
                    | (pl.col("path_labels").list.slice(1) != pl.col("path_labels_o").list.slice(1))
                ).is_empty(),
                "dim_indicator_node: nó interno comum com conteúdo diferente",
            )
            info["nos_internos_comuns"] = inner.height
        else:
            require(inner.is_empty(), "dim_indicator_node: conflito fora das raízes")
        require(
            diff.filter(
                ~pl.col("parent_key").eq_missing(pl.col("parent_key_o"))
                | (pl.col("node_type") != pl.col("node_type_o"))
            ).is_empty(),
            "dim_indicator_node: raiz comum com estrutura diferente",
        )
        relabel = dict(zip(roots["node_key"], roots["label"], strict=True))
        offset = int(a["sort_order"].max()) + 1
        root_of = pl.col("node_key").str.split("/").list.first()
        b2 = b.join(a.select(key), on=key, how="anti").with_columns(
            pl.when(root_of.is_in(list(relabel)))
            .then(
                pl.concat_list(
                    [
                        root_of.replace_strict(relabel, default=None),
                        pl.col("path_labels").list.slice(1),
                    ]
                )
            )
            .otherwise(pl.col("path_labels"))
            .alias("path_labels"),
            (pl.col("sort_order") + offset).cast(pl.Int32),
        )
        info.update(
            raizes_resolvidas=sorted(relabel),
            rotulos_raiz_trocados={
                r["node_key"]: [r["label_o"], r["label"]]
                for r in roots.to_dicts()
                if r["label"] != r["label_o"]
            },
            deslocamento_ordem_onda=offset,
        )
    else:
        require(diff.is_empty(), f"{name}: {diff.height} chaves comuns com atributos diferentes")
        b2 = b.join(a.select(key), on=key, how="anti")
    out = pl.concat([a, b2.select(a.columns)], how="vertical")
    require(out.select(key).is_unique().all(), f"{name}: chave repetida")
    info["combinado"] = out.height
    return out, info


def promote_facts(
    ond: dict, args: argparse.Namespace, evid: Path, excluded: set[str] | None = None
) -> list[dict]:
    out = []
    nativo = Path(args.nativo)
    nativo.mkdir(parents=True, exist_ok=True)
    facts = sorted(t for t in ond if t.startswith("fact_onda_t") and t not in (excluded or set()))
    for i, name in enumerate(facts):
        src = Path(local(ond[name]["uri"], args.onda_raiz))
        dst = nativo / name
        src_files = sorted(p for p in src.rglob("*") if p.is_file())
        if dst.exists():
            dst_files = sorted(p for p in dst.rglob("*") if p.is_file())
            require(
                [p.relative_to(dst) for p in dst_files] == [p.relative_to(src) for p in src_files]
                and all(sha256(x) == sha256(y) for x, y in zip(src_files, dst_files, strict=True)),
                f"{name}: destino existente diverge da origem",
            )
        else:
            shutil.copytree(src, dst)
        digest = hashlib.sha256()
        for p in src_files:
            digest.update(str(p.relative_to(src)).encode())
            digest.update(sha256(p).encode())
        version = dl.DeltaTable(str(dst)).version()
        require(version == ond[name]["version"], f"{name}: versão promovida diverge")
        out.append(
            {
                "table_id": name,
                "uri": f"file://{args.nativo_uri}/{name}",
                "version": version,
                "contract": ond[name]["contract"],
                "quality": ond[name]["quality"],
                "tree_sha256": digest.hexdigest(),
            }
        )
        if i % 500 == 0:
            log(evid, "fatos_promovidos", done=i + 1, total=len(facts))
    return out


def fact_frame(
    path: str, version: int, ct: Contract, *, upgrade_legacy_precision: bool = False
) -> tuple[pl.LazyFrame, list[str]]:
    """Admite só a elevação exata 38,6 → 38,13 da ADR-0053, quando explícita."""
    frame = pl.scan_delta(path, version=version)
    actual = frame.collect_schema()
    legacy = [
        column
        for column, dtype in ct.frame_schema().items()
        if dtype == pl.Decimal(38, 13) and actual.get(column) == pl.Decimal(38, 6)
    ]
    if upgrade_legacy_precision and legacy:
        frame = frame.with_columns(pl.col(column).cast(pl.Decimal(38, 13)) for column in legacy)
    return frame, legacy if upgrade_legacy_precision else []


def check_legacy_values(
    name: str, cur: dict, frame: pl.LazyFrame, catalog: SemanticCatalog, columns: list[str]
) -> list[str]:
    """Exige igualdade do fato legado com as observações antes de elevar a escala."""
    classifications = catalog.fact(name).classifications
    indicators = [i for i in catalog.indicators if i.fact == name and i.column in columns]
    require({i.column for i in indicators} == set(columns), f"{name}: medida legada sem indicador")
    keys = ["geography_key", "period", *classifications.values()]
    source = cur["indicator_observation"]
    for indicator in indicators:
        observation = (
            pl.scan_delta(local(source["uri"]), version=source["version"])
            .filter(
                (pl.col("dataset_id") == indicator.dataset)
                & (pl.col("indicator_id") == indicator.id)
            )
            .select("geography_key", "period", "value", "breakdown_key")
            .collect(engine="streaming")
        )
        require(not observation.is_empty(), f"{name}: observação legada ausente")
        if classifications:
            # Mesma chave usada pelo modelador: comparar marginais ou somas não
            # prova as células de fatos como a 10008 (ADR-0053 e D-6).
            observation = observation.with_columns(
                category_column(cid).alias(column) for cid, column in classifications.items()
            )
            canonical = pl.concat_list(list(classifications.values())).list.sort().list.join("|")
            require(
                observation.filter(
                    pl.any_horizontal(pl.col(c).is_null() for c in classifications.values())
                    | (canonical != pl.col("breakdown_key"))
                ).is_empty(),
                f"{name}: recorte legado incompleto ou incompatível com as classificações",
            )
        else:
            require(
                (observation["breakdown_key"] == "none").all(),
                f"{name}: observação legada com recortes fora do contrato",
            )
        fact = frame.select(*keys, pl.col(indicator.column).alias("_value")).collect(
            engine="streaming"
        )
        require(
            not observation.select(keys).is_duplicated().any()
            and not fact.select(keys).is_duplicated().any(),
            f"{name}: coordenada legada repetida; reconciliação exige chaves únicas",
        )
        joined = observation.with_columns(pl.lit(True).alias("_observation")).join(
            fact.with_columns(pl.lit(True).alias("_fact")), on=keys, how="full", coalesce=True
        )
        require(
            joined.filter(
                pl.col("_observation").is_null()
                | pl.col("_fact").is_null()
                | ~pl.col("value").eq_missing(pl.col("_value"))
            ).is_empty(),
            f"{name}: valor legado diverge das observações; não elevar por inferência",
        )
    return [i.id for i in indicators]


def combine_fact(
    name: str,
    cur: dict,
    ond: dict,
    args: argparse.Namespace,
    catalog: SemanticCatalog,
) -> tuple[dict, dict]:
    """Acrescenta linhas de fato com mesmo grão e schema, sem coordenadas comuns."""
    ct = contracts.fact_contract(catalog, catalog.fact(name), flags=False)
    require(cur[name]["contract"] == ond[name]["contract"] == ct.version, f"{name}: contrato mudou")
    pa_base = local(cur[name]["uri"])
    pa_additional = local(ond[name]["uri"], args.onda_raiz)
    base, upgraded = fact_frame(
        pa_base,
        cur[name]["version"],
        ct,
        upgrade_legacy_precision=getattr(args, "upgrade_legacy_precision", False),
    )
    additional = pl.scan_delta(pa_additional, version=ond[name]["version"])
    for frame in (base, additional):
        empty = frame.head(0).collect()
        result = check_contract(empty, ct)
        require(result.status.value == "pass", f"{name}: schema incompatível: {result}")
    checked_legacy = check_legacy_values(name, cur, base, catalog, upgraded) if upgraded else []
    require_disjoint(base, additional, list(ct.key), name)
    a = dl.DeltaTable(pa_base, version=cur[name]["version"])
    b = dl.DeltaTable(pa_additional, version=ond[name]["version"])
    require(
        a.protocol().min_reader_version == b.protocol().min_reader_version == 1,
        f"{name}: protocolo Delta fora do contrato",
    )
    require(
        a.metadata().partition_columns == b.metadata().partition_columns == [],
        f"{name}: partição física fora do contrato",
    )
    dst = Path(args.saida) / name
    schema = pq.read_schema(b.file_uris()[0].removeprefix("file://")).remove_metadata()
    files = copy_files(b, pa_additional, dst) + copy_files(a, pa_base, dst, cast_to=schema)
    dl.convert_to_deltalake(str(dst), collect_stats=True)
    counts = [f.select(pl.len()).collect(engine="streaming").item() for f in (base, additional)]
    rows = pl.scan_delta(str(dst), version=0).select(pl.len()).collect(engine="streaming").item()
    require(rows == sum(counts), f"{name}: linhas perdidas no acréscimo")
    info = {
        "rows": rows,
        "rows_curado": counts[0],
        "rows_onda": counts[1],
        "coordenadas_disjuntas": True,
        "key": list(ct.key),
        "precisao_legada_elevada": upgraded,
        "indicadores_legados_reconciliados": checked_legacy,
        "files": files,
    }
    ref = {
        "table_id": name,
        "uri": f"file://{args.saida_uri}/{name}",
        "version": 0,
        "contract": ct.version,
        "quality": "passed",
    }
    return ref, info


def main() -> None:  # noqa: PLR0915 - etapas sequenciais com provas explícitas
    p = argparse.ArgumentParser()
    p.add_argument("--curado", required=True)
    p.add_argument("--onda", required=True)
    p.add_argument("--onda-raiz", required=True)
    p.add_argument("--saida", required=True)
    p.add_argument("--saida-uri", help="URI publicada da saída (padrão: igual a --saida)")
    p.add_argument("--nativo", required=True)
    p.add_argument("--nativo-uri", help="URI publicada dos fatos nativos (padrão: --nativo)")
    p.add_argument("--evidencias", required=True)
    p.add_argument(
        "--acrescentar-coordenadas",
        dest="append_coordinates",
        action="store_true",
        help="aceita indicadores existentes apenas em coordenadas novas, sem substituir células",
    )
    p.add_argument("--semantica-onda", help="catálogo necessário ao acréscimo de fatos existentes")
    p.add_argument(
        "--elevar-precisao-legada",
        dest="upgrade_legacy_precision",
        action="store_true",
        help="no acréscimo, admite só Decimal(38,6) → Decimal(38,13), sem mudar valores ou versões",
    )
    p.add_argument(
        "--curado-combinado",
        action="store_true",
        help="o lado curado já é um release combinado (traz recortes nativos de outra onda)",
    )
    args = p.parse_args()
    args.saida_uri = args.saida_uri or args.saida
    args.nativo_uri = args.nativo_uri or args.nativo
    evid = Path(args.evidencias)
    cur = {t["table_id"]: t for t in json.loads(Path(args.curado).read_text())}
    ond = {t["table_id"]: t for t in json.loads(Path(args.onda).read_text())}
    require(set(SHARED) <= set(cur) and set(SHARED) <= set(ond), "Tabela compartilhada ausente")
    others_cur = sorted(set(cur) - set(SHARED))
    others_ond = sorted(set(ond) - set(SHARED))
    common_facts = set(others_cur) & set(others_ond)
    require(args.append_coordinates or not common_facts, "Fato temático nos dois releases")
    require(all(t.startswith("fact_onda_t") for t in others_ond), "Tabela nativa inesperada")
    if args.append_coordinates and not args.curado_combinado:
        p.error("--acrescentar-coordenadas exige --curado-combinado")
    if args.upgrade_legacy_precision and not args.append_coordinates:
        p.error("--elevar-precisao-legada exige --acrescentar-coordenadas")
    if common_facts and not args.semantica_onda:
        p.error("fatos existentes exigem --semantica-onda")
    catalog = (
        SemanticCatalog.model_validate_json(Path(args.semantica_onda).read_text())
        if args.semantica_onda
        else None
    )
    # Identidade/método são conferidos antes de copiar a observação inteira.
    indicator_frame = (
        combine_small("dim_indicator", cur, ond, args) if args.append_coordinates else None
    )
    out_root = Path(args.saida)
    require(not out_root.exists(), f"Saída já existe: {out_root}")
    out_root.mkdir(parents=True)
    t0 = time.time()
    report: dict[str, Any] = {
        "curado": args.curado,
        "onda": args.onda,
        "tabelas": {},
        "acrescimo_coordenadas": args.append_coordinates,
    }
    report["tabelas"]["indicator_observation"] = combine_observation(cur, ond, args, evid)
    log(
        evid,
        "observacao_ok",
        **{k: v for k, v in report["tabelas"]["indicator_observation"].items() if k != "files"},
    )
    report["tabelas"]["dim_breakdown"] = combine_breakdown(cur, ond, args, evid)
    log(evid, "recortes_ok", rows=report["tabelas"]["dim_breakdown"]["rows"])
    checks = []
    for name in SHARED:
        if name in COPIED:
            continue
        frame, info = (
            indicator_frame
            if name == "dim_indicator" and indicator_frame is not None
            else combine_small(name, cur, ond, args)
        )
        ct = contract(name)
        results = [check_contract(frame, ct), check_required(frame, ct), check_unique(frame, ct)]
        require(all(r.status.value == "pass" for r in results), f"{name}: {results}")
        checks += [{"table": name, "check": r.check_id, "status": r.status.value} for r in results]
        frame.write_delta(str(out_root / name), mode="error")
        report["tabelas"][name] = info
        log(
            evid,
            "dimensao_ok",
            table=name,
            **{k: v for k, v in info.items() if k in ("combinado", "comuns")},
        )
    for name in COPIED:
        ct = contract(name)
        empty = pl.scan_delta(str(out_root / name), version=0).head(0).collect()
        expected = ct.frame_schema()
        # A conversão põe a coluna de partição no fim; o contrato vale por nome e tipo.
        r = check_contract(empty.select(list(expected)), ct)
        require(r.status.value == "pass", f"{name}: {r}")
        checks.append({"table": name, "check": r.check_id, "status": r.status.value})
        report["tabelas"][name]["ordem_fisica_igual_ao_contrato"] = list(empty.columns) == list(
            expected
        )
    facts = promote_facts(ond, args, evid, excluded=common_facts)
    combined_facts = []
    for name in sorted(common_facts):
        require(catalog is not None, f"{name}: catálogo do fato não informado")
        ref, info = combine_fact(name, cur, ond, args, catalog)
        combined_facts.append(ref)
        report["tabelas"][name] = info
    log(evid, "fatos_ok", total=len(facts))
    manifest = [
        {
            "table_id": name,
            "uri": f"file://{args.saida_uri}/{name}",
            "version": 0,
            "contract": contract(name).version,
            "quality": "passed",
        }
        for name in SHARED
    ]
    manifest += [cur[name] for name in others_cur if name not in common_facts]
    manifest += combined_facts
    manifest += [{k: v for k, v in f.items() if k != "tree_sha256"} for f in facts]
    report["fatos_nativos"] = facts
    report["checks"] = checks
    report["segundos"] = round(time.time() - t0, 1)
    report["rss_max_mb"] = rss_mb()
    (evid / "manifesto-combinado.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1)
    )
    (evid / "combinar-relatorio.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    log(evid, "concluido", tabelas=len(manifest), segundos=report["segundos"])


if __name__ == "__main__":
    os.umask(0o022)
    main()
