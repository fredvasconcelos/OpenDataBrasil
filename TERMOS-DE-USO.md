# Termos de uso da API e das contas do Open Data Brasil

Versão: 1.0 — 27/12/2026

Estes termos valem para quem cria uma conta no Open Data Brasil, emite chaves de API ou
consulta a API externa (`api.opendatabrasil.org`). Navegar pelo portal e baixar arquivos sem
conta não exige aceite: valem só as licenças de cada fonte de dados.

Ao aceitar estes termos na página "Minhas chaves", você declara que os leu e concorda com
eles. Se usar a API em nome de uma organização, você declara que pode aceitá-los por ela.

## 1. O que é o serviço

O Open Data Brasil é um projeto aberto que reúne dados oficiais públicos do Brasil, preserva
os arquivos originais, trata e documenta os dados e os oferece no portal, em exportações e
na API. O código é aberto (Apache 2.0), e os textos usam a licença CC BY 4.0.

O serviço é gratuito e mantido por financiamento coletivo. Ele está em fase de testes:
pode ficar fora do ar, mudar de comportamento ou ter limites menores sem aviso prévio.

## 2. Conta

- A conta exige um e-mail verificado. Use um e-mail que você leia: é por ele que avisamos
   mudanças na API, problemas com as suas chaves e alterações destes termos.
- Cada pessoa ou organização usa uma conta. Não crie várias contas para somar quotas.
- Mantenha a senha em segredo e ative o segundo fator quando ele for oferecido.
- Você pode encerrar a conta a qualquer momento, pelo e-mail da seção 11.

## 3. Chaves de API

- A chave é pessoal e vale como a sua assinatura nas consultas. Ela aparece uma única vez,
   ao ser criada: guarde-a num cofre de senhas ou numa variável de ambiente.
- Envie a chave só no cabeçalho `Authorization: Bearer`. Pedidos com a chave no endereço são
   recusados.
- Não publique a chave em repositórios, planilhas ou relatórios compartilhados. Num arquivo
   de BI compartilhado, a chave vai junto: prefira uma chave só para aquele arquivo.
- Se a chave vazar, revogue-a na página "Minhas chaves" e crie outra. Você responde pelo uso
   feito com as suas chaves até a revogação.
- As chaves valem por até 12 meses.

## 4. Quotas e limites

- Cada plano tem limites de pedidos por minuto, pedidos por dia e linhas por dia. Os valores
   aparecem na página "Minhas chaves" e nos cabeçalhos `RateLimit-*` e `X-ODB-*` de cada
   resposta.
- O serviço também tem um teto global. Ao atingir um limite, a API responde `429` com o
   cabeçalho `Retry-After`. Respeite esse prazo antes de tentar de novo.
- Podemos mudar os limites para manter o serviço no ar. Mudanças permanentes são avisadas
   por e-mail.
- Precisa de mais? Escreva para o e-mail da seção 11, contando o uso pretendido.

## 5. Uso permitido

Você pode usar os dados para qualquer finalidade lícita, inclusive comercial, desde que
respeite a licença e as condições de cada fonte (seção 7) e estes termos.

## 6. Uso proibido

- Contornar quotas, autenticação ou bloqueios, inclusive com várias contas, várias chaves
   repartidas entre terceiros ou rodízio de endereços.
- Raspar o portal para obter o que a API oferece, ou sobrecarregar o serviço de propósito.
- Ceder, vender ou compartilhar as suas chaves, ou revender o acesso à API como se fosse um
   serviço seu. Os **dados**, conforme a licença de cada fonte, você pode redistribuir.
- Atacar, testar a segurança ou procurar falhas no serviço sem autorização. Falhas de
   segurança devem ser comunicadas como descrito no `SECURITY.md` do repositório.
- Apresentar os dados como produzidos ou certificados pelo Open Data Brasil ou pelas fontes
   oficiais quando você os tiver alterado.
- Usar os dados de pessoas físicas fora do que diz a seção 8.

## 7. Licenças dos dados e citação

- O Open Data Brasil não licencia os dados. Cada dataset segue a licença e as condições da
   fonte original (IBGE, DATASUS, Tesouro Nacional, CGU, Ministério da Justiça e outras),
   informadas no catálogo, nos metadados da API e em cada exportação.
- Algumas licenças exigem citação ou proíbem obras derivadas. Confira antes de publicar.
- Ao citar, indique a instituição e a publicação original e, se possível, o Open Data Brasil
   e o `release_id` dos dados usados. Assim, qualquer pessoa consegue refazer a sua conta.

