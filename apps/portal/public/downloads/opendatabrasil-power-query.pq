// OpenDataBrasil no Power Query
//
// 1. Em Gerenciar parâmetros, crie ChaveODB como parâmetro de texto e informe sua chave.
// 2. Crie uma Consulta em branco, cole este arquivo no Editor avançado e nomeie a consulta ODB.
//    Desabilite o carregamento dessa consulta auxiliar. Crie outra consulta para o exemplo abaixo.
// 3. Para https://api.opendatabrasil.org, use credencial Anônima e privacidade Organizacional.
//
// A chave fica gravada no .pbix ou .xlsx. Evite compartilhar arquivos com a chave e revogue-a
// se for exposta. Cada atualização consome a cota de linhas por dia.
// O projeto ainda não testou estas funções M no Power BI Desktop, no Serviço do Power BI
// nem no Excel.

let
    ODB_Tabela = (kpi_id as text, nivel as text, optional periodo as nullable text) as table =>
        let
            Limite = 10000,
            Filtro = if periodo = null then [] else [period = periodo],
            Pedir = (Inicio as number) as record =>
                let
                    Pagina = Json.Document(Web.Contents("https://api.opendatabrasil.org", [
                        RelativePath = "api/v1/kpis/" & Uri.EscapeDataString(kpi_id) & "/table",
                        Query = Filtro & [
                            level = nivel,
                            limit = Number.ToText(Limite, "0", "en-US"),
                            offset = Number.ToText(Inicio, "0", "en-US")
                        ],
                        Headers = [Authorization = "Bearer " & ChaveODB]
                    ])),
                    Total = Pagina[total_rows],
                    // total_rows conta territórios. Expanda as colunas depois de contar a página.
                    Proximo = Inicio + List.Count(Pagina[rows]),
                    Linhas = List.Combine(List.Transform(Pagina[rows], (Linha) =>
                        List.Transform(Pagina[columns], (Coluna) =>
                            let Celula = Record.FieldOrDefault(Linha[cells], Coluna[key], [])
                            in [
                                geography_key = Linha[geography_key],
                                name = Linha[name],
                                uf_abbreviation = Linha[uf_abbreviation],
                                coluna = Coluna[key],
                                rotulo = Coluna[label],
                                periodo = Record.FieldOrDefault(Coluna, "period") ?? Pagina[period],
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
                coluna = text, rotulo = text, periodo = nullable text,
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
        ]))
in
    [ODB_Tabela = ODB_Tabela, ODB_Exportar = ODB_Exportar]

// Exemplo para colar no Editor avançado de uma segunda consulta em branco.
// let
//     Fonte = ODB[ODB_Tabela]("populacao_estimada", "uf")
// in
//     Fonte
