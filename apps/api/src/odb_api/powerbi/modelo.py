"""Tipos do plano de geração de modelos Power BI."""

from __future__ import annotations

from dataclasses import dataclass

from odb_api.flat_schema import FlatColumn
from odb_semantics.bi import Classe, FlatRequest, Grao, RecorteBi


@dataclass(frozen=True, slots=True)
class TabelaModelo:
    """Uma tabela de dados importada pelo Power BI."""

    nome: str
    recorte: RecorteBi
    consulta: FlatRequest
    colunas: tuple[FlatColumn, ...]


@dataclass(frozen=True, slots=True)
class PlanoModelo:
    """Plano completo de geração do modelo sem dados."""

    release_id: str
    pedido: FlatRequest
    classe: Classe | None
    grao: Grao | None
    tabelas: tuple[TabelaModelo, ...]
    hierarquia: tuple[str, ...]
    comparar_oficiais: bool
    limitacoes: tuple[str, ...] = ()
