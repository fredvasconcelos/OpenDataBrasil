"""Partições SIDRA explícitas e retomáveis, sem publicar ou inferir cruzamentos."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from odb_ingestion.corpo import CorpoDivergenteError, abrir_corpo, caminho_corpo, corpo_existe
from odb_ingestion.http import HttpClient, HttpError

MAX_PERIODS = 10
MAX_PARTITION_VALUES = 40_000
MAX_TABLE_VALUES = 100_000
# Casas decimais que o valor guarda sem truncar (VALUE_DTYPE, ADR-0053): 13.
MAX_DECIMALS = 13
HTTP_OK = 200
MIN_PAYLOAD_ITEMS = 2

CategoryUnit = tuple[str, str, tuple[tuple[str, str], ...]]


def category_unit_contracts(
    descriptor: Mapping[str, Any], classifications: tuple[str, ...]
) -> tuple[CategoryUnit, ...]:
    """Lê unidades por produto do descritor; Total sem unidade exige não aplicável."""
    if not classifications:
        return ()
    classes = {str(c["Id"]): c for c in descriptor["Classificacoes"]}
    if len(classifications) != len(set(classifications)) or set(classifications) - classes.keys():
        raise ValueError("Classificação de unidade ausente ou repetida")
    result: list[CategoryUnit] = []
    for cid in classifications:
        cl = classes[cid]
        if not cl.get("CategoriasTemUnidadeMedida"):
            raise ValueError(f"c{cid}: fonte não declara unidades por categoria")
        units = []
        for cat in cl["Categorias"]:
            unit = str(cat.get("UnidadeMedida") or "")
            if not unit and cat["Nome"] != "Total":
                raise ValueError(f"c{cid}: categoria sem unidade física publicada")
            units.append((str(cat["Id"]), unit or "Não se aplica"))
        if not units or len({c for c, _ in units}) != len(units):
            raise ValueError(f"c{cid}: categorias de unidade vazias ou repetidas")
        variables = [
            str(v["Id"])
            for v in descriptor["Variaveis"]
            if v["UnidadeMedida"] == f"Vide categorias da classificação '{cl['Nome']}'"
        ]
        if not variables:
            raise ValueError(f"c{cid}: nenhuma variável remete às unidades da classificação")
        result.extend((v, cid, tuple(units)) for v in variables)
    return tuple(result)


def availability_covers(value: Any, period_type: str, periods: list[str]) -> bool:
    """Confere intervalos oficiais inclusivos; formatos desconhecidos ficam bloqueados."""
    months = [
        "janeiro", "fevereiro", "março", "abril", "maio", "junho",
        "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
    ]  # fmt: skip

    def endpoint(text: str) -> str | None:
        text = text.strip().lower()
        if period_type == "Ano" and re.fullmatch(r"[1-9]\d{3}", text):
            return text
        if period_type == "Mês":
            match = re.fullmatch(r"([a-zç]+) ([1-9]\d{3})", text)
            if match and match[1] in months:
                return match[2] + f"{months.index(match[1]) + 1:02d}"
        if period_type == "Trimestre":
            match = re.fullmatch(r"([1-4])º trimestre ([1-9]\d{3})", text)
            if match:
                return match[2] + "0" + match[1]
        return None

    patterns = {
        "Ano": r"[1-9]\d{3}",
        "Mês": r"[1-9]\d{3}(?:0[1-9]|1[0-2])",
        "Trimestre": r"[1-9]\d{3}0[1-4]",
    }
    if (
        period_type not in patterns
        or not periods
        or any(not re.fullmatch(patterns[period_type], p) for p in periods)
    ):
        return False
    if value is None or value == "":
        return True
    if not isinstance(value, str):
        return False
    ranges = []
    for part in value.split(","):
        bounds = part.strip().split(" a ")
        if len(bounds) not in {1, 2}:
            return False
        start, end = endpoint(bounds[0]), endpoint(bounds[-1])
        if start is None or end is None or start > end:
            return False
        ranges.append((start, end))
    return all(any(start <= period <= end for start, end in ranges) for period in periods)


def fingerprint(value: Any) -> str:
    """Assina contratos e planos sem depender da ordem das chaves."""
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def save_json(path: Path, value: Any) -> None:
    """Troca apenas o checkpoint local após completar sua escrita."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp-" + uuid4().hex)
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(path)


