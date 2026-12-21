# Item 381 — adapter candidato de transporte, rodada 3

**BLOCKED operacional; somente draft.** Depende do #4, head
`f7c527e9391d22b1ab44babc0a56ec43ed673b40`. Nada instalado, recarregado ou
enviado. As antigas reservas de 22/12 estão canceladas; este roteiro não
ressuscita janela nem autorização. Leonard deve aprovar o head final e uma
nova janela; Alê deve confirmar a sonda identificada para fechar o recibo.

## 1. Rota observada sem acessar o processo

A evidência minimizada está em [probe-route-round3.json](evidence/probe-route-round3.json):
commit instalado completo, hashes SHA256 dos fontes/configuração, funções e
linhas. O coletor não importa Hermes, não lê `.env`, não chama CLI do cron,
não acessa rede nem consulta o gateway. A leitura de jobs seleciona apenas o
job `a990438df230`; seu prompt e os valores de destinatário não saem do coletor.
Nenhum hash de destinatário é publicado.

No registro lido em 21/12: `script=mail_realtime_watchdog.py`, `deliver=origin`
e `failure_deliver=origin`. Ambos apontam ao **mesmo origin Telegram**, com
formato de conversa privada positivo, sem thread; há user_id e não há scope_id.
Isso demonstra a igualdade da rota configurada, não identifica a pessoa.
A configuração YAML tem SHA256 registrado, sem exportação do seu conteúdo.

Caminho no instalado `f00d0df125db6873dd3fc11807d06f2e1e1cb2c2`:

1. `cron/scheduler_delivery.py::_delivery_lane_value` escolhe a rota normal ou
   a substituição de falha. `_resolve_origin`, `_resolve_single_delivery_target`
   e `_resolve_delivery_targets` resolvem `origin` para a conversa já salva;
   não escolhem uma entrega genérica do scheduler.
2. `_resolve_target_transport` chama
   `gateway/delivery.py::resolve_delivery_transport`: adapter nativo vivo e
   habilitado ganha; sem ele, Relay só é elegível se declarar `fronts_platform`.
   Nenhum desses ramos foi chamado nesta inspeção.
3. `_live_route_metadata` preserva o user_id da origem. `DeliveryRouter._deliver_to_platform`
   usa o transporte resolvido. O resultado natural do watchdog segue a rota
   normal; resultado categorizado como falha segue `failure_deliver`.
4. `mail_realtime_watchdog.py::main` é silencioso quando saudável. Executá-lo
   não injeta TESTE e pode recuperar filas ou iniciar leitores: não foi executado.

**Limite explícito:** sem introspecção do processo, não é possível provar se
hoje o objeto carregado é nativo ou Relay, qual código Python está carregado,
nem que a conversa seja do Alê. Arquivo em disco e PID não provam isso.
O coletor sempre retorna `go=false`. A prova completa da rota **efetivamente
carregada permanece BLOQUEIO** e precisa de evidência autorizada pelo Leonard,
sem expor o destino. A candidata recusa Relay, transporte não auditado ou
adapter instalado antigo; não disfarça essa ausência como transporte disponível.

Readback permitido, sem envio:

```bash
python3 scripts/probe_route_readback.py \
  --installed /usr/local/lib/hermes-agent \
  --home /Users/aguiaralexandre/.hermes
```

O hash do jobs.json é da fotografia inteira e muda com bookkeeping normal;
a repetição compara os campos de rota em privado, não exige congelar a agenda.

## 2. Contrato implementado pela candidata

`TelegramAdapter.send` reconhece exclusivamente `cron_probe_id` antes do
caminho normal de reconexão. `cron/alert_probe/telegram_once.py::send_probe`
revalida a aprovação de até 120 segundos, o estado `attempting` do journal do
#4, job de origem, execution_id, horário, alvo privado e payload fixo TESTE.
Não roda o job, não altera seu script nem o registro/agenda recorrente.

Usa **o mesmo adapter resolvido, seu Bot existente, HTTPXRequest existente e
pool primário existente**, preservando configuração de proxy/TLS. Não cria
bot nem cliente HTTP alternativo. A exceção deliberada é a política de envio:
uma chamada `Bot.send_message`, texto simples, sem formatação rica, split,
arquivo, reconexão, flood retry, fallback para outro bot, endereço IP ou Relay.
`TelegramFallbackTransport` recebe um fence `ContextVar` só naquela tarefa:
manda ao pool primário uma vez, sem reescrever o destino e sem alterar sticky IP.
Outros envios continuam com a política normal existente.

As garantias são verificadas antes do envio: tipos exatos Bot/ExtBot,
HTTPXRequest e AsyncClient auditados; nenhum rate limiter, auth hook ou event
hook; redirects desativados; transporte com hook novo; pool HTTPX sem retry.
Classe/requisição customizada ou módulos misturados após recarga parcial:
NO-GO. O caminho de pool direto da base pública e o `PoolGeneration` instalado
são suportados, ambos sem troca de geração como tentativa de recuperação.
Não se desativa proxy/TLS nem se troca configuração para fazer a prova passar.

Antes da chamada, uma reserva única por probe_id e execution_id é COMMITada
em `probe_transport` no journal privado do #4. Queda antes da rede, timeout,
429, redirect, erro de parsing e falha de conexão nunca autorizam repetição.
A reserva permanece `attempting` ou `review`, e a revisão é manual. Uma chamada
tardia depois do timeout do consumidor pode terminar: isso continua ambíguo e
não causa reenvio nem aceite automático.

