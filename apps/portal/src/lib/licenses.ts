// Licenças das fontes (configs/sources/*.toml, blocos [[licenses]]): o link oficial de cada
// identificador. O nome curto exibido fica em messages (licenses.<id>), para tradução. Um teste
// (lib.test.ts) confere este mapa com as configurações, para não virar uma segunda fonte.
// Crítica de UX de 06/12/2026 (A2-F11, A1-F13): a interface mostrava o identificador cru.
export const LICENSE_URLS: Readonly<Record<string, string>> = {
  "ibge-reuso-com-citacao": "https://biblioteca.ibge.gov.br/biblioteca-servicos.html",
  "ms-dados-abertos-cc-by": "http://www.opendefinition.org/licenses/cc-by",
  "mjsp-dados-abertos": "https://www.gov.br/mj/pt-br/acesso-a-informacao/dados-abertos/legislacao-1",
  "mjsp-portal-cc-by-nd": "https://creativecommons.org/licenses/by-nd/3.0/deed.pt_BR",
  "cgu-dados-abertos": "https://dados.gov.br/dados/conjuntos-dados/despesas-publicas",
  "siop-dados-abertos": "https://orcamento.dados.gov.br/siopdoc/doku.php/acesso_publico:dados_abertos",
  "tesouro-dados-abertos": "https://www.tesourotransparente.gov.br/ckan/dataset/lista-de-municipios-do-siafi",
  "tesouro-odbl": "https://opendatacommons.org/licenses/odbl/1-0/",
};
