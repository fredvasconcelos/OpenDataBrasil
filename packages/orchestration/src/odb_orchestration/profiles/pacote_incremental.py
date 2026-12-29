"""E8 incremental (ADR-0063): portal da base + só o que a remessa acrescenta.

O combinado servido pela base (curado + nativo, Sinesp e a união dos % da ADR-0056)
não é recombinado: a recombinação completa não reproduz o que veio depois dela. A etapa
``portal`` do pacote é trocada por ``portal_acrescimo``:

1. KPIs nativos novos da remessa no lugar que a combinação completa daria
   (``portal_incremental.acrescentar``);
2. cada % oficial novo provado pela regra da ADR-0056 (``percentuais.provar``): unido à
   básica só se todas as células publicadas se reproduzem; senão fica separado e vai
   para a fila de decisões, com a prova;
3. decisões anteriores mantidas e novas acrescentadas (``decisoes_para_aplicar``),
   aplicadas pelo próprio ``unir_percentuais_oficiais.py`` da árvore do release;
4. Total sem valor na fonte e KPI vazio (ADR-0064, ``totais``): nos KPIs novos e, com
   ``--revisar-totais-base``, uma vez em todo o portal da base.

As demais etapas do pacote (índice, navegação, famílias, camadas) são as de sempre.
"""

from __future__ import annotations

import json
import runpy
from pathlib import Path
from typing import Any

import polars as pl

from odb_orchestration import percentuais, totais
from odb_orchestration.checks import afirmar, comparar
from odb_orchestration.model import ContratoError
from odb_orchestration.portal_incremental import acrescentar
from odb_orchestration.profiles import pacote
from odb_orchestration.runner import Contexto, Etapa
from odb_orchestration.sidra_fila import descritores

OBS = "indicator_observation"
CATEGORIAS = "dim_category"
COLUNAS = ["indicator_id", "geography_key", "period", "breakdown_key", "value"]


def _json(caminho: Path) -> Any:
    return json.loads(caminho.read_text(encoding="utf-8"))


def _gravar(caminho: Path, dados: Any) -> str:
    caminho.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
    return pacote._sha(caminho)