@dataclass(frozen=True)
class SidraPartition:
    """Retângulo solicitado, cujas coordenadas ainda precisam ser comprovadas."""

    table: str
    period: str
    levels: tuple[tuple[str, int], ...]
    variables: tuple[tuple[str, str], ...]
    classifications: tuple[tuple[str, str, tuple[str, ...]], ...]
    descriptor_sha256: str
    category_units: tuple[CategoryUnit, ...] = ()

    @property
    def key(self) -> str:
        """Identificador local inclui todos os parâmetros e o descritor."""
        data = asdict(self)
        # Os checkpoints anteriores continuam válidos quando não há contrato novo.
        if not self.category_units:
            data.pop("category_units")
        return fingerprint(data)

    @property
    def url(self) -> str:
        """URL oficial com categorias explícitas, sem depender de seleções padrão."""
        territory = "/".join(f"n{level}/all" for level, _ in self.levels)
        variables = ",".join(v for v, _ in self.variables)
        url = f"https://apisidra.ibge.gov.br/values/t/{self.table}/{territory}/v/{variables}/p/{self.period}"
        for cid, _, cats in self.classifications:
            url += f"/c{cid}/" + ",".join(cats)
        # A API admite precisão máxima; não aceitar arredondamento de apresentação
        # como se fosse a precisão armazenada da fonte.
        return url + "/d/m"

    @property
    def expected_rows(self) -> int:
        """Envelope verificável apenas para os níveis estáveis escolhidos no lote."""
        return (
            sum(n for _, n in self.levels)
            * len(self.variables)
            * len(self.period.split(","))
            * math.prod(len(cats) for _, _, cats in self.classifications)
        )


def split_partition(
    part: SidraPartition,
    max_values: int = MAX_PARTITION_VALUES,
    max_url_chars: int | None = None,
) -> list[SidraPartition]:
    """Divide retângulos sem perder eixos ou repetir categorias entre os filhos.

    Com ``max_url_chars``, divide também até a URL caber no limite: listas longas de
    categorias explícitas (Prodlist, 3.700 produtos) são recusadas pelo firewall da fonte.
    É só transporte: as coordenadas pedidas continuam as mesmas.
    """
    if max_values < 1 or (max_url_chars is not None and max_url_chars < 1):
        raise ValueError("Limite de valores deve ser positivo")
    pending, result = [part], []
    while pending:
        current = pending.pop()
        if current.expected_rows <= max_values and (
            max_url_chars is None or len(current.url) <= max_url_chars
        ):
            result.append(current)
            continue
        sizes = [len(current.variables), *(len(c[2]) for c in current.classifications)]
        index = max(range(len(sizes)), key=lambda n: sizes[n])
        if sizes[index] <= 1:
            raise ValueError("Territórios exigem partição explícita; não reduzir o recorte")
        middle = sizes[index] // 2
        if index == 0:
            children = [
                replace(current, variables=v)
                for v in (current.variables[:middle], current.variables[middle:])
            ]
        else:
            cid, name, cats = current.classifications[index - 1]
            children = []
            for selection in (cats[:middle], cats[middle:]):
                classes = list(current.classifications)
                classes[index - 1] = (cid, name, selection)
                children.append(replace(current, classifications=tuple(classes)))
        pending.extend(reversed(children))
    return result


