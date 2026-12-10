# Unidades oficiais por produto no SIDRA

Contrato implementado em 10/12/2026 para tabelas cujo descritor remete a unidade da
variável às categorias de uma classificação de produtos. Não há conversão física,
monetária ou cálculo de Total. A entrada em cada release depende da reconciliação
completa da remessa.

## Representação

O contrato declara a mesma classificação em `measure_classifications` e
`category_unit_classifications`. O descritor precisa declarar unidades por categoria
e a variável deve remeter literalmente ao nome da classificação. Cada par variável
× produto recebe indicador próprio, com o sufixo nativo `_m<categoria>` já utilizado
para medidas por categoria. O nome conserva o produto; a unidade permanece no campo
de unidade, sem virar qualificador de família.

Nas variáveis cuja unidade remete ao produto, a ficha usa a unidade literal daquela
categoria. Variáveis de número de estabelecimentos, valor da produção e área conservam
suas próprias unidades. Produtos distintos não são somados, inclusive quando usam a
mesma unidade. Um código nominal também não substitui uma unidade física.

O Total de quantidade que não tem unidade no descritor só admite a resposta oficial
`..`, com unidade `Não se aplica`. Ele permanece sem valor numérico; não recebe zero
nem soma dos produtos. Sigilo `X`, originais, estados e precisão permanecem iguais.

Bronze e Silver guardam a classificação e os códigos de unidade da resposta. Na
modelagem, o produto passa a identificar o indicador, como nas medidas por categoria;
a Gold conserva a variável de origem e a nota identifica a classificação e o produto.
A preparação reconcilia todas as células antes de registrar a candidata.

## Prova e limites

Nos primeiros recortes preservados das tabelas oficiais
[8823](https://sidra.ibge.gov.br/tabela/8823),
[8824](https://sidra.ibge.gov.br/tabela/8824),
[8826](https://sidra.ibge.gov.br/tabela/8826),
[8830](https://sidra.ibge.gov.br/tabela/8830),
[8835](https://sidra.ibge.gov.br/tabela/8835) e
[8837](https://sidra.ibge.gov.br/tabela/8837), as unidades observadas coincidem com as
categorias do descritor. Quantidades em toneladas, mil litros, mil frutos, mil unidades
ou mil metros cúbicos ficam separadas. A prova de uma partição não homologa o cubo todo.

Os testes verificam unidades por produto, Total não aplicável, sigilo e decimais no
caminho Bronze → Silver → Gold; recusam unidade trocada, categoria desconhecida e
Total quantitativo sem unidade. A partição preserva as unidades ao ser dividida,
e sua chave anterior permanece válida quando o novo contrato não é usado.