def _kpis(portal: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {k["id"]: k for t in portal["themes"] for s in t["subthemes"] for k in s["kpis"]}


def _tabelas_do_release(ctx: Contexto) -> dict[str, tuple[str, int]]:
    """Tabela → (caminho, versão) do manifesto montado na E7."""
    manifesto = _json(Path(ctx.saidas["montar_manifesto"]["manifesto"]))
    return {t["table_id"]: (t["uri"].removeprefix("file://"), int(t["version"])) for t in manifesto}


def _normalizar(portal: dict[str, Any], panorama: dict[str, Any]) -> tuple[Any, Any]:
    """Mesmos modelos e mesma serialização da combinação completa."""
    from odb_semantics import Panorama  # noqa: PLC0415 - só no worker
    from odb_semantics.portal import PortalConfig  # noqa: PLC0415

    return (
        PortalConfig.model_validate(portal).model_dump(mode="json"),
        Panorama.model_validate(panorama).model_dump(mode="json", exclude_defaults=True),
    )


def _provar_novos(ctx: Contexto, portal: dict[str, Any], novos: list[str]) -> list[dict[str, Any]]:
    """Prova da ADR-0056 para cada % oficial novo, com as células da Gold do release."""
    pcts = sorted(k for k in novos if percentuais.basica_de(k) is not None)
    if not pcts:
        return []
    tabelas = {k.split("_")[1].removeprefix("t") for k in pcts}
    todos = descritores(
        pacote._par(ctx, "raiz_descritores"),
        pacote._par(ctx, "descritores"),
    )
    faltam = sorted(tabelas - set(todos))
    if faltam:
        msg = f"descritor ausente para tabela com % novo: {faltam}"
        raise ContratoError(msg)
    gold = _tabelas_do_release(ctx)
    cam, ver = gold[CATEGORIAS]
    totais = dict(
        pl.scan_delta(cam, version=ver)
        .filter("is_total")
        .select("classification_id", "category_key")
        .collect()
        .iter_rows()
    )
    ids = pcts + [percentuais.basica_de(p) for p in pcts]
    cam, ver = gold[OBS]
    obs = (
        pl.scan_delta(cam, version=ver)
        .filter(pl.col("indicator_id").is_in(ids))
        .select(COLUNAS)
        .collect(engine="streaming")
    )
    kpis = _kpis(portal)
    saida = []
    for p in pcts:
        b = percentuais.basica_de(p)
        t = p.split("_")[1].removeprefix("t")
        saida.append(
            percentuais.provar(
                p,
                kpi_basica=kpis.get(str(b)),
                primeiras=percentuais.primeiras_categorias(todos[t][0]),
                totais_gold=totais,
                observacoes=obs.filter(pl.col("indicator_id").is_in([p, b])),
            )
        )
    return saida


def _celulas(ctx: Contexto, indicadores: list[str]) -> pl.DataFrame:
    """Células dos indicadores, com as classificações detalhadas (fora do Total).

    Só para os poucos indicadores suspeitos: o detalhe vem apenas dos recortes deles.
    """
    gold = _tabelas_do_release(ctx)
    cam, ver = gold[OBS]
    obs = (
        pl.scan_delta(cam, version=ver)
        .filter(pl.col("indicator_id").is_in(indicadores))
        .select("indicator_id", "breakdown_key", "value_status")
        .collect(engine="streaming")
    )
    chaves = obs["breakdown_key"].unique().to_list()
    cam, ver = gold[CATEGORIAS]
    categorias = pl.scan_delta(cam, version=ver).select(
        "category_key", "classification_id", "is_total"
    )
    cam, ver = gold["dim_breakdown"]
    detalhe = (
        pl.scan_delta(cam, version=ver)
        .filter(pl.col("breakdown_key").is_in(chaves))
        .select("breakdown_key", "category_keys")
        .explode("category_keys")
        .join(categorias, left_on="category_keys", right_on="category_key", how="left")
        .group_by("breakdown_key")
        .agg(detalhadas=pl.col("classification_id").filter(pl.col("is_total").not_()).drop_nulls())
        .collect()
    )
    return obs.join(detalhe, on="breakdown_key", how="left").with_columns(
        pl.col("detalhadas").fill_null(pl.lit([], dtype=pl.List(pl.String)))
    )


def _aberturas(ctx: Contexto, indicadores: list[str]) -> pl.LazyFrame:
    """Só as células de abertura (todas as classificações no Total) dos indicadores."""
    gold = _tabelas_do_release(ctx)
    cam, ver = gold["dim_breakdown"]
    abertura = (
        pl.scan_delta(cam, version=ver)
        .filter(pl.col("non_total_count") == 0)
        .select("breakdown_key")
    )
    cam, ver = gold[OBS]
    return (
        pl.scan_delta(cam, version=ver)
        .filter(pl.col("indicator_id").is_in(indicadores))
        .select("indicator_id", "breakdown_key", "value_status")
        .join(abertura, on="breakdown_key", how="semi")
    )


def _avaliar_totais(
    ctx: Contexto, portal: dict[str, Any], novos: list[str]
) -> dict[str, dict[str, Any]]:
    """Decisões da ADR-0064 para os indicadores dos KPIs avaliados."""
    kpis = _kpis(portal)
    revisar = bool(ctx.parametros.get("revisar_totais_base"))
    avaliados = kpis.values() if revisar else [kpis[k] for k in novos if k in kpis]
    ordem = {
        str(k["indicator"]): [str(d["classification"]) for d in k["dimensions"]] for k in avaliados
    }
    if not ordem:
        return {}
    abertura = totais.aberturas(_aberturas(ctx, sorted(ordem)))
    suspeitos = abertura.filter(pl.col("nao_se_aplica") == pl.col("celulas"))[
        "indicator_id"
    ].to_list()
    if not suspeitos:
        return {}
    return totais.avaliar(_celulas(ctx, suspeitos), ordem)


def portal_acrescimo(ctx: Contexto) -> dict[str, Any]:
    """Portal e panorama da base + KPIs novos, com a prova dos % novos (ADR-0063)."""
    destino = ctx.pasta / "portal"
    destino.mkdir(parents=True, exist_ok=True)
    nativo = ctx.pasta / "catalogo-nativo"
    base = pacote._par(ctx, "portal_combinado_base")
    base_pan = pacote._par(ctx, "panorama_combinado_base")
    portal_base = _json(base)
    nativo_novo = _json(nativo / "portal.json")
    portal, panorama, rel = acrescentar(
        script=pacote._script(ctx, "combinar_portal_sidra"),
        portal_base=portal_base,
        panorama_base=_json(base_pan),
        nativo_base=_json(pacote._par(ctx, "catalogo_base") / "portal.json"),
        nativo_novo=nativo_novo,
        semantica_nova=_json(nativo / "semantic.json"),
        pares=ctx.pasta / "evidencias" / "pares_d3" / "pares-d3.csv",
        substituidas=pacote._codigo(ctx) / "configs/catalog/tabelas-substituidas.toml",
    )
    versao_base = str(portal_base["config_version"]).split("+")[0]
    portal["config_version"] = f"{versao_base}+{nativo_novo['config_version']}"
    portal, panorama = _normalizar(portal, panorama)
    ctx.checar(
        comparar(
            "pacote.acrescimo.base_preservada",
            sorted(_kpis(portal_base)),
            sorted(set(_kpis(portal)) - set(rel["kpis_novos"])),
            "todos os KPIs da base continuam no portal, e só os novos entram",
        )
    )
    provas = _provar_novos(ctx, portal, rel["kpis_novos"])
    anteriores = _json(pacote._par(ctx, "decisoes_percentuais_base"))
    decisoes = percentuais.decisoes_para_aplicar(anteriores, provas, set(_kpis(portal)))
    caminho_decisoes = destino / "decisoes-percentuais.json"
    _gravar(caminho_decisoes, decisoes)
    (destino / "prova-percentuais.json").write_text(
        json.dumps(provas, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    uniao = runpy.run_path(str(pacote._script(ctx, "unir_percentuais_oficiais")))
    portal, panorama, rel_pct = uniao["aplicar"](
        portal, panorama, uniao["carregar_decisoes"](decisoes)
    )
    uniao["_validar"](portal)
    separados = [d for d in provas if d["decisao"] != "unir"]
    for d in separados:
        ctx.pedir_decisao(
            f"% oficial {d['percentual']} mantido separado de {d['basica']} "
            f"({d['motivo']}; prova {d.get('prova', {})})",
            tabela=d["tabela"],
            evidencia=str(destino / "prova-percentuais.json"),
        )
    ctx.checar(
        afirmar(
            "pacote.acrescimo.percentuais_decididos",
            all(d["decisao"] in {"unir", "manter_separado"} for d in provas),
            f"{len(provas)} % novos: {len(provas) - len(separados)} unidos, "
            f"{len(separados)} separados (fila de decisões)",
        )
    )
    rel_pct_kpis = rel_pct["kpis_depois"]
    ctx.checar(
        comparar(
            "pacote.acrescimo.kpis",
            len(_kpis(portal_base)) + len(rel["kpis_novos"]) - (len(provas) - len(separados)),
            rel_pct_kpis,
            "KPIs = base + novos - % novos unidos",
        )
    )
    decisoes_totais = _avaliar_totais(ctx, portal, rel["kpis_novos"])
    antes = len(_kpis(portal))
    portal, panorama, rel_tot = totais.aplicar(portal, panorama, decisoes_totais)
    portal, panorama = _normalizar(portal, panorama)
    (destino / "totais-sem-valor.json").write_text(
        json.dumps(
            {"schema": "totais-sem-valor/1", "decisoes": decisoes_totais, **rel_tot},
            ensure_ascii=False,
            indent=1,
        )
        + "\n",
        encoding="utf-8",
    )
    ctx.checar(
        comparar(
            "pacote.totais.kpis",
            antes - len(rel_tot["retirados"]),
            len(_kpis(portal)),
            f"ADR-0064: {len(rel_tot['detalhados'])} KPIs abrem detalhados, "
            f"{len(rel_tot['retirados'])} KPIs sem valor saem do portal",
        )
    )
    portal_sha = _gravar(destino / "portal-combinado.json", portal)
    panorama_sha = _gravar(destino / "panorama-combinado.json", panorama)
    (destino / "relatorio.json").write_text(
        json.dumps({"acrescimo": rel, "percentuais": rel_pct}, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
    )
    return {
        "totais_detalhados": len(rel_tot["detalhados"]),
        "totais_retirados": len(rel_tot["retirados"]),
        "kpis_novos": len(rel["kpis_novos"]),
        "subtemas_novos": rel["subtemas_novos"],
        "temas_novos": rel["temas_novos"],
        "percentuais_novos": len(provas),
        "percentuais_unidos": len(provas) - len(separados),
        "kpis": len(_kpis(portal)),
        "portal_sha256": portal_sha,
        "panorama_sha256": panorama_sha,
        "decisoes_sha256": pacote._sha(caminho_decisoes),
    }


def etapas() -> list[Etapa]:
    """Sequência da E8 com o portal por acréscimo no lugar da combinação completa."""
    sequencia = []
    for original in pacote.etapas():
        etapa = original
        if original.id == "portal":
            etapa = Etapa(
                "portal",
                "portal da base + acréscimo da remessa (ADR-0063)",
                portal_acrescimo,
                pacote.entradas_script("combinar_portal_sidra", "unir_percentuais_oficiais"),
            )
        sequencia.append(etapa)
    return sequencia
