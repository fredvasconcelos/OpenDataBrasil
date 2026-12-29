# Política de privacidade do Open Data Brasil

Versão: 1.0 — 28/12/2026 (proposta, ainda não vigente)

Esta política explica quais dados pessoais o Open Data Brasil trata, por quê, por quanto
tempo e como você exerce os seus direitos. Ela segue a Lei Geral de Proteção de Dados
(LGPD, Lei nº 13.709/2018), o Marco Civil da Internet (Lei nº 12.965/2014) e as normas da
Autoridade Nacional de Proteção de Dados (ANPD).

Ela vale para o portal (`opendatabrasil.org` e seus subdomínios), para a API e para as
contas. As regras de uso da API e das chaves estão nos [termos de uso](/termos), que
remetem a esta política no que se refere a dados pessoais.

## 1. Quem é o responsável

- **Controlador:** Carlos Frederico Alves de Vasconcelos Neto, que mantém o Open Data Brasil,
  um projeto aberto e sem fins lucrativos, sustentado por financiamento coletivo.
- **Contato para privacidade e direitos do titular:** `portal@opendatabrasil.org`.
- **Encarregado (art. 41 da LGPD):** Carlos Frederico Alves de Vasconcelos Neto, pelo mesmo
  e-mail.

## 2. Resumo

- **Para navegar não é preciso ter conta.** O portal não usa cookies de rastreamento,
  publicidade nem ferramentas de análise de terceiros. O seu endereço IP não é gravado em
  disco pelo portal.
- **A conta é opcional.** Ela só serve para emitir chaves da API. Guardamos o mínimo para
  autenticar você, aplicar as quotas e proteger o serviço.
- **Os dados publicados são dados públicos oficiais.** Alguns deles, nas contas públicas,
  trazem nomes de pessoas físicas, exatamente como o governo federal os publica. A seção 6
  explica as regras.
- **Não vendemos nem alugamos dados pessoais**, e não os usamos para publicidade.

## 3. Quando você navega pelo portal

- **Endereço IP da conexão:** serve para entregar as páginas e proteger o serviço contra
  ataques e abuso. Não é gravado em disco pelo portal; a rede de entrega (seção 7) o usa
  para levar a página até você. Base legal: legítimo interesse (art. 7º, IX).
- **Endereço IP no limite de uso** (IPv6 agrupado por /64): impede que um único acesso
  derrube o serviço. Fica só na memória, por cerca de 2 minutos. Base legal: legítimo
  interesse (art. 7º, IX).
- **Registro de acesso, sem IP:** data e hora, endereço da página, país e estado (UF)
  aproximados, página de origem e tipo de navegador. Serve para contar visitas e downloads e
  descartar robôs. Fica no máximo 24 horas; depois vira contagem diária e é apagado. Base
  legal: legítimo interesse (art. 7º, IX).
- **Contagens diárias** por página, indicador, formato, país e UF: alimentam as
  [métricas de acesso](/metricas) e o planejamento do serviço, enquanto ele existir. Não
  são dados pessoais, porque não identificam ninguém.

- **Localização.** O país e a UF vêm da rede de entrega, a partir do IP, e são
  aproximados (internet móvel e VPN mudam o resultado). Nada mais fino que a UF é usado.
- **Buscas.** A busca do catálogo roda no seu navegador e não é enviada ao servidor. A busca
  de favorecidos nas contas públicas é enviada ao servidor e pode aparecer no registro de
  acesso de 24 horas. Ela não entra nas contagens diárias.
- **Fichas de favorecidos.** A visita a uma ficha conta só como visita à página de
  favorecidos, sem dizer qual ficha foi aberta.

## 4. Cookies e armazenamento no navegador

O portal só usa o armazenamento necessário para funcionar. Por isso não há aviso de
consentimento de cookies.

- **`__Host-odb_sessao`** (cookie protegido, `HttpOnly` e `Secure`): mantém você conectado
  à conta, até o fim da sessão de login.
- **`__Host-odb_fluxo`** (cookie protegido): conclui o login com segurança, contra
  falsificação de pedidos. Dura 10 minutos.
- **Cookies do servidor de login** (Keycloak, no caminho `/auth`): login, verificação de
  e-mail e recuperação de senha, até o fim da sessão de login.
- **`odbr-theme`** (armazenamento local do navegador): lembra o tema claro ou escuro, até
  você limpar os dados do navegador.
- **`odb-docs-linguagem`** (armazenamento da aba): lembra a linguagem dos exemplos na
  documentação da API, até você fechar a aba.

Quem não entra na conta só recebe os dois últimos itens, e apenas se usar o botão de tema
ou a documentação.

## 5. Conta e chaves da API

- **E-mail, nome e senha** (a senha só como *hash*, guardada pelo servidor de login): para
  entrar na conta e receber avisos operacionais, enquanto a conta existir. Base legal:
  execução de contrato, os termos de uso (art. 7º, V).
