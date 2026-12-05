# ADR-0048 — Contador acumulado de linhas processadas

- **Data:** 05/12/2026.
- **Estado:** aceito e implementado como script, com a primeira medição feita. O mantenedor
  pediu um contador simples, sem alta precisão, "apenas para dar dimensão da carga", que
  alimente a home do portal com o total acumulado. A exibição na home ainda não foi
  implementada.
- **Código:** `infrastructure/scripts/contador_linhas.py`, testado em
  `tests/unit/cli/test_contador_linhas.py` (7 testes).
- **Usa:** a ADR-0046 (casca L0 do catálogo por release) e a ADR-0047 (abreviação na
  exibição). Respeita a ADR-0025: a Fábrica mede, e a Vitrine só exibe.

## Definição

**Linhas processadas** são as linhas gravadas por todos os commits Delta já feitos pelos
pipelines, na Silver, na Gold e em outras camadas Delta, **incluindo os reprocessamentos**.
Uma tabela reconstruída 10 vezes conta 10 vezes. A medida dá a dimensão do trabalho de
processamento. Não é o número de valores oficiais distintos, que é bem menor: cerca de 240
milhões de observações de indicadores em 05/12/2026.

### Regras de contagem

1. **Fonte:** cada arquivo de commit JSON do `_delta_log`. As linhas de um commit são a soma
   do `numRecords` das ações `add`. Se faltar estatística, vale o `num_added_rows` do
   `commitInfo`. O commit sem nenhuma das duas fica em `commits_sem_contagem`.
2. **Sem cópias:** cada commit conta **uma só vez, pelo SHA-256 do conteúdo**, em todas as
   raízes. Pacotes de release, backups e cópias para a beta repetem os mesmos arquivos de log
   e não somam de novo (`commits_repetidos`).
   - Na primeira medição, o pacote `validacao-candidata-beta-20261127` repetia 9.142
     commits do ambiente principal. Contá-los teria somado 4,6 bilhões de linhas
     indevidas.
3. **Camada:** vem do primeiro segmento do caminho chamado `silver` ou `gold`; os demais
   caminhos ficam em `outras`.
4. **Bronze:** entra em bytes e arquivos (não há "linhas"), contada uma vez por inode, sob
   pastas chamadas `bronze`.
5. **Número público nunca diminui:** com `--anterior`, se a medição nova for menor (por
   exemplo, depois de uma limpeza de logs antigos), o valor publicado anterior é mantido e a
   medição nova fica anotada em `medicao_atual_menor`.
6. **Leitura somente:** o script não depende de `deltalake` nem altera nada.

### Saídas (`odb-contador/1`)

- **Relatório interno:** totais por raiz identificada por rótulo, sem caminhos absolutos,
  com tabelas, commits, repetidos, linhas por camada e Bronze.
- **Resumo público:**
  - `linhas_processadas` (inteiro);
  - `texto`: "mais de X", com dois algarismos arredondados para baixo, por exemplo "mais
    de 7,1 bilhões";
  - `atualizado_em`, `bronze_bytes` e `observacao`.

## Execução

O contador roda na Fábrica, num contêiner temporário só leitura e sem rede, e o contêiner é
removido ao terminar:

```bash
docker run --rm --network none --user 1000:1000 \
  -v opendatabrasil_lake_silver:/principal/silver:ro \
  -v opendatabrasil_lake_gold:/principal/gold:ro \
  -v opendatabrasil_lake_bronze:/principal/bronze:ro \
  -v "$PWD/data/logs":/fabrica:ro \
  -v "$PWD/infrastructure/scripts":/scripts:ro \
  -v "$PWD/data/logs/contador-linhas":/out \
  <imagem odb fixada> python /scripts/contador_linhas.py \
  --raiz principal=/principal --raiz fabrica-local=/fabrica \
  --saida /out/contador-AAAAMMDD.json --publico /out/contador-publico.json \
  --anterior /out/contador-publico.json
```

- **Quando rodar:** no empacotamento de cada release, e sempre que se quiser atualizar o
  número.
- **Raízes:** são as da Fábrica. A beta não é uma raiz, porque só recebe cópias dos
  releases e não processa dados.
- **Raiz nova:** um volume novo de processamento entra como mais um `--raiz`. Como os commits
  repetidos são descartados pelo hash, incluir uma raiz a mais não infla o total.

## Uso na home

- O resumo público entra na **casca L0 do catálogo do release** (ADR-0046, D8), como o campo
  `contador`. A Vitrine só o exibe e não mede nada.
- **Texto sugerido:** "Mais de 7,1 bilhões de linhas processadas", seguido da data da medição.
- **Tooltip ou link** com a definição curta: "Linhas gravadas pelos nossos pipelines desde o
  início, contando reprocessamentos. A conta exclui cópias e backups. Medida de dimensão,
  não de valores distintos."
- **Sem precisão falsa:** a home mostra o texto "mais de", e não o número exato, de acordo com
  a ADR-0047.
- **Volume dos originais (opcional):** o `bronze_bytes` pode aparecer como "103 GB de arquivos
  originais preservados".

## Linha de base: primeira medição (05/12/2026, 12:40 UTC)

| Raiz | Tabelas Delta | Commits (repetidos) | Silver | Gold | Bronze |
|---|---|---|---|---|---|
| principal (volumes Docker) | 375 | 11.365 (0) | 575.685.247 | 5.679.308.509 | 71,3 GB, 13.318 arquivos |
| fabrica-local (`data/logs`) | 110.250 | 119.096 (9.142) | 58.082.853 | 864.105.655 | 31,4 GB, 25.359 arquivos |
| **Total** | **110.625** | **130.461 (9.142)** | **633.768.100** | **6.543.414.164** | **102,7 GB, 38.677 arquivos** |

- **Linhas processadas:** **7.177.182.264**, ou seja, "mais de 7,1 bilhões".
- **Qualidade dos logs:** nenhum commit ficou sem contagem e nenhuma tabela tem histórico
  incompleto.
- **Para comparação, linhas armazenadas hoje, nas versões atuais:** cerca de 823 milhões
  (Silver mais Gold). O fator de reprocessamento é de cerca de 9×.
- **Arquivos:** os gerados ficam fora do Git, em `data/logs/contador-linhas/`.
  - `contador-20261205.json`, SHA-256 `f161b41b…85f8`;
  - `contador-publico.json`, SHA-256 `82a8f6df…140d`.
- **Script desta medição:** SHA-256 `e5adca41…1bd3`.

## Como revalidar

- Os 7 testes unitários cobrem:
  - soma por camada e reprocessamento;
  - alternativa do `commitInfo`;
  - histórico incompleto e hardlink na Bronze;
  - texto aproximado;
  - resumo sem caminhos;
  - cópia de pacote que não soma de novo;
  - número que não diminui.
- **Rodar de novo nas mesmas raízes:** o total não pode ser menor que o desta linha de base,
  salvo limpeza de logs registrada, e `commits_repetidos` deve explicar qualquer raiz nova.

## Limitações

- **Medida de dimensão, de baixa precisão.** Ela inclui reprocessamentos. Também inclui
  ensaios e validações locais, que são processamento real (commits próprios), e não só os
  releases publicados.
- **Processamentos já apagados não aparecem.** Ambientes descartados e logs removidos antes
  de 05/12/2026 ficam de fora. O número é um piso.
- **Bronze copiada:** uma cópia que não seja hardlink conta duas vezes nos bytes. Por isso o
  volume da Bronze é só indicativo.
- **Mudanças futuras:** mudar a definição exige uma nova ADR e uma nova versão
  `odb-contador/N`.
