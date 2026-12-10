"""Concilia escopos publicados sem substituir notas metodológicas da fonte."""

from __future__ import annotations

_PREFIXES = (
    ("Escopo nacional nativo: ", "Recorte publicado no nível Brasil: "),
    ("Escopo nativo: ", "Recorte publicado: "),
    ("Recorte publicado no nível Brasil: ", "Recorte publicado no nível Brasil: "),
    ("Recorte publicado: ", "Recorte publicado: "),
)


def _scope(note: str) -> str | None:
    for prefix, published in _PREFIXES:
        if note.startswith(prefix):
            # A pendência era relativa à captura anterior, não ao acervo ampliado.
            tail = note[len(prefix) :].replace("Demais níveis pendentes; ", "")
            return published + tail
    return None


def merge_scope_notes(base: list[str], additional: list[str]) -> list[str]:
    """Une apenas escopos de cobertura; qualquer diferença metodológica é recusada."""
    fixed_base = [n for n in base if _scope(n) is None]
    fixed_additional = [n for n in additional if _scope(n) is None]
    if fixed_base != fixed_additional:
        raise ValueError("Notas metodológicas divergentes; acréscimo não pode substituí-las")
    scopes = dict.fromkeys(s for n in [*base, *additional] if (s := _scope(n)) is not None)
    return [*fixed_base, *scopes]