- **Segundo fator (TOTP), se ativado:** para proteger a conta, enquanto estiver ativo. Base
  legal: execução de contrato (art. 7º, V).
- **Aceite dos termos** (versão e data): para provar o aceite, enquanto a conta existir.
  Base legal: execução de contrato (art. 7º, V).
- **Chaves de API** (só o prefixo e o *hash* do segredo, nunca a chave inteira): para
  autenticar as consultas, até a revogação ou a expiração e, depois, na auditoria. Base
  legal: execução de contrato (art. 7º, V).
- **Uso diário de cada chave** (pedidos, linhas e bytes por dia): para aplicar as quotas e
  planejar a capacidade, enquanto a conta existir. Base legal: execução de contrato
  (art. 7º, V).
- **Eventos de login, com endereço IP:** para detectar ataques e acessos indevidos à conta,
  por 30 dias. Base legal: legítimo interesse (art. 7º, IX).
- **Trilha de auditoria** (quem criou, revogou ou suspendeu uma chave ou conta, e quando):
  para a segurança e a prestação de contas, sem prazo de eliminação. Base legal: exercício
  regular de direitos (art. 7º, VI) e legítimo interesse (art. 7º, IX).

- O IP **não** é gravado nas consultas à API. As quotas contam pedidos por chave, não por
  pessoa.
- A conta é destinada a pessoas com 18 anos ou mais. Veja a seção 11.
- Os e-mails da conta (verificação, recuperação de senha e avisos) saem de
  `portal@opendatabrasil.org`.

## 6. Dados pessoais dentro dos dados públicos

O Open Data Brasil republica dados oficiais. A maior parte é estatística agregada (por
município, estado, ano) e não identifica ninguém. Há duas exceções que você precisa
conhecer.

### 6.1. Favorecidos pessoa física nas contas públicas

As contas públicas mostram pagamentos do governo federal a pessoas físicas, com o **nome e
o CPF mascarado** exatamente como a Controladoria-Geral da União (CGU) os publica no Portal
da Transparência.

- **Por que publicamos.** A publicação é obrigatória para o governo (Lei de
  Responsabilidade Fiscal, art. 48-A; Lei de Acesso à Informação, art. 8º). O portal trata
  esses dados com a mesma finalidade de transparência e controle social do gasto público
  (LGPD, art. 7º, §§ 3º e 7º). A dispensa de consentimento não afasta as demais obrigações
  da LGPD (art. 7º, § 6º), e por isso valem as salvaguardas abaixo.
- **Salvaguardas:**
  - o portal nunca desmascara, deduz ou completa o CPF;
  - o portal não cruza a pessoa com outras bases nem acrescenta dados que a CGU não publica;
  - as fichas de favorecidos não são indexadas por buscadores;
  - toda ficha e todo ranking de pessoa física avisam que o CPF mascarado não distingue
    pessoas e que pode haver homônimos, com link para a página oficial da CGU;
  - as respostas da API com pessoa física trazem um aviso e só saem com chave, cujos termos
    (seção 8) proíbem desmascarar, deduzir, cruzar ou traçar o perfil da pessoa;
  - se a CGU corrigir ou retirar um registro, o próximo release do portal segue a fonte, e
    os releases antigos não ficam navegáveis.
- **Se você é a pessoa citada,** escreva para o e-mail da seção 1. Pedidos de correção de
  conteúdo são encaminhados à CGU, que é a fonte e a responsável pelo dado original, e o
  portal passa a refletir a correção da fonte. Você também pode se opor ao tratamento, se
  houver descumprimento da LGPD (art. 18, § 2º). Analisaremos o pedido diante da finalidade
  pública que justifica a publicação.

### 6.2. Microdados de saúde

Alguns indicadores de saúde, como os de óbitos, são calculados a partir de microdados
públicos do Ministério da Saúde (DATASUS). Esses arquivos não trazem nome nem documento,
mas descrevem eventos individuais. Por isso:

- eles ficam só no ambiente interno de processamento, nunca no portal nem na API;
- o portal publica apenas contagens agregadas por território e período.

### 6.3. Licenças das fontes

Cada conjunto de dados segue a licença e as condições de reúso da fonte oficial (IBGE,
DATASUS, CGU, Tesouro Nacional, Ministério da Justiça e Segurança Pública, SIOP e outras).
Elas aparecem na ficha de cada indicador, nos metadados da API e em cada exportação. Quem
reutiliza dados com pessoas físicas responde pelo próprio tratamento perante a LGPD.

## 7. Com quem os dados são compartilhados

Não vendemos, não alugamos e não cedemos dados pessoais. Eles passam apenas pelos
fornecedores que fazem o serviço funcionar (operadores, art. 39 da LGPD), e só no necessário:

- **Cloudflare** (rede de entrega e túnel): recebe o endereço IP, o endereço da página e os
  cabeçalhos técnicos de cada acesso. Garante a conexão segura (HTTPS), entrega as páginas,
  protege contra ataques e informa país e UF aproximados. Opera numa rede mundial, com sede
  nos Estados Unidos (seção 8).
