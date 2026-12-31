"""Leitura do catálogo de BI e resolução de recortes sem consultar a Gold."""

from __future__ import annotations

import hashlib
import json
import re
import zlib
from dataclasses import replace
from pathlib import Path
from threading import Lock

from odb_api.families import Families, translate
from odb_api.gold import NotFoundError
from odb_semantics import SemanticError
from odb_semantics.bi import (
    BI_FILE,
    ArquivoBi,
    BiDimensao,
    BiKpiMetadata,
    Classe,
    ConferenciaIndicador,
    FlatRequest,
    RecorteBi,
    conferir_bi,
)
from odb_semantics.geography import LEVELS_BY_ID, is_ancestor_level
from odb_semantics.periods import periods_at


class BiCatalogUnavailableError(RuntimeError):
    """Catálogo de BI ausente, incompatível ou inválido."""


def _familias(pasta: Path, arquivo: ArquivoBi) -> Families:
    dados = (pasta / "familias.json").read_bytes()
    soma = pasta / "familias.json.sha256"
    if soma.exists() and soma.read_text().strip() != hashlib.sha256(dados).hexdigest():
        raise ValueError("SHA-256 divergente no registro de famílias")
    familias = Families(json.loads(dados))
    if familias.release_id != arquivo.release_id:
        raise ValueError("Registro de famílias de outro release")
    for chave, familia in familias.by_id.items():
        membros = familia["members"]
        base = familia["base"]
        if not any(m["kpi_id"] == base["kpi_id"] and m["table"] == base["table"] for m in membros):
            raise ValueError("Base ausente da família")
        if chave in arquivo.kpis or any(not o.get("label") for o in familia["options"]):
            raise ValueError("Identificador de família ou rótulo de opção inválido")
        for membro in membros:
            tabela = membro["table"]
            if not isinstance(tabela, str) or not tabela.isdecimal():
                raise ValueError("Identificador de tabela inválido na família")
            ficha = arquivo.kpis[membro["kpi_id"]]
            mapa, _ = familias.mappings(chave, tabela)
            if set(membro["options"]) != mapa.keys() or not set(mapa.values()) <= {
                d.classification_id for d in ficha.dimensions
            }:
                raise ValueError("Opções de família incompatíveis com o membro")
    return familias


def _na_janela(nivel: str, within: str | None) -> bool:
    if within is None:
        return True
    ancestral = within.partition(":")[0]
    if ancestral not in LEVELS_BY_ID or not re.fullmatch(r"[a-z_]{2,32}:[0-9A-Za-z]{1,16}", within):
        raise SemanticError("Recorte territorial inválido")
    return nivel == ancestral or is_ancestor_level(ancestral, nivel)


def _cobre(ficha: BiKpiMetadata, pedido: FlatRequest) -> bool:
    if pedido.level not in ficha.levels:
        return False
    periodos = ficha.periods_by_level[pedido.level]
    if pedido.grain is not None:
        if pedido.grain not in ficha.time_grains:
            return False
        if pedido.grain != ficha.time_grains[0]:
            periodos = tuple(periods_at(periodos, pedido.grain))
    return set(pedido.periods) <= set(periodos)


def _validar_filtro(dim: BiDimensao, chaves: set[str], detalhada: bool) -> None:
    if not chaves <= dim.categories.keys() | dim.explorable_categories.keys():
        raise SemanticError("Categoria fora das dimensões expostas do KPI")
    if not dim.sum_categories:
        if not detalhada and len(chaves) > 1 and chaves != dim.categories.keys():
            raise SemanticError("A dimensão não permite somar categorias sem detalhamento")
        if detalhada:
            return
    for origem in chaves:
        chave = origem
        while chave in dim.parent_category_key:
            chave = dim.parent_category_key[chave]
            if chave in chaves:
                raise SemanticError("Pai e filho não podem compor o mesmo filtro de soma")


def _validar(ficha: BiKpiMetadata, pedido: FlatRequest) -> None:
    if not _cobre(ficha, pedido) or not _na_janela(pedido.level, pedido.within):
        raise SemanticError("Nível, grão ou período indisponível neste recorte")
    if pedido.correction is not None and pedido.correction not in ficha.corrections:
        raise SemanticError("Correção indisponível para o KPI")
    dimensoes = {d.classification_id: d for d in ficha.dimensions}
    filtros: dict[str, set[str]] = {}
    for chave in pedido.categories:
        filtros.setdefault(chave.partition(":")[0], set()).add(chave)
    detalhes = set(pedido.dimensions)
    usadas = detalhes | filtros.keys()
    if not usadas <= dimensoes.keys():
        raise SemanticError("Dimensão indisponível para o KPI")
    for cid in usadas:
        dim = dimensoes[cid]
        if dim.levels and pedido.level not in dim.levels:
            raise SemanticError("Dimensão indisponível neste nível")
        if cid in filtros:
            _validar_filtro(dim, filtros[cid], cid in detalhes)
    if (
        ficha.exclusive_dimensions
        and len(usadas) > 1
        and (
            pedido.level not in ficha.crossed_levels
            or not any(usadas <= set(g) for g in ficha.crossed)
        )
    ):
        raise SemanticError("As dimensões não se cruzam neste nível")


