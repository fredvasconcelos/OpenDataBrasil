"""Prazo do cache de Parquet dos dados planos (ADR-0067)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from odb_api.external.flat_cache import FLAT_CACHE_VERSION, FlatCache, flat_key


def test_prazo_renovado_pela_leitura(tmp_path: Path) -> None:
    now = [1000.0]
    cache = FlatCache(tmp_path / "c", 3600, clock=lambda: now[0])
    key = flat_key("rel", "bi_piloto", "/api/v1/kpis/x/dados.parquet", [("level", "uf")])
    assert cache.get(key) is None
    path = cache.put(key, b"PAR1")
    assert path.read_bytes() == b"PAR1"
    now[0] += 3000
    assert cache.get(key) == path
    now[0] += 3000
    assert cache.get(key) == path
    now[0] += 3601
    assert cache.get(key) is None
    assert not path.exists()


def test_chave_distingue_consulta_plano_e_release() -> None:
    base = ("rel", "bi_piloto", "/p", [("level", "uf")])
    keys = {
        flat_key(*base),
        flat_key("rel2", *base[1:]),
        flat_key("rel", "piloto", *base[2:]),
        flat_key("rel", "bi_piloto", "/p", [("level", "uf"), ("periods", "2022")]),
    }
    assert len(keys) == 4


def test_varredura_apaga_vencidos(tmp_path: Path) -> None:
    now = [1000.0]
    cache = FlatCache(tmp_path, 10, clock=lambda: now[0])
    old = cache.put("a", b"1")
    os.utime(old, (900, 900))
    cache.put("b", b"2")
    assert not old.exists()


def test_chave_inclui_versao_interna_do_contrato() -> None:
    args = ("rel", "bi_piloto", "/api/v1/kpis/x/dados.parquet", [("level", "municipio")])
    antiga = hashlib.sha256(
        json.dumps([args[0], args[1], args[2], list(args[3])], ensure_ascii=False).encode()
    ).hexdigest()
    esperada = hashlib.sha256(
        json.dumps(
            [FLAT_CACHE_VERSION, args[0], args[1], args[2], list(args[3])],
            ensure_ascii=False,
        ).encode()
    ).hexdigest()
    atual = flat_key(*args)
    assert atual == esperada
    assert atual != antiga
