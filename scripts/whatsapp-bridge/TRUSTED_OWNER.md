# Item 444 — extensão candidata do proprietário MENSURA

Draft para revisão do Leonard. Estado operacional: BLOCKED, sem instalação ou
ativação. Consumidor: mensuraeng/hermes-scripts#24, contrato revisado no head
`3148015b4710c75f4fc1574f38de716bbc84b792`.

## Localização e base

O proprietário está em mensuraeng/hermes-agent, `scripts/whatsapp-bridge/bridge.js`,
fora do repositório scripts do consumidor. Acesso ao código instalado confirmado
em leitura; isso não comprova a versão carregada no processo vivo.
Esta proposta usa `preservation/installed-f00d0df`, head
`f00d0df125db6873dd3fc11807d06f2e1e1cb2c2`, pois contém a autenticação existente.
O main remoto diverge dessa linha operacional. Não transplantar a proposta para
main ou produção sem revisão dessa diferença.

## Identidade e atestação

`trusted_owner.js` observa exclusivamente o objeto do socket em memória e o estado
de conexão do proprietário. Normaliza o sufixo de dispositivo e compara, em tempo
constante, um HMAC SHA-256 com separação de domínio à referência MENSURA previamente
aprovada. Usa a chave já mantida pelo proprietário, sem abrir credencial ou sessão.
A referência é um compromisso calculado **dentro do proprietário confiável** a partir
da identidade MENSURA cadastrada; nunca derivar a referência da conta que se está
tentando verificar. A chave e a referência bruta não saem do proprietário. Rotação
da chave exige reprovisionamento do compromisso; divergência bloqueia a leitura.

O status contém somente `company`, `connected`, `number_bound`,
`authenticated_owner`, `owner_instance` e `observed_at` UTC. A instância é um UUID
novo por processo. O compromisso de identidade não é retornado. Os booleanos são
observados no instante da chamada; conexão não é garantia de entrega.

O endpoint POST `/owner-capability` é montado depois da autenticação existente e
devolve `Cache-Control: no-store`. Somente o broker confiável acessa esse transporte,
após verificar o proprietário pelo desafio autenticado existente. O host isolado
nunca recebe o bearer, a chave, endereço de transporte ou acesso às rotas legadas.
O status só é uma atestação do proprietário autenticado nesse contexto; não é um
documento assinado para verificação independente por terceiros.

## Política privada e allowlist

Sem `--owner-policy`, a extensão recusa todas as operações e não retém mensagens.
O argumento aponta para um JSON de política não secreta do proprietário, arquivo
regular privado, do usuário atual e sem symlink final, limitado a 16 KiB. Nenhum
arquivo foi provisionado nesta entrega. Ancestrais e usuário do serviço precisam
estar protegidos pelo host confiável; permissões não isolam processos do mesmo UID.

Campos: `enabled` precisa ser true, `company` precisa ser `mensura`,
`identity_commitment` precisa ser o HMAC hexadecimal aprovado, `chats` mapeia de
um a cinquenta aliases para destinos privados aprovados dentro do proprietário.
Os valores reais só existem na configuração privada; não há exemplos com contatos.
A política é copiada na criação da capacidade e não muda por mutação do chamador.
Configuração inválida fecha a capacidade; falha de leitura impede o startup com
código fixo, sem imprimir configuração ou exceção.

Pedidos aceitos, com conjunto **exato** de campos:

```json
{"op":"status"}
{"op":"read","chat":"CUSTOMER"}
```

Resposta de status: `{ "ok": true, "status": ATTESTATION }`.
Resposta de leitura: `{ "ok": true, "status": ATTESTATION, "messages": ROWS }`.
Cada linha contém `chat` (alias), `id`, `fromMe=false`, `ts` UTC e `body`.
Não há destinatário bruto, remetente, nome, mídia, referência de sessão ou objeto
do socket no envelope. O corpo é conteúdo autorizado e precisa permanecer no
canal privado do broker; nunca registrá-lo em log ou relatório. Não registrar ids.
Erro público único: `{ "ok": false, "error": "owner_capability_denied" }`.

Qualquer outro op, campo extra, destino bruto, alias ausente, prova não vinculada
ou conexão indisponível fecha a leitura. `send`, digitação, read receipt, grupos,
anexos e comandos arbitrários são recusados. Não há retry nem efeito de transporte.

## Snapshot independente da fila

O mesmo ponto que enfileira inbound aceito pelo intake do Hermes copia apenas
texto inbound privado permitido para um anel separado: até 100 linhas globais,
50 por resposta, idade inferior a 24 horas, corpo até 2000 caracteres.
Linhas grandes, antigas, futuras, de grupo, echo ou sem timestamp válido não entram.
Evicção e expiração significam histórico incompleto; ausência não prova ausência
de mensagem. Não há histórico anterior à ativação nem backfill por auditoria.

O leitor nunca usa a rota consumidora. Snapshot retorna cópias; o consumo normal
da fila Hermes não apaga o anel. A extensão não altera a política de intake do
Hermes, portanto não promete capturar mensagens que o intake já rejeitou.
Mudança de socket/identidade ou evento de desconexão limpa o anel. Cada handler
de credenciais, conexão, recibos e mensagens fecha sobre o socket que o registrou
e um token exclusivo de geração. O wrapper descarta eventos se a origem ou geração
deixou de ser atual, inclusive quando o mesmo objeto é registrado novamente.
Um evento antigo não chega à captura, não observa uma prova e não altera conexão
nem fila. A extração assíncrona e a continuação de áudio revalidam a geração após
a espera; o processamento usa a origem registrada, nunca uma releitura do socket
global como origem. A substituição começa desconectada e limpa o anel antes de
registrar handlers, sem herdar a conexão positiva do antecessor.