class BiCatalog:
    """Leitor de metadados de BI por release."""

    def __init__(self, root: Path | None) -> None:
        self._raiz = root
        self._cache: dict[str, tuple[ArquivoBi, Families | None]] = {}
        self._trava = Lock()

    def _ler(self, release_id: str) -> tuple[ArquivoBi, Families | None]:
        if not self._raiz or Path(release_id).name != release_id or release_id in ("", ".."):
            raise BiCatalogUnavailableError("Catálogo de BI indisponível")
        with self._trava:
            if release_id in self._cache:
                return self._cache[release_id]
            pasta = self._raiz / release_id
            try:
                arquivo = conferir_bi(
                    (pasta / BI_FILE).read_bytes(),
                    (pasta / (BI_FILE + ".sha256")).read_text(),
                    release_id,
                )
                familias = _familias(pasta, arquivo) if arquivo.familias else None
            except (
                OSError,
                EOFError,
                zlib.error,
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
            ) as exc:
                raise BiCatalogUnavailableError("Catálogo de BI ausente ou inválido") from exc
            self._cache[release_id] = arquivo, familias
            return arquivo, familias

    def get(self, release_id: str, kpi_id: str) -> BiKpiMetadata:
        """Obtém o KPI nativo ou a ficha base de uma família."""
        arquivo, familias = self._ler(release_id)
        if familias and kpi_id in familias.by_id:
            kpi_id = familias.by_id[kpi_id]["base"]["kpi_id"]
        if kpi_id not in arquivo.kpis:
            raise NotFoundError(f"KPI inexistente: {kpi_id}")
        return arquivo.kpis[kpi_id]

    def conferencia(self, release_id: str, indicator_id: str) -> ConferenciaIndicador | None:
        """Obtém o resumo estatístico, quando disponível."""
        arquivo, _ = self._ler(release_id)
        return arquivo.conferencia_municipios.get(indicator_id)

    def resolver(self, release_id: str, pedido: FlatRequest) -> RecorteBi:
        """Resolve o membro efetivo e valida os metadados do pedido."""
        arquivo, familias = self._ler(release_id)
        nativo = pedido
        if familias and pedido.kpi_id in familias.by_id:
            opcoes = set(pedido.dimensions) | {c.partition(":")[0] for c in pedido.categories}
            membro = familias.member_for(
                pedido.kpi_id, opcoes, lambda k: _cobre(arquivo.kpis[k], pedido)
            )
            mapa, _ = familias.mappings(pedido.kpi_id, membro["table"])
            if not opcoes <= mapa.keys():
                raise SemanticError("Opção indisponível para a família")
            nativo = replace(
                pedido,
                kpi_id=membro["kpi_id"],
                dimensions=translate(pedido.dimensions, mapa),
                categories=translate(pedido.categories, mapa),
            )
        ficha = self.get(release_id, nativo.kpi_id)
        _validar(ficha, nativo)
        resultado = arquivo.conferencia_municipios.get(ficha.indicator_id)
        return RecorteBi(release_id, pedido, nativo, ficha, resultado)

    def sugestao(
        self, release_id: str, kpi_id: str, *, within: str | None = None
    ) -> tuple[Classe | None, tuple[str, ...]]:
        """Devolve a classe e os níveis sugeridos na janela."""
        arquivo, familias = self._ler(release_id)
        ficha = self.get(release_id, kpi_id)
        fichas = [ficha]
        if familias and kpi_id in familias.by_id:
            fichas = [arquivo.kpis[m["kpi_id"]] for m in familias.by_id[kpi_id]["members"]]
        classes = {
            resultado.classe
            if (resultado := arquivo.conferencia_municipios.get(f.indicator_id))
            else None
            for f in fichas
        }
        classe = classes.pop() if len(classes) == 1 else None
        candidatos: tuple[str, ...] = ()
        if classe == "soma_confere":
            candidatos = ("municipio",)
        elif classe == "soma_diverge":
            candidatos = ("municipio", "uf", "brasil")
        return classe, tuple(n for n in candidatos if n in ficha.levels and _na_janela(n, within))