- **Hostinger** (e-mail do portal, `portal@opendatabrasil.org`): envia a verificação, a
  recuperação de senha e os avisos da conta e recebe as mensagens escritas ao projeto. Para
  isso, trata o seu e-mail e o conteúdo dessas mensagens. É do grupo Hostinger, com sede na
  Lituânia, e tem servidores na União Europeia e em outros países (seção 8).
- **Servidor do projeto:** guarda os dados das seções 3 a 5 e hospeda o portal, a API e as
  contas, no Brasil.

- **Links para outros sites.** Ao clicar em links para Apoia.se, Buy Me a Coffee,
  Instagram, GitHub, gov.br ou outros sites oficiais, você sai do portal. Esses sites seguem
  as próprias políticas de privacidade. As imagens de QR Code das doações são servidas pelo
  próprio portal.
- **Autoridades.** Dados pessoais só são entregues a autoridades por ordem judicial ou
  obrigação legal.

## 8. Transferência internacional

Dois fornecedores podem tratar dados pessoais fora do Brasil:

- **Cloudflare:** o endereço IP e os dados técnicos da conexão, inclusive nos Estados Unidos.
  Isso é necessário para entregar o portal com segurança.
- **Hostinger:** o seu e-mail e o conteúdo das mensagens da conta e do contato, na União
  Europeia ou em outros países onde ela tem servidores. Isso é necessário para enviar e
  receber os e-mails do portal.

Essas transferências seguem as condições de proteção de dados que cada fornecedor oferece aos
seus clientes, com base no art. 33 da LGPD. Os dois fornecedores são necessários para
prestar o serviço que você usa.

## 9. Segurança

- Conexão cifrada (HTTPS) em todo o portal e na API.
- Senhas guardadas só como *hash* pelo servidor de login. Chaves de API guardadas só como
  *hash*. Nem o mantenedor consegue ver a sua senha ou a sua chave.
- Proteção contra tentativas repetidas de login e limites de uso por chave.
- A administração não fica exposta na internet e exige segundo fator.
- Cópias de segurança com acesso restrito ao mantenedor, guardadas no Brasil.

Nenhum sistema é totalmente seguro. Se houver um incidente que possa trazer risco ou dano
relevante a você, avisaremos você e a ANPD, nos prazos da Resolução CD/ANPD nº 15/2024.

## 10. Seus direitos

Você pode pedir, pelo e-mail da seção 1 (LGPD, art. 18):

- confirmação de que tratamos dados seus, e acesso a eles;
- correção de dados incompletos, inexatos ou desatualizados;
- anonimização, bloqueio ou eliminação de dados desnecessários, excessivos ou tratados em
  desacordo com a LGPD;
- portabilidade dos dados da sua conta;
- eliminação dos dados da conta e encerramento dela;
- informação sobre com quem compartilhamos os seus dados;
- revisão de decisões tomadas só por tratamento automatizado (o portal não toma decisões
  sobre pessoas, mas o direito é seu);
- oposição a um tratamento feito por legítimo interesse.

**Como funciona:**

- Para proteger você, podemos pedir que o pedido saia do e-mail da conta ou que você
  confirme a identidade de outro modo.
- Respondemos de imediato, em formato simplificado, ou em até 15 dias, com uma declaração
  completa (LGPD, art. 19).
- **Na eliminação da conta,** ela é encerrada, as chaves são revogadas e os dados de login
  (nome, senha, segundo fator e eventos de login) são apagados. O e-mail fica guardado só no
  registro mínimo da conta encerrada e na trilha de auditoria, para cumprir obrigação legal
  e para a defesa do serviço (LGPD, art. 16). As cópias de segurança são substituídas em
  rodízio, e os dados apagados somem delas à medida que elas são trocadas.
- Se não ficar satisfeito, você pode reclamar à ANPD (`gov.br/anpd`).

## 11. Crianças e adolescentes

O portal é aberto a qualquer pessoa e não pede idade para navegar, porque não coleta dados
pessoais além dos técnicos da seção 3. A conta e as chaves de API são destinadas a pessoas
com 18 anos ou mais. Se você souber de uma conta criada por criança ou adolescente, escreva
para o e-mail da seção 1, e a conta será encerrada.

## 12. Mudanças nesta política

A versão vigente e a data aparecem no topo. Mudanças relevantes são publicadas nesta página
e avisadas por e-mail a quem tem conta, com pelo menos 15 dias de antecedência, salvo por
exigência legal ou de segurança.

## 13. Lei aplicável

Esta política segue as leis brasileiras, em especial a LGPD (Lei nº 13.709/2018), o Marco
Civil da Internet (Lei nº 12.965/2014), a Lei de Acesso à Informação (Lei nº 12.527/2011) e
as resoluções da ANPD.
