"""Escapes e validações para literais e identificadores de Power Query M e DAX."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

_IDENT_API = re.compile(r"^[a-zA-Z0-9_-]+$")
_CHAVE_API = re.compile(r"^[a-zA-Z0-9_:-]+$")
_PERIODO_API = re.compile(r"^[a-zA-Z0-9]+$")
_IDENT_DAX_SIMPLES = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CONTROLE = re.compile(r"[\x00-\x1f\x7f]")


def validar_servidor(servidor: str) -> str:
    """Valida e normaliza a origem pública da API sem caminho, query ou credenciais."""
    if _CONTROLE.search(servidor):
        raise ValueError("Endereço do servidor inválido.")
    texto = servidor.strip()
    if not texto or any(c.isspace() for c in texto):
        raise ValueError("Endereço do servidor inválido.")
    partes = urlsplit(texto)
    if partes.scheme not in {"http", "https"} or not partes.hostname:
        raise ValueError("O servidor deve usar http:// ou https:// com host válido.")
    if partes.username is not None or partes.password is not None:
        raise ValueError("O endereço do servidor não pode conter credenciais.")
    if partes.query or partes.fragment:
        raise ValueError("O endereço do servidor não pode conter query string ou fragmento.")
    if partes.path not in {"", "/"}:
        raise ValueError("O endereço do servidor não pode conter caminho adicional.")
    return texto.rstrip("/")


def validar_identificador_api(valor: str, campo: str) -> str:
    """Aceita apenas identificadores simples da API em caminhos e consultas M."""
    if not _IDENT_API.fullmatch(valor):
        raise ValueError(f"Identificador inválido em {campo}.")
    return valor


def validar_chave_api(valor: str, campo: str) -> str:
    """Aceita chaves de categoria e recortes territoriais com dois-pontos."""
    if not _CHAVE_API.fullmatch(valor):
        raise ValueError(f"Chave inválida em {campo}.")
    return valor


def validar_periodo_api(valor: str) -> str:
    """Aceita códigos de período alfanuméricos da Gold."""
    if not _PERIODO_API.fullmatch(valor):
        raise ValueError("Código de período inválido.")
    return valor


def escapar_conteudo_m(valor: str) -> str:
    """Escapa o interior de um literal de texto ou identificador ``#"..."`` em M."""
    texto = valor.replace("#", "#(#)")
    texto = texto.replace('"', '""')
    texto = texto.replace("\r", "#(cr)")
    texto = texto.replace("\n", "#(lf)")
    texto = texto.replace("\t", "#(tab)")
    return texto


def escapar_texto_m(valor: str) -> str:
    """Formata um literal de texto válido para Power Query M."""
    return f'"{escapar_conteudo_m(valor)}"'


def escapar_identificador_m(nome: str) -> str:
    """Formata um identificador entre aspas ``#"..."`` para Power Query M."""
    return f'#"{escapar_conteudo_m(nome)}"'


def escapar_texto_dax(valor: str) -> str:
    """Formata um literal de texto válido para DAX."""
    return f'"{valor.replace(chr(34), chr(34) * 2)}"'


def escapar_tabela_dax(nome: str) -> str:
    """Formata uma referência de tabela DAX, usando aspas simples quando necessário."""
    if _IDENT_DAX_SIMPLES.fullmatch(nome):
        return nome
    escapado = nome.replace("'", "''")
    return f"'{escapado}'"


def escapar_coluna_dax(nome: str) -> str:
    """Formata uma referência de coluna ou medida DAX entre colchetes."""
    return f"[{nome.replace(']', ']]')}]"


def ref_coluna_dax(tabela: str, coluna: str) -> str:
    """Formata ``Tabela[Coluna]`` de forma segura para DAX."""
    return f"{escapar_tabela_dax(tabela)}{escapar_coluna_dax(coluna)}"
