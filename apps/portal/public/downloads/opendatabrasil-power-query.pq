// OpenDataBrasil no Power Query — consulta única
//
// 1. Em Página Inicial → Gerenciar parâmetros → Novo parâmetro, crie ChaveODB como
//    parâmetro de texto e informe a sua chave.
// 2. Crie uma Consulta em branco, abra o Editor avançado e cole este arquivo.
// 3. Troque KPI, Nivel e Opcoes logo abaixo. Para outro recorte, duplique a consulta.
// 4. Se o Power BI pedir credencial para https://api.opendatabrasil.org, escolha Anônima
//    e privacidade Organizacional. A chave vai no cabeçalho Authorization.
// 5. Para a exportação em XLSX, troque a etapa Dados por ODB_Exportar(KPI, [level = Nivel])
//    e abra a tabela desejada na coluna Data.
//
// A tabela traz o Total e as categorias juntos. Para somar, filtre e_total = false; num
// detalhamento cruzado (ex.: dimensions = "c2,c86"), use a maior profundidade.
// A chave fica gravada no .pbix ou .xlsx. Evite compartilhar arquivos com a chave e revogue-a
// se for exposta. Cada atualização consome a cota de linhas por dia.
// Testado em 28/12/2026 no Power BI Desktop (ODB_Tabela, com e sem Opcoes). Ainda sem teste:
// ODB_Exportar, a atualização agendada no Serviço do Power BI e o Excel.

let
    KPI = "populacao_estimada",
    // brasil, regiao, uf ou municipio
    Nivel = "uf",
    // Opções em texto, todas opcionais. Exemplos:
    //   [period = "2022"]                    um ano (sem period/periods: o mais recente)
    //   [periods = "2021,2026"]              vários anos
    //   [within = "uf:29"]                   só os territórios dentro da UF 29 (Bahia)
    //   [dimensions = "c2"]                  Detalhar por (o código está na ficha do KPI)
    //   [dimensions = "c287", categories = "c287:93070,c287:93084"]   só algumas categorias
    Opcoes = [],

    // Função genérica: não precisa mudar.
    ODB_Tabela = (kpi_id as text, nivel as text, optional opcoes as nullable record) as table =>
        let
            Limite = 10000,
            Extras = opcoes ?? [],
            Pedir = (Inicio as number) as record =>
                let
                    Pagina = Json.Document(Web.Contents("https://api.opendatabrasil.org", [
                        RelativePath = "api/v1/kpis/" & Uri.EscapeDataString(kpi_id) & "/table",
                        Query = Extras & [
                            level = nivel,
                            limit = Number.ToText(Limite, "0", "en-US"),
                            offset = Number.ToText(Inicio, "0", "en-US")
                        ],
                        Headers = [Authorization = "Bearer " & ChaveODB]
                    ])),
                    Total = Pagina[total_rows],
                    Proximo = Inicio + List.Count(Pagina[rows]),
                    Linhas = List.Combine(List.Transform(Pagina[rows], (Linha) =>
                        List.Transform(Pagina[columns], (Coluna) =>
                            let
                                Celula = Record.FieldOrDefault(Linha[cells], Coluna[key], []),
                                Periodo = Record.FieldOrDefault(Coluna, "period") ?? Pagina[period],
                                Rotulo = Coluna[label],
                                // "2022 › Homens" vira "Homens"; a coluna só com o ano é o Total.
                                Categoria =
                                    if Rotulo = Periodo then "Total"
                                    else if Text.StartsWith(Rotulo, Periodo & " › ") then Text.AfterDelimiter(Rotulo, " › ")
                                    else Rotulo,
                                Chave = Coluna[key],
                                CategoriaChave = if Text.Contains(Chave, "~") then Text.AfterDelimiter(Chave, "~") else Chave
                            in [
                                geography_key = Linha[geography_key],
                                name = Linha[name],
                                uf_abbreviation = Linha[uf_abbreviation],
                                periodo = Periodo,
                                categoria = Categoria,
                                categoria_key = CategoriaChave,
                                profundidade = Coluna[depth],
                                e_total = Coluna[depth] = 0,
                                value = Record.FieldOrDefault(Celula, "value"),
                                status = Record.FieldOrDefault(Celula, "status"),
                                unit = Pagina[unit],
                                kpi_id = Pagina[kpi_id],
                                level = Pagina[level]
                            ]
                        )
                    )),
                    Resultado =
                        if Proximo = Inicio and Inicio < Total then
                            error "A API deixou de retornar linhas antes do total informado."
                        else
                            [Linhas = Linhas, Proximo = Proximo, Total = Total]
                in
                    Resultado,
            Paginas = List.Generate(
                () => Pedir(0),
                each _ <> null,
                each if [Proximo] >= [Total] then null else Pedir([Proximo]),
                each [Linhas]
            )
        in
            Table.FromRecords(List.Combine(Paginas), type table [
                geography_key = text, name = text, uf_abbreviation = nullable text,
                periodo = nullable text, categoria = text, categoria_key = text,
                profundidade = Int64.Type, e_total = logical,
                value = nullable number, status = nullable text,
                unit = text, kpi_id = text, level = text
            ]),


    // Informe level no corpo. O limite padrão é 10.000 linhas por exportação.
    // Safra (safra_estimada e safra_area_colhida) tem limite de 200.000 linhas.
    // Se receber 413, reduza o recorte com periods (períodos) ou within (território).
    // Excel.Workbook devolve a lista de itens da pasta de trabalho. Abra a coluna Data.
    ODB_Exportar = (kpi_id as text, corpo as record) as table =>
        Excel.Workbook(Web.Contents("https://api.opendatabrasil.org", [
            RelativePath = "api/v1/exports",
            Headers = [Authorization = "Bearer " & ChaveODB, #"Content-Type" = "application/json"],
            Content = Json.FromValue(corpo & [kpi_id = kpi_id, format = "xlsx"])
        ])),

    // A saída aponta para uma etapa, como o Power Query pede.
    Dados = ODB_Tabela(KPI, Nivel, Opcoes)
in
    Dados