Sucesso exige que o fence tenha observado exatamente uma chamada ao pool e
que o SDK devolva o resultado final com a mesma conversa privada. Persiste
`delivery_ref=dlv_<32 hex>`, probe_id, job, execution_id, criação e entrega antes
de devolver o recibo. A referência opaca é um handle local do recibo persistido,
não um message_id inventado. `message_id` só é copiado do retorno nativo,
quando presente, e fica privado. `ok` isolado, `queued`, saída zero e ausência
de exceção não fecham o recibo.

A resposta Telegram é prova de aceitação final pela plataforma naquela
conversa, **não de leitura humana**. O recibo só vira `confirmed` depois de
`service.acknowledge` do #4 com probe_id, execution_id, delivery_ref,
ack_ref opaco e horário. Alê deve reconhecer a sonda identificada; o executor
registra a confirmação humana como atestado e mantém a prova privada. O CLI
não autentica por si só a autoria desse atestado. Confirmação automática/falsa
não foi implementada nem autorizada.

## 3. Compatibilidade demonstrada, sem promover a base antiga

O instalado é mais novo que a base pública do #4. Não se instala este checkout
por cópia integral. [probe-interface-diff-f00d0df.json](evidence/probe-interface-diff-f00d0df.json)
compara assinaturas AST da base candidata, instalado e cópia adaptada:

| Interface | Diferença da base para instalado | Aplicação isolada |
| --- | --- | --- |
| TelegramAdapter.send | `Optional[Dict]` → `Optional[dict]`; mixins novos | Assinatura instalada preservada; branch TESTE antes de reconnect |
| TelegramFallbackTransport.__init__ | `connect_budget` keyword-only e PoolGeneration | Construtor instalado preservado; helper reconhece geração |
| handle_async_request | Mesma assinatura; orçamento e pools novos | Hook antes do walk, corpo normal instalado preservado |
| _resolve_target_transport / _live_route_metadata | Mesmos parâmetros | Sem substituição por versões antigas |
| DeliveryRouter._deliver_to_platform | Mudança de anotação Dict → dict | Assinatura e resolver instalados preservados |

Preparação reproduzível de **nova cópia isolada**, nunca destino instalado:

```bash
python3 scripts/prepare_probe_installed_compat.py \
  --installed /usr/local/lib/hermes-agent \
  --destination /tmp/item381-probe-compat-review
cd /tmp/item381-probe-compat-review
HERMES_PYTHON=/tmp/item381-probe-testenv/bin/python bash scripts/run_tests.sh \
  tests/cron/test_probe_telegram_once.py tests/cron/test_alert_probe.py \
  tests/cron/test_delivery_queue.py tests/cron/test_relay_fronted_delivery.py \
  tests/hermes_cli/test_cron_parser_builder.py tests/gateway/test_telegram_network.py -q
```

O preparador exige o hash exato `f00d0df`, extrai apenas o commit rastreado via
`git archive`, aplica o patch mínimo de integração do #4, copia os módulos novos
e insere os dois hooks. Não copia configurações/credenciais e não importa o
runtime instalado. No **conftest da cópia apenas**, omite o process reaper de
fim da sessão, que poderia inspecionar/sinalizar processos; demais guards ficam.
O JSON confirma `runtime_interfaces_preserved=true`.

Validação em 21/12, sem rede:

- Candidata: **142 testes** em nove arquivos, incluindo 19 casos do adapter,
  53 da sonda, `tests/cron/test_probe_route_readback.py` (readback sintético)
  e regressões de roteamento, fila, perfis e transporte normal.
- Cópia isolada do instalado: **118 testes** em seis arquivos, incluindo os
  mesmos 19 casos e o SDK Telegram 22.8 / HTTPX 0.28.1. Não é execução produtiva.
- Demo sintética normal e falha: queue → resolver/router existentes → entry
  `send` nativo extraído do fonte → SDK real → rede falsa → recibo persistido →
  ACK humano simulado identificado. O corpo do job é proibido no teste.
- Os testes também cobrem queda após reserva, timeout, connect error, flood 429,
  redirect, correlação inválida, pool com retry, client não auditado e hook
  antigo. O fake terminal conta chamadas e não acessa rede.

```bash
HERMES_PYTHON=/tmp/item381-probe-testenv/bin/python bash scripts/demo_cron_probe_transport.sh
HERMES_PYTHON=/tmp/item381-probe-testenv/bin/python bash scripts/demo_cron_alert_probe.sh
python3 -m py_compile cron/alert_probe/telegram_once.py scripts/prepare_probe_installed_compat.py scripts/probe_route_readback.py
bash -n scripts/demo_cron_probe_transport.sh
git diff --check
```

## 4. Impacto e volta

Muda código do scheduler consumidor (#4), adapter Telegram persistente e seu
transporte de rede; novos módulos precisam ser carregados **juntos**, em futuro
head integrado com o instalado. Merge, instalação e reinício seguem proibidos.
Processos consumidores e adapter persistente exigirão recarga coordenada;
qualquer comando operacional é **comando certificado pelo Leonard**.

Backup futuro deve preservar o commit instalado, módulos íntegros e journal
privado consistente. Rollback futuro restaura o código anterior e faz a recarga
certificada dos mesmos consumidores. **Não apaga o journal, fila, reservas,
recibos ou ACKs e não reconduz `attempting/review` a `queued`.** O instalado
anterior não sabe consumir sondas: filas sintéticas ficam em quarentena;
o ramo `local` da entrada sintética impede envio genérico em consumidor antigo.
Retornar o código não prova que objetos persistentes foram descarregados.

NO-GO: rota humana/adapter carregado não atestado, drift de hash/interface,
custom SDK pipeline, falta de aprovação/janela nova, múltiplos consumidores,
backlog/inflight ambíguo, backup/recarga/volta não certificados ou falta do
ACK identificado do Alê. Revisão independente do head final é obrigatória.
