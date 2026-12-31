"""Pacote ZIP das exportações (ADR-0068, contrato ``odb-export/2.0.0``).

Todo download do portal sai num ZIP com a mesma estrutura:

* ``LEIA-ME.pdf``: capa legível (o que é o arquivo, como citar, licença, filtros,
  release, avisos, como usar e índice dos arquivos);
* os arquivos de dados do formato pedido (``dados.csv``, ``dados.parquet``,
  ``dados.json``, ``dados.xlsx``, as tabelas do pacote BI ou o modelo ``.pbit``);
* ``metadados.xlsx``: dicionário, categorias, fontes, métodos, proveniência e
  arquivos (omitido quando o próprio dado é o ``dados.xlsx`` completo);
* ``metadados.json``: os mesmos metadados para leitura por máquina;
* ``SHA256SUMS.txt``: SHA-256 de todos os arquivos anteriores, por último.

O pacote não lê a Gold nem calcula valores: recebe os bytes já gerados e os
metadados já montados. Textos em pt-BR; nenhuma definição ausente é inventada.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import unicodedata
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple
from xml.sax.saxutils import escape, quoteattr
from zoneinfo import ZoneInfo

from reportlab.lib.colors import HexColor  # type: ignore[import-untyped]
from reportlab.lib.pagesizes import A4  # type: ignore[import-untyped]
from reportlab.lib.styles import ParagraphStyle  # type: ignore[import-untyped]
from reportlab.lib.units import mm  # type: ignore[import-untyped]
from reportlab.lib.utils import ImageReader  # type: ignore[import-untyped]
from reportlab.pdfbase.pdfmetrics import (  # type: ignore[import-untyped]
    getFont,
    stringWidth,
    unicode2T1,
)
from reportlab.platypus import (  # type: ignore[import-untyped]
    CondPageBreak,
    HRFlowable,
    Image,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
)

# Importação mútua: export_workbook usa os tipos e os textos da capa daqui. Os dois módulos
# só se consultam dentro das funções, nunca durante a importação.
from odb_api import export_workbook

PACKAGE_CONTRACT = "odb-export/2.0.0"
README_NAME = "LEIA-ME.pdf"
METADATA_XLSX = "metadados.xlsx"
METADATA_JSON = "metadados.json"
CHECKSUMS = "SHA256SUMS.txt"
RESERVED_NAMES = frozenset({README_NAME, METADATA_XLSX, METADATA_JSON, CHECKSUMS})

# Colunas fixas das tabelas de metadados (mesma ordem no xlsx e no json).
DICTIONARY_COLUMNS = ("campo", "tipo", "definicao", "valores", "fonte")
CATEGORY_COLUMNS = ("classificacao", "classificacao_nome", "codigo", "rotulo", "definicao", "fonte")
SOURCE_COLUMNS = ("source_id", "produtor", "url", "edicao", "secao", "afirmacao", "licenca")
METHOD_COLUMNS = ("method_id", "tipo", "definicao", "metodo", "universo", "limites", "lacunas")
FILE_COLUMNS = ("arquivo", "descricao", "bytes", "sha256")


@dataclass(frozen=True, slots=True)
class ArquivoPacote:
    """Um arquivo de dados do pacote, já gerado."""

    nome: str  # caminho dentro do ZIP, ex.: "dados.csv" ou "parquet/fato_observacao.parquet"
    conteudo: bytes
    descricao: str  # uma frase para o índice do LEIA-ME e a aba arquivos


@dataclass(frozen=True, slots=True)
class Capa:
    """Conteúdo da capa (LEIA-ME.pdf e aba Leia-me do xlsx)."""

    titulo: str  # rótulo do KPI ou do recorte
    subtitulo: str  # ex.: "Unidades da Federação · 2010 e 2022 · por Sexo"
    resumo: Sequence[str]  # parágrafos curtos: o que é, linhas, níveis, períodos
    fonte: str  # produtor e tabela oficial, ex.: "IBGE — SIDRA, tabela 9606"
    licenca: str  # nome e condições da licença
    licenca_url: str | None
    citacao: str  # texto pronto para citar (fonte oficial + Open Data Brasil + release)
    release_id: str
    gerado_em: str  # instante ISO 8601 com fuso
    filtros: Sequence[tuple[str, str]]  # rótulo legível -> valor legível
    avisos: Sequence[str] = ()  # limitações, quebras de série, sigilo, conferência da soma
    como_usar: Sequence[str] = ()  # passos próprios do formato
    url_portal: str | None = None  # endereço de volta ao painel, quando houver


@dataclass(frozen=True, slots=True)
class MetadadosPacote:
    """Metadados do pacote. Listas de dicionários com as colunas fixas acima."""

    capa: Capa
    dicionario: Sequence[Mapping[str, Any]]  # só as colunas presentes nos arquivos de dados
    categorias: Sequence[Mapping[str, Any]] = ()  # só as categorias exportadas
    fontes: Sequence[Mapping[str, Any]] = ()
    metodos: Sequence[Mapping[str, Any]] = ()
    # Campo -> valor legível: release, tabelas e versões Delta, filtros, pedido, contrato.
    proveniencia: Sequence[tuple[str, str]] = ()
    # Blocos só do metadados.json (ex.: exibicao, codificacao, serie_unificada,
    # pacote_bi, conferencia). Chaves em pt-BR, valores serializáveis em JSON.
    extras: Mapping[str, Any] = field(default_factory=dict)


SITE = "https://opendatabrasil.org"
AUTOR = "Open Data Brasil"
LOGO = Path(__file__).parent / "assets" / "logo-open-data-brasil.png"
_BRASILIA = ZoneInfo("America/Sao_Paulo")
_URL = re.compile(r"https?://[^\s<>\"]+")
_CONTROLES = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_DADOS_XLSX = "dados.xlsx"
_TEXTO = "#333333"
_LINHA = "#CCCCCC"
_MARGEM = 19 * mm
_KB = 1024


class Linha(NamedTuple):
    """Uma linha de seção da capa, igual no PDF e na aba Leia-me."""

    texto: str
    rotulo: str | None = None
    marcador: bool = False


def instante_utc(gerado_em: str) -> datetime:
    """Instante da capa em UTC; recusa data sem fuso, que mudaria conforme o servidor."""
    instante = datetime.fromisoformat(gerado_em)
    if instante.tzinfo is None:
        raise ValueError(f"gerado_em sem fuso horário: {gerado_em}")
    return instante.astimezone(UTC)


def data_legivel(gerado_em: str) -> str:
    """``30/12/2026 21:40 (horário de Brasília)``."""
    local = instante_utc(gerado_em).astimezone(_BRASILIA)
    return f"{local:%d/%m/%Y %H:%M} (horário de Brasília)"


def tamanho_legivel(total: int) -> str:
    """Tamanho em pt-BR (``12,3 MB``), com múltiplos de 1.024 como nos sistemas de arquivos."""
    if total < _KB:
        return "1 byte" if total == 1 else f"{total:,} bytes".replace(",", ".")
    unidades = ["GB", "MB", "KB"]
    unidade = unidades.pop()
    valor = total / _KB
    while unidades and round(valor, 1) >= _KB:
        unidade = unidades.pop()
        valor /= _KB
    return f"{valor:,.1f} {unidade}".translate(str.maketrans(",.", ".,"))


def secoes_capa(capa: Capa, onde_dicionario: str) -> list[tuple[str, list[Linha]]]:
    """Seções da capa depois do resumo, na ordem do contrato; só rótulos e frases de ligação."""
    fonte = [Linha(capa.fonte, "Fonte"), Linha(capa.licenca, "Licença")]
    if capa.licenca_url:
        fonte.append(Linha(capa.licenca_url, "Texto da licença"))
    fonte += [
        Linha(capa.release_id, "Release"),
        Linha(data_legivel(capa.gerado_em), "Gerado em"),
    ]
    uso = [Linha(passo, marcador=True) for passo in capa.como_usar]
    uso.append(
        Linha(
            "O dicionário das colunas, as categorias, as fontes e os métodos estão "
            f"{onde_dicionario}.",
            marcador=True,
        )
    )
    if capa.url_portal:
        uso.append(Linha(capa.url_portal, "Voltar ao painel"))
    secoes = [
        ("Como citar", [Linha(capa.citacao)]),
        ("Fonte e licença", fonte),
        (
            "Filtros aplicados",
            [Linha(valor, rotulo) for rotulo, valor in capa.filtros]
            or [Linha("Nenhum filtro aplicado.")],
        ),
    ]
    if capa.avisos:
        secoes.append(("Avisos", [Linha(aviso, marcador=True) for aviso in capa.avisos]))
    secoes.append(("Como usar", uso))
    return secoes


def _sha256(conteudo: bytes) -> str:
    return hashlib.sha256(conteudo).hexdigest()


def _registros_arquivos(arquivos: Sequence[ArquivoPacote]) -> list[dict[str, Any]]:
    """Linhas da tabela de arquivos, com as chaves de ``FILE_COLUMNS``."""
    return [
        dict(
            zip(
                FILE_COLUMNS,
                (a.nome, a.descricao, len(a.conteudo), _sha256(a.conteudo)),
                strict=True,
            )
        )
        for a in arquivos
    ]


def _validar_nomes(dados: Sequence[ArquivoPacote]) -> None:
    """Recusa nomes que se sobrescrevem ou escapam da pasta ao extrair.

    A comparação ignora maiúsculas: no Windows e no macOS ``Dados.csv`` e ``dados.csv``
    são o mesmo arquivo.
    """
    reservados = {nome.casefold() for nome in RESERVED_NAMES}
    vistos: set[str] = set()
    for arquivo in dados:
        nome = arquivo.nome
        partes = nome.split("/")
        if "\\" in nome or ":" in nome or not nome.isprintable():
            raise ValueError(f"nome de arquivo com caractere inválido: {nome!r}")
        # Parte vazia cobre nome vazio, caminho absoluto, barra dupla e barra final.
        if any(parte in {"", ".", ".."} for parte in partes):
            raise ValueError(f"caminho inválido no pacote: {nome!r}")
        chave = nome.casefold()
        if chave in reservados:
            raise ValueError(f"nome reservado do pacote: {nome!r}")
        if chave in vistos:
            raise ValueError(f"nome repetido no pacote: {nome!r}")
        vistos.add(chave)


def montar_pacote(
    dados: Sequence[ArquivoPacote],
    meta: MetadadosPacote,
    *,
    incluir_metadados_xlsx: bool = True,
) -> bytes:
    """ZIP final: LEIA-ME.pdf, dados, metadados.xlsx, metadados.json e SHA256SUMS.txt.

    Recusa (``ValueError``) nome repetido, nome reservado ou caminho absoluto/com ``..``.
    A data dos membros do ZIP é ``meta.capa.gerado_em``; a ordem é a acima.

    O formato ZIP guarda data e hora sem fuso, em passos de 2 segundos: aqui ela é sempre
    o horário UTC, para o pacote não depender do fuso do servidor. A mesma entrada gera os
    mesmos bytes.
    """
    _validar_nomes(dados)
    data_zip = instante_utc(meta.capa.gerado_em).timetuple()[:6]
    apoio = []
    if incluir_metadados_xlsx:
        apoio.append(
            ArquivoPacote(
                METADATA_XLSX,
                render_metadados_xlsx(meta, dados),
                "Dicionário, categorias, fontes, métodos e proveniência.",
            )
        )
    apoio.append(
        ArquivoPacote(
            METADATA_JSON,
            metadados_json(meta, dados),
            "Os mesmos metadados, para leitura por programas.",
        )
    )
    membros = [*dados, *apoio]
    leia_me = ArquivoPacote(README_NAME, render_leia_me(meta, membros), "Esta capa.")
    membros.insert(0, leia_me)
    somas = "".join(f"{_sha256(m.conteudo)}  {m.nome}\n" for m in membros)
    membros.append(ArquivoPacote(CHECKSUMS, somas.encode(), "SHA-256 dos arquivos."))

    saida = io.BytesIO()
    with zipfile.ZipFile(saida, "w") as pacote:
        for membro in membros:
            info = zipfile.ZipInfo(membro.nome, data_zip)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3  # Unix, para a permissão abaixo valer e não variar.
            info.external_attr = 0o644 << 16
            pacote.writestr(info, membro.conteudo)
    return saida.getvalue()


def _onde_dicionario(arquivos: Sequence[ArquivoPacote]) -> str:
    """Onde o leitor acha o dicionário, conforme o que o pacote traz."""
    nomes = {a.nome for a in arquivos}
    if METADATA_XLSX not in nomes:
        # dados.xlsx (modelo plano) ou modelo.xlsx (estrela) trazem as abas de metadados.
        for planilha in (_DADOS_XLSX, "modelo.xlsx"):
            if planilha in nomes:
                return f"nas abas de {planilha}"
        if METADATA_JSON in nomes:
            return f"em {METADATA_JSON}"
    return f"em {METADATA_XLSX}"


def _imprimivel(texto: str) -> str:
    """Texto que a Helvetica do PDF consegue desenhar.

    As fontes padrão cobrem o Windows-1252 e alguns símbolos (≥, →). O resto sairia como
    um quadrado preto: troca pela forma equivalente (``₂`` por ``2``, ``ﬁ`` por ``fi``).
    O texto original continua nos metadados.
    """
    fonte = getFont("Helvetica")
    fontes = [fonte, *fonte.substitutionFonts]

    def desenha(caractere: str) -> bool:
        usada, codigo = unicode2T1(caractere, fontes)[0]
        return not (usada.fontName == "ZapfDingbats" and codigo == b"n")

    saida = []
    for c in unicodedata.normalize("NFC", _CONTROLES.sub("", texto)):
        if c.isascii() or desenha(c):
            saida.append(c)
            continue
        simples = "".join(
            d for d in unicodedata.normalize("NFKD", c) if not unicodedata.combining(d)
        )
        saida.append(simples or c)
    return "".join(saida)


def _marcacao(texto: str) -> str:
    """Texto da capa como marcação do Paragraph: escapado, com quebras e links clicáveis."""
    texto = _imprimivel(texto)
    saida = []
    fim = 0
    for achado in _URL.finditer(texto):
        url = achado.group().rstrip(".,;:!?)]}'")
        saida.append(escape(texto[fim : achado.start()]))
        saida.append(
            f"<a href={quoteattr(url)} color={quoteattr(export_workbook.BLUE)}>{escape(url)}</a>"
        )
        fim = achado.start() + len(url)
    saida.append(escape(texto[fim:]))
    return "".join(saida).replace("\n", "<br/>")


def _estilos() -> dict[str, Any]:
    """Estilos do design system: títulos em NAVY, corpo em cinza-escuro."""
    navy = HexColor(export_workbook.NAVY)
    corpo = ParagraphStyle(
        "corpo",
        fontName="Helvetica",
        fontSize=10,
        leading=13.5,
        textColor=HexColor(_TEXTO),
        spaceAfter=4,
    )
    cabecalho = ParagraphStyle(
        "cabecalho",
        fontName="Helvetica-Bold",
        fontSize=9,
        leading=12,
        textColor=HexColor("#FFFFFF"),
    )
    return {
        "corpo": corpo,
        "titulo": ParagraphStyle(
            "titulo", fontName="Helvetica-Bold", fontSize=21, leading=26, textColor=navy
        ),
        "subtitulo": ParagraphStyle(
            "subtitulo", parent=corpo, fontSize=11.5, leading=15.5, spaceBefore=3, spaceAfter=9
        ),
        "secao": ParagraphStyle(
            "secao",
            fontName="Helvetica-Bold",
            fontSize=13,
            leading=17,
            textColor=navy,
            spaceBefore=9,
            spaceAfter=4,
        ),
        "campo": ParagraphStyle("campo", parent=corpo, spaceAfter=2),
        "item": ParagraphStyle("item", parent=corpo, leftIndent=12, bulletIndent=2, spaceAfter=2),
        # A caixa é a borda do próprio parágrafo: assim uma citação longa quebra de página.
        "citacao": ParagraphStyle(
            "citacao",
            parent=corpo,
            leftIndent=9,
            rightIndent=9,
            spaceBefore=13,
            spaceAfter=10,
            borderColor=HexColor(export_workbook.BLUE),
            borderWidth=1,
            borderPadding=8,
        ),
        "celula": ParagraphStyle("celula", parent=corpo, fontSize=9, leading=12, spaceAfter=0),
        "numero": ParagraphStyle(
            "numero", parent=corpo, fontSize=9, leading=12, spaceAfter=0, alignment=2
        ),
        "cabecalho": cabecalho,
        "cabecalho_numero": ParagraphStyle("cabecalho_numero", parent=cabecalho, alignment=2),
        "nota": ParagraphStyle("nota", parent=corpo, fontSize=8.5, leading=11.5, spaceAfter=5),
    }


def _tabela_arquivos(
    arquivos: Sequence[ArquivoPacote], estilos: Mapping[str, Any], largura: float
) -> Any:
    """Índice dos arquivos; repete o cabeçalho e quebra linhas entre páginas."""
    linhas = [
        [
            Paragraph("Arquivo", estilos["cabecalho"]),
            Paragraph("Descrição", estilos["cabecalho"]),
            Paragraph("Tamanho", estilos["cabecalho_numero"]),
        ]
    ]
    linhas += [
        [
            Paragraph(_marcacao(a.nome), estilos["celula"]),
            Paragraph(_marcacao(a.descricao), estilos["celula"]),
            Paragraph(tamanho_legivel(len(a.conteudo)), estilos["numero"]),
        ]
        for a in arquivos
    ]
    return Table(
        linhas,
        colWidths=[largura * 0.30, largura * 0.56, largura * 0.14],
        repeatRows=1,
        splitInRow=1,
        style=[
            ("BACKGROUND", (0, 0), (-1, 0), HexColor(export_workbook.NAVY)),
            ("LINEBELOW", (0, 1), (-1, -1), 0.5, HexColor(_LINHA)),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ],
    )


def _conteudo_leia_me(
    meta: MetadadosPacote, arquivos: Sequence[ArquivoPacote], largura: float
) -> list[Any]:
    """Elementos da capa em ordem de leitura."""
    capa = meta.capa
    estilos = _estilos()
    fluxo: list[Any] = []
    if LOGO.is_file():
        largura_px, altura_px = ImageReader(str(LOGO)).getSize()
        altura = 11 * mm
        fluxo.append(
            Image(str(LOGO), width=altura * largura_px / altura_px, height=altura, hAlign="LEFT")
        )
        fluxo.append(Spacer(1, 7))
    fluxo.append(HRFlowable(width="100%", thickness=1, color=HexColor(_LINHA), spaceAfter=9))
    fluxo.append(Paragraph(_marcacao(capa.titulo), estilos["titulo"]))
    if capa.subtitulo:
        fluxo.append(Paragraph(_marcacao(capa.subtitulo), estilos["subtitulo"]))
    fluxo += [Paragraph(_marcacao(p), estilos["corpo"]) for p in capa.resumo]
    for titulo, linhas in secoes_capa(capa, _onde_dicionario(arquivos)):
        # O título só fica no pé da página se couber algo dele embaixo; o resto quebra.
        fluxo.append(CondPageBreak(70))
        fluxo.append(Paragraph(titulo, estilos["secao"]))
        for linha in linhas:
            texto = _marcacao(linha.texto)
            if linha.rotulo is not None:
                texto = f"<b>{_marcacao(linha.rotulo)}:</b> {texto}"
            if titulo == "Como citar":
                fluxo.append(Paragraph(texto, estilos["citacao"]))
            elif linha.marcador:
                fluxo.append(Paragraph(texto, estilos["item"], bulletText="•"))
            else:
                fluxo.append(Paragraph(texto, estilos["campo"]))
    fluxo.append(CondPageBreak(110))
    fluxo.append(Paragraph("Arquivos deste pacote", estilos["secao"]))
    fluxo.append(
        Paragraph(
            f"O arquivo {CHECKSUMS} traz o código SHA-256 de cada arquivo, para conferir se "
            "o download chegou íntegro.",
            estilos["nota"],
        )
    )
    fluxo.append(_tabela_arquivos(arquivos, estilos, largura))
    return fluxo


def render_leia_me(meta: MetadadosPacote, arquivos: Sequence[ArquivoPacote]) -> bytes:
    """PDF A4 da capa, com a marca e as cores do design system.

    ``arquivos`` é o índice mostrado na capa. São dois passes: o primeiro só conta as
    páginas, para o rodapé dizer "Página X de Y".
    """
    capa = meta.capa
    data_pdf = f"{instante_utc(capa.gerado_em):D:%Y%m%d%H%M%S}+00'00'"
    centro = _imprimivel(f"Release {capa.release_id[:8]} · {data_legivel(capa.gerado_em)}")
    largura = A4[0] - 2 * _MARGEM

    def passe(total: int) -> tuple[bytes, int]:
        paginas = 0

        def rodape(canvas: Any, _doc: Any) -> None:
            nonlocal paginas
            paginas = canvas.getPageNumber()
            # Data do documento = geração do pacote; sem isto o PDF mudaria a cada chamada.
            canvas.setDateFormatter(lambda *_: data_pdf)
            base = 11 * mm
            canvas.saveState()
            canvas.setStrokeColor(HexColor(_LINHA))
            canvas.setLineWidth(0.5)
            canvas.line(_MARGEM, base + 12, A4[0] - _MARGEM, base + 12)
            canvas.setFont("Helvetica", 8)
            canvas.setFillColor(HexColor(export_workbook.BLUE))
            canvas.drawString(_MARGEM, base, SITE)
            fim = _MARGEM + stringWidth(SITE, "Helvetica", 8)
            canvas.linkURL(SITE, (_MARGEM, base - 2, fim, base + 8))
            canvas.setFillColor(HexColor(_TEXTO))
            canvas.drawCentredString(A4[0] / 2, base, centro)
            canvas.drawRightString(A4[0] - _MARGEM, base, f"Página {paginas} de {total}")
            canvas.restoreState()

        saida = io.BytesIO()
        documento = SimpleDocTemplate(
            saida,
            pagesize=A4,
            # A moldura do reportlab tem 6 pt de respiro próprio de cada lado.
            leftMargin=_MARGEM - 6,
            rightMargin=_MARGEM - 6,
            topMargin=_MARGEM - 6,
            bottomMargin=_MARGEM - 6,
            title=capa.titulo,
            author=AUTOR,
            subject=capa.subtitulo or capa.titulo,
            creator=AUTOR,
            lang="pt-BR",
            displayDocTitle=1,
            invariant=1,
        )
        documento.build(
            _conteudo_leia_me(meta, arquivos, largura), onFirstPage=rodape, onLaterPages=rodape
        )
        return saida.getvalue(), paginas

    _, total = passe(0)
    return passe(total)[0]


def render_metadados_xlsx(meta: MetadadosPacote, arquivos: Sequence[ArquivoPacote]) -> bytes:
    """Planilha de metadados: Leia-me, dicionario, categorias, fontes, metodos,
    proveniencia, arquivos e textos_longos."""
    return export_workbook.render_book(meta, _registros_arquivos(arquivos))


def _registros(linhas: Sequence[Mapping[str, Any]], colunas: Sequence[str]) -> list[dict[str, Any]]:
    """Colunas fixas primeiro e sempre presentes; chave a mais não se perde no JSON."""
    return [{coluna: linha.get(coluna) for coluna in colunas} | dict(linha) for linha in linhas]


def metadados_json(meta: MetadadosPacote, arquivos: Sequence[ArquivoPacote]) -> bytes:
    """JSON UTF-8 com ``contrato``, capa, tabelas, proveniência, arquivos e extras."""
    capa = asdict(meta.capa)
    capa["filtros"] = [{"campo": campo, "valor": valor} for campo, valor in meta.capa.filtros]
    conteudo: dict[str, Any] = {
        "contrato": PACKAGE_CONTRACT,
        "capa": capa,
        "dicionario": _registros(meta.dicionario, DICTIONARY_COLUMNS),
        "categorias": _registros(meta.categorias, CATEGORY_COLUMNS),
        "fontes": _registros(meta.fontes, SOURCE_COLUMNS),
        "metodos": _registros(meta.metodos, METHOD_COLUMNS),
        "proveniencia": [{"campo": campo, "valor": valor} for campo, valor in meta.proveniencia],
        "arquivos": _registros_arquivos(arquivos),
    }
    if repetidas := conteudo.keys() & meta.extras.keys():
        raise ValueError(f"extras repetem chaves do pacote: {', '.join(sorted(repetidas))}")
    conteudo.update(meta.extras)
    return json.dumps(conteudo, ensure_ascii=False, indent=2, default=str).encode()