## 8. Dados de pessoas físicas (contas públicas)

As contas públicas incluem favorecidos pessoa física, com o nome e o CPF mascarado
exatamente como a Controladoria-Geral da União (CGU) os publica, por força da Lei de
Responsabilidade Fiscal (art. 48-A) e da Lei de Acesso à Informação (art. 8º). O tratamento
desses dados segue a Lei Geral de Proteção de Dados (LGPD, art. 7º, §§ 3º, 6º e 7º).

- **Finalidade.** Use esses dados para transparência, controle social do gasto público,
   pesquisa, jornalismo ou outra finalidade compatível com a que justificou a publicação.
- **Proibido:**
   - desmascarar, deduzir ou completar CPF;
   - cruzar esses dados com outras bases para identificar, localizar ou traçar o perfil de
     uma pessoa;
   - usá-los para assédio, discriminação, cobrança, marketing ou decisões sobre a pessoa;
   - montar e divulgar listas de pessoas físicas fora do contexto do gasto público.
- **Homônimos.** O CPF mascarado não distingue pessoas: o mesmo código pode corresponder a
   pessoas diferentes, e nomes iguais podem ser pessoas diferentes. Não atribua um pagamento
   a alguém sem conferir na fonte oficial.
- **Responsabilidade.** Ao tratar esses dados, você responde pelo próprio tratamento perante
   a LGPD.
- **Correções.** Se a fonte corrigir ou retirar um registro, o próximo release segue a fonte.
   Pedidos de correção vão para o e-mail da seção 11 e são encaminhados à fonte oficial.

## 9. Qualidade e responsabilidade

- Os dados são oferecidos como publicados pelas fontes oficiais, com as transformações
   documentadas na metodologia. Valores ausentes, sigilosos, provisórios ou revisados são
   marcados como tal, mas podem existir erros da fonte ou do processamento.
- Não há garantia de exatidão, de completude nem de disponibilidade contínua. Antes de uma
   decisão importante, confira na fonte oficial.
- O projeto não responde por danos decorrentes do uso dos dados ou da indisponibilidade do
   serviço, nos limites da lei.

## 10. Privacidade da sua conta

O que guardamos sobre você e por quê:

- **E-mail, nome e senha (a senha só como hash):** para entrar e para o contato operacional, enquanto a conta existir.
- **Segundo fator, se ativado:** para proteger a conta, enquanto estiver ativo.
- **Chaves (só o prefixo e o hash do segredo):** para autenticar as consultas, até a revogação ou a expiração (e depois na auditoria).
- **Uso diário agregado (pedidos e linhas por dia):** para as quotas e o planejamento da capacidade, enquanto a conta existir.
- **Trilha de auditoria (quem criou, revogou ou suspendeu):** para a segurança e a prestação de contas, sem prazo de eliminação.
- **Eventos de login, com endereço IP:** para detectar abuso e ataques à conta, por 30 dias.

- Os registros das consultas à API e do portal não guardam o endereço IP nem cookies de
   rastreamento.
- Não vendemos nem compartilhamos os seus dados. Eles só saem do serviço por ordem judicial
   ou obrigação legal.
- Os e-mails da conta saem do endereço `portal@opendatabrasil.org`.
- Você pode pedir acesso, correção ou eliminação dos seus dados pelo e-mail da seção 11. Na
   eliminação, a conta é encerrada, as chaves são revogadas e os dados de login (senha,
   segundo fator e eventos) são apagados. O e-mail fica guardado só no registro mínimo da
   conta encerrada e na auditoria, para cumprir obrigação legal e para a defesa do serviço
   (LGPD, art. 16).

## 11. Contato

`portal@opendatabrasil.org`, para dúvidas, pedidos de quota, correções, encerramento de conta
e direitos sobre dados pessoais.

## 12. Suspensão e encerramento

Podemos suspender uma chave ou uma conta, de imediato e sem aviso prévio, em caso de abuso,
risco à segurança ou ao serviço, ou de descumprimento destes termos. Sempre que possível,
avisamos por e-mail e explicamos o motivo. Você pode contestar pelo e-mail da seção 11.

## 13. Mudanças nestes termos

A versão vigente aparece no topo deste documento. Mudanças relevantes são avisadas por
e-mail com pelo menos 15 dias de antecedência, salvo por exigência legal ou de segurança.
Para continuar criando chaves depois de uma mudança, é preciso aceitar a nova versão.

## 14. Lei aplicável

Estes termos seguem as leis brasileiras.
