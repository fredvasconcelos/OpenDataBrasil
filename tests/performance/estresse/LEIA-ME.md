# Ensaios de memória e da API externa

Copie `tests/performance/estresse/` e, no diretório irmão `k6/`, os arquivos
`executar_e2.py`, `api-externa.js` e `limite-termico.toml`. Preserve as posições relativas.
Execute no servidor com Python 3.12 e um usuário no grupo Docker. Use um diretório de saída
novo para cada execução. O Prometheus local precisa responder na porta 9091.

```bash
python3 tests/performance/estresse/guarda_termica.py agora
python3 tests/performance/estresse/estresse_memoria.py \
  --raiz /caminho/dos/arquivos --manifesto /caminho/manifesto.sha256 --saida ./memoria-01
python3 tests/performance/k6/executar_e2.py \
  --pilha /caminho/da/pilha --perfis conformidade,escada,bi --saida ./e2-01
```

Os três comandos aceitam `--limite CAMINHO` para apontar uma cópia da política térmica.
A guarda exige máximo móvel abaixo de 65 °C para a partida. Durante a carga, interrompe
em 98 °C, com amostra inválida, ao perder o monitor ou ao atingir o prazo máximo.

## Memória

O primeiro `dpkg -V` registra divergências de MD5 preexistentes e `free -b` registra a
memória disponível. O stress-ng testa escrita e verificação de padrões na RAM. Por
padrão usa `--imagem odb-stress-ng:local --memoria 24g --cpus 12 --vm 8 --vm-bytes 70%
--timeout 20m --cpu 0`. A imagem é construída se ausente. O contêiner fica sem swap
adicional. Confira a memória disponível para escolher o teto e a carga.

Use um manifesto `sha256sum` confiável de arquivos estáveis, com caminhos relativos a
`--raiz`. Após o estresse, duas leituras normais confrontam o manifesto. Use
`--repeticoes N` para aumentar o número de rodadas, `--amostra N --semente S` para
sortear arquivos de forma reproduzível e `--limite-arquivos N` para limitar a lista
final. Se houver divergência, o SHA-256 da releitura direta distingue indício no
cache, no disco ou falha da leitura direta. O último `dpkg -V` identifica novos
arquivos divergentes entre os que o usuário consegue verificar. Consulte
`resultado.json` e `log.txt`.

## E2

A pilha de ensaio (projeto do Compose em `ODB_E2_PROJETO`, padrão `odb-e2`) precisa estar
em execução com a rede lógica `interna`, a
`api-externa` e o serviço de administração `access-admin` configurado. O executor
descobre o nome efetivo da rede pelo Docker. Os padrões são `--chaves 4`,
`--alvos 2,4,8,16,32 --rampa 30s --plato 2m` e o digest de `--imagem-k6` indicado
no JS. `--plano` seleciona um plano da CLI. O padrão é a maior quota por minuto,
com desempate por requisições/dia, linhas/dia, rajada e nome. A conta temporária
é suspensa e as chaves são revogadas no encerramento.

Consulte `resultado.json`, `resumo-<perfil>.json` e `amostras.csv`. A latência e
a vazão usam todas as requisições HTTP registradas. A taxa divide o contador
`erro_real` pelas requisições HTTP, incluindo as do setup no denominador. Um
perfil interrompido pode ficar sem resumo. Após um corte, siga a conferência de
release, saúde, persistência e serviços do runbook térmico.