## Alinhamento com o PR consumidor

O broker confiável do PR 24 deve implementar o adaptador Python `owner.status()`
extraindo `status` após autenticar o proprietário, validar o UUID de instância
provisionado e a idade máxima de 30 segundos, recusando futuro e erro de transporte.
Não marcar `authenticated_owner` no modelo ou fabricar booleanos.

Para `owner.read(chat_privado)`, o adaptador resolve **localmente no broker** o
destino para o mesmo alias da política, chama `read`, revalida a atestação, confere
o alias de cada linha e converte `chat` para `chatId` apenas dentro do broker.
`id`, `fromMe`, `ts` e `body` já correspondem ao contrato do PR 24. O host isolado
recebe apenas o resultado minimizado de `read_raquel_messages`, sem `chatId` bruto.
Após materializar o snapshot, o consumidor reconsulta status/frescor e reconfere
política, allowlist e prazos, conforme o head aprovado acima. O bootstrap vincula
os callbacks de status/leitura à borda concreta `OwnerBoundary`; um objeto bruto
com métodos ou booleanos não satisfaz o contrato. `ToolHost.call` expõe somente
`read` e `reply`, com campos exatos e sem injeção de dependências pelo modelo.
Esse adaptador e o cadastro isolado de ferramentas não são entregues neste PR.

O contrato de envio é `OwnerBoundary.submit(contexto, validador)`; não existe
fallback para `owner.send`. A preparação termina antes da validação final, que
usa `SendContext` imutável e revalida o snapshot/hash, reserva, grant, política,
alçada e prazos. A ordem dos locks é outbox, autoridade do proprietário e ledger
canônico; escritores de política/alçada/conexão precisam compartilhar a autoridade.
Depois da validação, o enqueue síncrono recebe o `ReplySnapshot` exato, sem espera,
I/O intermediário ou retry, e só confirma aceitação com `accepted=true`.

Esta extensão **não implementa submit, preparação, enqueue nem esses locks**.
Seu transporte de leitura também não deve ser confundido com o callback síncrono
de status no executor da admissão final. Não redirecionar para rotas legadas nem
conectar `reply` sem cumprir essa borda no proprietário. O envio depende de uma
capacidade específica revisada, isolamento, provisionamento e autorização
operacional; a operação comercial ponta a ponta permanece BLOCKED.

## Recarga ou reinício

**Ativar exige reinício da bridge, em janela e com autorização próprias.** A versão
atual não possui loader/reload desse módulo nem registro dinâmico dessas rotas.
Imports ESM, registro de handlers e política são carregados uma vez no startup.
Copiar arquivos ou reiniciar apenas o consumidor não carrega a extensão no socket
vivo. A nova fonte entra também no hash de código da bridge, evitando atestar
código auxiliar diferente do carregado. Não executar atualização automática para
esta candidata: o gateway pode detectar mudança do hash e reiniciar a bridge.
Esta entrega não copiou nada para o proprietário instalado nem reiniciou serviços.

## Evidência de validação

`node --test scripts/whatsapp-bridge/trusted_owner.test.mjs`: quatro testes de
contrato aprovados com socket, fila, política e relógio sintéticos. Cobrem leitura
repetida sem consumo, fila drenada depois da cópia, isolamento de referências,
limites, expiração, reset, origem e geração de socket, vínculo divergente, desconexão,
autenticação middleware + handler, allowlist e configuração privada.
Os testes importam o módulo real e a autenticação real, sem listener ou socket de
rede e sem executar o entrypoint da bridge. Não são E2E da bridge viva e não provam
conta vinculada, conexão atual, isolamento do host, integração Python ou entrega.

Contraprova F1 da revisão de `8ea7d14`: o harness independente executou o callback
real de `messages.upsert` extraído em VM, com dois emissores falsos. RED no head
reprovado: uma linha do emissor antigo foi aceita sob a prova positiva do substituto
(esperado zero, observado um). GREEN após a correção: zero linhas. O harness foi
adaptado somente para importar a candidata e fornecer os bindings de registro
`intake`/`intakeSocket`; não executa o entrypoint ou a bridge viva. A regressão
versionada importa o registrador real com emissores falsos e verifica descarte
antes da captura/atestação, preservação da conexão do substituto, inbound atual
aceito, reuso do mesmo objeto em nova geração e continuação suspensa descartada.

Dependências de teste: `npm ci --ignore-scripts --no-audit --no-fund` exclusivamente
no clone de trabalho, usando o lockfile existente, sem alterar manifests ou a
instalação do proprietário. Isso liberou `bridge.native`, `delivery_status` e
`passkey_socket`, antes pendentes por ausência de Baileys. A suíte completa
`node --test scripts/whatsapp-bridge/*.test.mjs` aprovou 52 testes, sem falhas,
com um skip preexistente: integração opcional de WebAuthn com Chromium real.
Esse teste de browser não foi habilitado nesta validação sintética.

Validação adicional: 43 testes do handshake de versão aprovados pelo runner canônico
com transporte falso, um worker e ambiente isolado. `node --check`, `py_compile`,
`git diff --check` e o gate crítico obrigatório dos scripts foram aprovados.
A conferência de versão do adaptador Python e sua fixture incluem o novo módulo.
O Córtex respondeu com indisponibilidade; não se usou contexto anterior presumido.

decisão: capacidade de leitura limitada, inativa por padrão e segregada da fila.
risco: integração e envio do consumidor continuam pendentes de revisão própria.
estado operacional: BLOCKED; revisão do Leonard e autorização antes de ativação.