def combine_periods(
    parts: list[SidraPartition], max_values: int = MAX_PARTITION_VALUES, max_periods: int = 10
) -> list[SidraPartition]:
    """Agrupa somente retângulos iguais em anos distintos, sem remover períodos."""
    if not parts or max_periods < 1:
        raise ValueError("Agrupamento exige partições e limite positivo")
    first = parts[0]
    if any(replace(p, period="") != replace(first, period="") for p in parts):
        raise ValueError("Anos com categorias, unidades ou níveis diferentes não se agrupam")
    periods = [p.period for p in parts]
    if len(set(periods)) != len(periods) or any("," in p for p in periods):
        raise ValueError("Agrupamento exige períodos simples e não repetidos")
    size = min(max_periods, max_values // first.expected_rows)
    if size < 1:
        raise ValueError("Retângulo por ano excede o limite")
    return [
        replace(first, period=",".join(periods[n : n + size])) for n in range(0, len(periods), size)
    ]


def bound_partitions(
    parts: list[SidraPartition], *, max_table_values: int, max_url_chars: int | None = None
) -> list[SidraPartition]:
    """Orça o recorte já restrito pela fonte e divide sem descartar coordenadas."""
    if max_table_values < 1 or sum(p.expected_rows for p in parts) > max_table_values:
        raise ValueError("Volume exige orçamento próprio, mesmo após as restrições oficiais")
    return [child for part in parts for child in split_partition(part, max_url_chars=max_url_chars)]


def apply_classification_availability(
    parts: list[SidraPartition],
    levels_by_classification: Mapping[str, list[str]],
    totals: Mapping[str, str],
) -> list[SidraPartition]:
    """Restringe só os detalhes indisponíveis ao Total real, sem fabricar marginais."""
    if any(
        not levels or not set(levels) <= {"1", "2", "3"}
        for levels in levels_by_classification.values()
    ):
        raise ValueError("Restrição exige níveis territoriais conhecidos e explícitos")
    grouped: dict[str, SidraPartition] = {}
    for part in parts:
        known = {cid for cid, _, _ in part.classifications}
        if set(levels_by_classification) - known:
            raise ValueError("Restrição cita classificação ausente")
        for level in part.levels:
            classes = []
            for cid, name, cats in part.classifications:
                allowed = levels_by_classification.get(cid)
                chosen_cats = cats
                if allowed is not None and level[0] not in allowed:
                    total = totals.get(cid)
                    if total not in cats:
                        raise ValueError("Restrição exige Total real e presente na fonte")
                    chosen_cats = (str(total),)
                classes.append((cid, name, chosen_cats))
            one = replace(part, levels=(level,), classifications=tuple(classes))
            key = fingerprint(replace(one, levels=()).__dict__)
            if key in grouped:
                one = replace(one, levels=(*grouped[key].levels, level))
            grouped[key] = one
    return list(grouped.values())


def group_compatible_periods(parts: list[SidraPartition]) -> list[SidraPartition]:
    """Agrupa períodos de cada forma territorial/classificatória separadamente."""
    groups: dict[str, list[SidraPartition]] = {}
    for part in parts:
        groups.setdefault(fingerprint(replace(part, period="").__dict__), []).append(part)
    return [p for group in groups.values() for p in combine_periods(group)]


def plan_coordinates(parts: list[SidraPartition]) -> list[tuple[str, str]]:
    """Assinaturas por período: compara retomadas sem enumerar produtos cartesianos."""
    return sorted(
        (fingerprint(replace(p, period="").__dict__), period)
        for p in parts
        for period in p.period.split(",")
    )


def validate_partition(  # noqa: PLR0912 - recusas independentes por coordenada
    content: bytes, part: SidraPartition, *, period_type: str = "Ano"
) -> dict[str, Any]:
    """Recusa cabeçalho vazio, dimensão perdida, unidade errada e retângulo parcial."""
    payload = json.loads(content)
    if not isinstance(payload, list) or len(payload) < MIN_PAYLOAD_ITEMS:
        raise ValueError("SIDRA sem observações; captura não concluída")
    header, rows = payload[0], payload[1:]
    for dim, name in [("D2C", "Variável"), ("D3C", period_type)]:
        if not isinstance(header, dict) or not header.get(dim, "").startswith(name):
            raise ValueError(f"Cabeçalho SIDRA incompatível em {dim}")
    if not header.get("D1C", "").endswith(" (Código)") or not header.get("D1N"):
        raise ValueError("Cabeçalho territorial SIDRA ausente")
    for n, (_, name, _) in enumerate(part.classifications, 4):
        if header.get(f"D{n}C") != name + " (Código)":
            raise ValueError(f"Classificação ausente ou fora de ordem: {name}")
    expected_dims = {f"D{n}C" for n in range(1, len(part.classifications) + 4)}
    if {k for k in header if k.startswith("D") and k.endswith("C")} != expected_dims:
        raise ValueError("Quantidade de dimensões diferente do contrato")
    units = dict(part.variables)
    category_units: dict[str, tuple[str, dict[str, str]]] = {}
    for variable, cid, declared in part.category_units:
        positions = [f"D{n}C" for n, (c, _, _) in enumerate(part.classifications, 4) if c == cid]
        if variable in category_units or len(positions) != 1:
            raise ValueError("Contrato de unidade por categoria ambíguo")
        category_units[variable] = (positions[0], dict(declared))
    levels = dict(part.levels)
    territories: dict[str, set[str]] = {lv: set() for lv in levels}
    keys: set[tuple[str, ...]] = set()
    for row in rows:
        if row.get("NC") not in levels or row.get("D3C") not in part.period.split(","):
            raise ValueError("Nível ou período fora da partição")
        variable = row.get("D2C")
        if variable not in units:
            raise ValueError("Variável ou unidade diferente da fonte contratada")
        expected_unit = units[variable]
        if variable in category_units:
            dimension, published_units = category_units[variable]
            expected_unit = published_units.get(row.get(dimension, ""), "")
            if expected_unit == "Não se aplica" and row.get("V") != "..":
                raise ValueError("Categoria sem unidade física exige valor não aplicável")
        # A API omite MC/MN em células ... de 2010 nas 9856/9862 (Bronze de
        # 11/12/2026). O marcador continua indisponível e a unidade fica vazia;
        # nunca aceitar valor numérico, sigilo ou unidade divergente por essa via.
        unit_omitted = row.get("V") == "..." and row.get("MC") == row.get("MN") == ""
        if not expected_unit or (not unit_omitted and row.get("MN") != expected_unit):
            raise ValueError("Variável ou unidade diferente da fonte contratada")
        if units[row["D2C"]] == "Percentual" and row.get("MC") != "2" and not unit_omitted:
            raise ValueError("Unidade Percentual exige o código oficial 2 do SIDRA")
        for n, (_, _, cats) in enumerate(part.classifications, 4):
            if row.get(f"D{n}C") not in cats:
                raise ValueError("Categoria fora da partição")
        key = (row["NC"], *(row.get(f"D{n}C", "") for n in range(1, len(part.classifications) + 4)))
        if key in keys:
            raise ValueError("Coordenada SIDRA duplicada")
        keys.add(key)
        territories[row["NC"]].add(row["D1C"])
    if len(rows) != part.expected_rows or any(
        len(territories[lv]) != n for lv, n in levels.items()
    ):
        raise ValueError(
            f"Retângulo incompleto: {len(rows)} de {part.expected_rows} células esperadas"
        )
    return {"rows": len(rows), "territories": {k: sorted(v) for k, v in territories.items()}}


def capture_partition(
    part: SidraPartition, directory: Path, http: HttpClient, *, period_type: str = "Ano"
) -> dict[str, Any]:
    """Reutiliza somente bytes íntegros, revalidados contra o contrato assinado."""
    directory.mkdir(parents=True, exist_ok=True)
    manifest = directory / "capture.json"
    if manifest.exists():
        stored = json.loads(manifest.read_text())
        if stored["partition_sha256"] != part.key:
            raise ValueError("Contrato alterado: iniciar outro diretório de partição")
        try:
            content = abrir_corpo(directory, sha256_esperado=stored["sha256"])
        except CorpoDivergenteError as exc:
            raise ValueError("Bronze diverge do checkpoint; preservar e investigar") from exc
        validate_partition(content, part, period_type=period_type)
        return {**stored, "reused": True, "downloaded_bytes": 0}
    # Uma interrupção pode deixar bytes sem manifesto. Preservá-los para auditoria;
    # não promover nem sobrescrever esse pacote incompleto.
    if corpo_existe(directory):
        anterior = caminho_corpo(directory)
        anterior.rename(directory / ("uncommitted-" + uuid4().hex + "".join(anterior.suffixes)))
    raw = directory / "values.json"
    attempt = directory / ("attempt-" + uuid4().hex + ".json")
    try:
        result = http.download(part.url, raw, max_bytes=50 * 1024**2)
    except HttpError as exc:
        save_json(
            attempt,
            {
                "url": part.url,
                "http_status": exc.status,
                "state": "http_failed",
                "at": datetime.now(UTC).isoformat(),
                "error": str(exc),
            },
        )
        raise
    # HTTP e bytes são registrados mesmo quando a validação seguinte rejeita
    # conteúdo parcial ou unidade divergente. Isso não é checkpoint de sucesso.
    save_json(
        attempt,
        {
            "url": part.url,
            "http_status": result.status,
            "sha256": result.sha256,
            "bytes": result.size_bytes,
            "retrieved_at": result.retrieved_at.isoformat(),
            "state": "downloaded_unvalidated",
        },
    )
    if result.status != HTTP_OK or not result.sha256:
        raise ValueError("Resposta sem corpo completo e checksum")
    checked = validate_partition(raw.read_bytes(), part, period_type=period_type)
    stored = {
        "partition_sha256": part.key,
        "partition": asdict(part),
        "url": part.url,
        "sha256": result.sha256,
        "bytes": result.size_bytes,
        "retrieved_at": result.retrieved_at.isoformat(),
        "http_status": result.status,
        "headers": dict(result.headers),
        **checked,
    }
    save_json(manifest, stored)
    return {**stored, "reused": False, "downloaded_bytes": result.size_bytes}


def native_variables(
    descriptor: Mapping[str, Any],
    official_percentages: tuple[str, ...] = (),
    *,
    include_basics: bool = True,
) -> list[dict[str, Any]]:
    """Básicas e percentuais oficiais explícitos da D-5, sem derivar ou trocar os IDs.

    A unidade percentual sozinha não prova que uma variável seja derivada oficial:
    suportes, taxas e índices básicos continuam com seu tipo original. Um ID ausente,
    repetido ou de outro tipo/unidade recusa o contrato inteiro.
    """
    available = {str(v["Id"]): v for v in descriptor["Variaveis"]}
    if not include_basics and not official_percentages:
        raise ValueError("Captura exclusiva de percentuais exige IDs oficiais explícitos")
    if not include_basics and any(
        "[" in str(v.get("UnidadeMedida", ""))
        for v in descriptor["Variaveis"]
        if v["Tipo"] == "Básica"
    ):
        raise ValueError(
            "Unidade por período não admite suplemento percentual sem contrato próprio"
        )
    if len(official_percentages) != len(set(official_percentages)) or any(
        ident not in available
        or available[ident]["Tipo"] != "Derivada"
        or available[ident]["UnidadeMedida"] != "%"
        for ident in official_percentages
    ):
        raise ValueError(
            "Percentuais oficiais exigem IDs derivados de unidade % publicados e únicos"
        )
    return [
        v
        for v in descriptor["Variaveis"]
        if (include_basics and v["Tipo"] == "Básica") or str(v["Id"]) in official_percentages
    ]


def integer_annual_plan(
    descriptor: Mapping[str, Any],
    checksum: str,
    *,
    max_periods: int = MAX_PERIODS,
    max_table_values: int = MAX_TABLE_VALUES,
    allow_decimals: bool = False,
    native_calendars: bool = False,
    reviewed_notes: bool = False,
    defer_value_budget: bool = False,
    allowed_levels: tuple[int, ...] = (1, 2, 3),
    category_calendar: bool = False,
    variable_calendar: bool = False,
    official_percentages: tuple[str, ...] = (),
    include_basics: bool = True,
    category_unit_classifications: tuple[str, ...] = (),
) -> list[SidraPartition]:
    """Lote inicial restrito: série anual pequena, sem notas/exceções ou geografia histórica.

    Com ``category_calendar`` (contrato revisado, ADR-0052), uma categoria com período de
    disponibilidade próprio só é pedida nos períodos que o descritor publica para ela.
    Nenhuma categoria é descartada: calendário ilegível ou sem período no recorte recusa.
    Com ``variable_calendar`` (ADR-0053, D-R4), o mesmo vale para a variável: cada uma só
    é pedida nos períodos que o descritor publica para ela.
    """
    if descriptor.get("TipoPeriodo") not in (
        ("Ano", "Mês", "Trimestre") if native_calendars else ("Ano",)
    ) or (descriptor.get("Nota") and not reviewed_notes):
        raise ValueError("Exige contrato específico de calendário ou notas")
    periods = [str(p["Codigo"]) for p in descriptor["Periodos"]]
    if not periods or len(periods) > max_periods:
        raise ValueError("Série exige orçamento ou calendário específico")
    variables = native_variables(descriptor, official_percentages, include_basics=include_basics)
    if not variables or any(
        (v.get("CasasDecimaisArmazenamento", 0) > (MAX_DECIMALS if allow_decimals else 0))
        or (v.get("PeriodoDisponibilidadeExcecao") and not variable_calendar)
        for v in variables
    ):
        raise ValueError("Precisão ou disponibilidade exige contrato específico")
    if any("[" in v["UnidadeMedida"] for v in variables):
        raise ValueError("Unidade muda por período: exige contrato de moeda e calendário")
    levels = descriptor["NiveisTerritoriais"]
    if not levels or any(
        n["Id"] not in allowed_levels or n.get("PeriodoDisponibilidadeExcecao") for n in levels
    ):
        raise ValueError("Referência territorial ou exceção exige contrato específico")
    classes = descriptor["Classificacoes"]
    category_units = category_unit_contracts(descriptor, category_unit_classifications)
    calendar = [
        c for cl in classes for c in cl["Categorias"] if c.get("PeriodoDisponibilidadeExcecao")
    ]
    if calendar and not category_calendar:
        raise ValueError("Calendário de categoria exige contrato específico")
    kind = str(descriptor.get("TipoPeriodo"))
    for var in variables:
        if var.get("PeriodoDisponibilidadeExcecao") and not any(
            availability_covers(var["PeriodoDisponibilidadeExcecao"], kind, [p]) for p in periods
        ):
            raise ValueError(
                f"Variável {var['Id']} sem período publicado no recorte ou calendário ilegível"
            )
    for cat in calendar:
        if not any(
            availability_covers(cat["PeriodoDisponibilidadeExcecao"], kind, [p]) for p in periods
        ):
            raise ValueError(
                f"Categoria {cat['Id']} sem período publicado no recorte ou calendário ilegível"
            )

    def published(cl: Mapping[str, Any], period: str) -> tuple[str, ...]:
        chosen = tuple(
            str(c["Id"])
            for c in cl["Categorias"]
            if not c.get("PeriodoDisponibilidadeExcecao")
            or availability_covers(c["PeriodoDisponibilidadeExcecao"], kind, [period])
        )
        if not chosen:
            raise ValueError(f"Classificação {cl['Id']} sem categoria publicada em {period}")
        return chosen

    plan = [
        SidraPartition(
            str(descriptor["Id"]),
            p,
            tuple((str(n["Id"]), n["QuantidadeUnidadesAtivas"]) for n in levels),
            tuple(
                # Derivada percentual: o descritor publica "%", mas /values publica
                # "Percentual" (MC=2). A Bronze/Silver/Gold preserva o nome da resposta;
                # a ficha conserva o símbolo do descritor. Prova D-5 de 10/12/2026.
                (
                    str(v["Id"]),
                    "Percentual" if str(v["Id"]) in official_percentages else v["UnidadeMedida"],
                )
                for v in variables
                if not v.get("PeriodoDisponibilidadeExcecao")
                or availability_covers(v["PeriodoDisponibilidadeExcecao"], kind, [p])
            ),
            tuple((str(cl["Id"]), cl["Nome"], published(cl, p)) for cl in classes),
            checksum,
            category_units,
        )
        for p in periods
    ]
    # Calendário por variável: período sem nenhuma variável publicada não tem o que
    # pedir (a fonte não publica nada ali); não vira partição vazia.
    plan = [p for p in plan if p.variables]
    if not plan:
        raise ValueError("Nenhuma variável publicada nos períodos do recorte")
    if not defer_value_budget and (
        any(p.expected_rows > MAX_PARTITION_VALUES for p in plan)
        or sum(p.expected_rows for p in plan) > max_table_values
    ):
        raise ValueError("Volume exige particionamento e calibração próprios")
    return plan
