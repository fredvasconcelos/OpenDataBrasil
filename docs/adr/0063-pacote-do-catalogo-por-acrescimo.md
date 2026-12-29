# ADR-0063 — Pacote do catálogo por acréscimo

Estado: escolhida pelo mantenedor em 20/12/2026 para o piloto da O3 ("Pacote
incremental"). A condição é provar antes do piloto que o acréscimo reproduz,
sem diferença, a combinação completa das remessas anteriores.

## Contexto

O pacote do catálogo (E8) recombina o portal a cada remessa. O script
`combinar_portal_sidra.py` junta o portal curado com o portal nativo inteiro, base
e remessa. Duas coisas que vieram depois da última combinação completa não se
reproduzem por esse caminho:

- **a união dos % oficiais (ADR-0056)**, aplicada no pacote do release `0c475f08`
  por `unir_percentuais_oficiais.py`: 2.063 % unidos à básica e 314 mantidos
  separados;
- **o Sinesp (`428d9652`)**, que tem pipeline próprio. Entrou no portal combinado
  por acréscimo de 25 KPIs novos e 6 alterados, sem nova combinação.

Recombinar o portal do `428d9652` do zero falha: um KPI aparece nos dois lados sem
par registrado (`sidra_t19_v33`). Mesmo sem essa falha, a recombinação desfaria a
união dos % e os KPIs do Sinesp.

## Decisão

1. **Base intocada.** O portal e o panorama combinados servidos pela base são a
   entrada. Nenhum tema, subtema ou KPI da base muda de lugar ou de conteúdo. A
   checagem `pacote.acrescimo.base_preservada` confere isso.
2. **Só o acréscimo da remessa entra.** Um KPI nativo novo é um KPI que está no
   portal nativo unido (base + remessa) e não estava no portal nativo da base. Ele
   passa pelos mesmos filtros da combinação completa, carregados do próprio
   `combinar_portal_sidra.py` da árvore do release: suporte, tabelas substituídas,
   pares D-3 e rótulo do %. Cada KPI entra na posição que a combinação completa lhe
   daria:
   - o KPI vai logo depois do seu antecessor no nativo;
   - um subtema novo vai depois do subtema que o antecede;
   - um tema novo vai depois do tema nativo anterior. Se o id do tema já for usado
     por um curado, ele vira `sidra_<id>`;
   - cada dimensão nova vai logo depois da que a antecede no nativo.
   A versão da configuração passa a ser `<versão curada>+<versão do nativo unido>`.
3. **% oficiais novos pela regra da ADR-0056, sem decisão nova.** Para cada % novo
   (Id da variável = básica + 1.000.000), a prova automática compara, em todas as
   células publicadas do %, o valor oficial com
   `round(100 × básica / básica[primeira categoria do descritor], 5)`, com
   tolerância de uma unidade da 5ª casa. A comparação usa a mesma unidade
   territorial e o mesmo período, e a Gold é a do release na versão fixada.
   - Só se 100% das células se reproduzem, o % é unido à básica.
   - Se não, ele fica separado e entra na fila de decisões do relatório, com a
     prova. A execução não para.
   - O 0 % publicado sobre um Total igual a 0 conta como reproduzido.
4. **Decisões acumuladas.** As decisões anteriores `manter_separado` continuam
   valendo para os % que seguem no portal. As decisões `unir` já foram aplicadas na
   base, e um % unido que volte ao portal interrompe a execução. Uma decisão nova
   não pode repetir uma anterior. O arquivo resultante é aplicado pelo próprio
   `unir_percentuais_oficiais.py` do release (`aplicar` e `_validar`).
5. **O resto do pacote não muda:** séries, índice de metadados, navegação, famílias
   (com `--registro-anterior`) e camadas.
6. **Nada é inferido.** A execução para com `AcrescimoInvalidoError` quando:
   - um KPI novo já está no combinado da base;
   - um subtema novo coincide com outro tema;
   - falta o descritor de uma tabela com % novo.

## Provas feitas antes do piloto

As provas usaram o código da 024d, pois os modelos atuais acrescentam campos com
valor padrão. Em cada caso, o acréscimo sobre a base reproduziu exatamente o portal
e o panorama da combinação completa:

| Base → remessa | KPIs novos | Subtemas novos | Portal | Panorama |
| --- | ---: | ---: | --- | --- |
| 021c → 022d | 57 | — | igual | igual |
| 022d → 023d | 7 | — | igual | igual |
| 023d → 024d | 14 | 8 | igual | igual |

A prova automática da ADR-0056 refeita sobre as 2.377 decisões de 13/12 deu as
mesmas decisões e as mesmas dimensões para todas. As diferenças foram só de rótulo
do motivo:

- 32 `unir_primeira_categoria` viraram `unir_total`, porque a primeira categoria é o
  Total da Gold;
- 7 `sem_celula_base` viraram `denominador_ausente_em_parte`;
- 3 `pct_em_recorte_sem_basica` viraram `sem_basica`.

## Consequências

- O custo da E8 cresce com o acréscimo, não com a base. O portal da base é
  copiado, não refeito.
- O portal de um release inserido depende do portal do release da base. O pacote
  da base (portal e panorama combinados e decisões dos %) passa a ser entrada
  obrigatória da inserção, ao lado do manifesto da base.
- Uma recombinação completa continua possível, mas é uma operação à parte. Ela
  precisa refazer a união dos % e o acréscimo do Sinesp.
- Implementação: `odb_orchestration.portal_incremental`,
  `odb_orchestration.percentuais` e `odb_orchestration.profiles.pacote_incremental`.
  O modo de inserção do perfil `reproducao` troca a etapa `portal`.
