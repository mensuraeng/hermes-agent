# Item 381 — candidata de sonda de alerta, sem implantação

**Draft para revisão. Não autoriza disparo, instalação ou reinício.** As reservas
de 22/12 foram canceladas. Leonard decide uma nova janela e dá GO antes de
qualquer comando mutante; Alê confirma o recebimento identificando a sonda.
Este PR não modifica o watchdog instalado, seu job `a990438df230`, sua agenda,
os leitores, o gateway instalado ou os destinatários. Os únicos envios feitos
na validação são chamadas a um objeto falso em fixtures temporárias.

## Base revisável

A branch parte de `mensuraeng/hermes-agent` main `47676981f55de91231fdeef2f0eec47e7c209e78`.
O código instalado foi lido em `f00d0df125db6873dd3fc11807d06f2e1e1cb2c2`;
seu histórico não foi publicado neste PR. Os testes rodam em clones isolados;
base de PR e revisão de compatibilidade não autorizam promover código.

## O que esta candidata demonstra e o bloqueio que permanece

`hermes cron probe-alert submit` cria uma **execução apenas de entrega**, com
`execution_id=probeexec_<32 hex>`, distinta de uma ocorrência do watchdog.
Não é um `cron run`, não chama `trigger_job`, não produz incidente e não roda
script, prompt, agente ou corpo do job. `jobs.json` é lido como JSON canônico,
sem os helpers que podem reparar/gravar o store. Só os campos de roteamento
`id`, `deliver`, `failure_deliver`, `origin` entram no journal privado.

O pedido chega pela fila operacional `cron/delivery_queue.py::enqueue/drain`
ao mesmo consumidor `cron/scheduler_delivery.py::_deliver_result`. O desvio
da sonda ocorre antes do caminho de execução/entrega genérica. O consumidor
reutiliza `_resolve_delivery_targets(for_failure=...)`, `_resolve_target_transport`,
`_live_route_metadata` e `DeliveryRouter._deliver_to_platform`, com o adaptador
vivo autorizado para aquela rota e perfil. Não há transporte HTTP alternativo,
fallback de scheduler, envio a grupo/cliente, mudança de destino ou retry.

**BLOQUEIO do transporte real:** o instalado não oferece o contrato estrito
exigido abaixo. Sucesso genérico de `send`, uma fila aceita ou execução saudável
silenciosa não provam entrega final. Esta candidata NÃO declara adaptadores
existentes compatíveis, não acrescenta tal declaração a eles e não chama o
gateway para descobrir o destino. O transporte falso demonstra o fluxo; não
prova capacidade produtiva. Leonard e o dono do adaptador precisam identificar
o caminho vivo, revisar uma implementação que cumpra o contrato e a ligação
ao mesmo destino antes de uma implantação ou autorização real. Adicionar
somente a declaração abaixo a um adaptador com retries/fallback é proibido.

O escopo suportado é uma única DM de operador, sem thread. Leonard atesta a
identidade do destinatário no arquivo privado; o programa não infere que uma
ID pertença ao Alê. Broadcast, destino local/Bot Chat, múltiplos destinos,
threads e destino divergente são bloqueados. Se a rota real usar esses recursos,
ela permanece NO-GO até revisão de uma extensão específica. A rota de falha
usa `failure_deliver` quando configurado; não é substituída pela rota normal.

## Contrato do adaptador, ainda não implementado no instalado

O adaptador vivo escolhido pelo resolvedor operacional deve expor, por plataforma
lógica, `cron_alert_probe_contracts[platform]` igual a:

```python
{"version": 1, "attempts": 1, "retry": False, "fallback": False,
 "split": False, "final_receipt": True}
```

Seu `send` habitual (ou `send_for_platform` do relay) deve respeitar uma única
chamada de transporte, sem redelivery, split, recriação de tópico, fallback de
formatação ou incidente. O payload é fixo, marcado TESTE, com sonda, origem,
execução e horário. Não há parâmetro de texto livre. A mesma chamada recebe
`job_id` original, `cron_probe_id`, `execution_id`, `cron_probe_created_at` e
`cron_probe_attempts=1`; os metadados de escopo da rota original são preservados.

O resultado final deve ter `success=True` e `raw_response` com:

```python
{"delivery_status": "delivered", "delivery_ref": "dlv_<32 hex minúsculos>",
 "probe_id": "probe_<32 hex minúsculos>",
 "execution_id": "probeexec_<32 hex minúsculos>",
 "delivered_at": 1790000000.0}
```

O adaptador emite `delivery_ref` somente depois de gravar seu recibo final.
Ela é um handle opaco para aquele recibo, não um telefone, URL ou ID nativa.
Não inventar essa referência para converter aceitação/queued em entrega.
`delivered_at` é o horário UTC epoch do recibo, entre a reserva e a leitura
do resultado. Relógios divergentes bloqueiam o aceite, sem tolerância inventada.
`message_id` é opcional e vem somente do transporte; não é fabricado, exigido
ou exportado pelo programa. Uma resposta ambígua, exception ou timeout vai
para `review`, sem novo envio. Quando a API só confirma aceitação, falta
implementar a obtenção do recibo final: essa API não satisfaz este contrato.

## Journal, correlação e revisão

`<perfil>/cron/alert-probes.sqlite` (0600) persiste a correlação privada:
sonda → autorização única → job de origem → execução de entrega → lane →
horário de reserva → rota → recibo final/horário → ACK/horário.
`probe_id`, `execution_id` e `approval_ref` são únicos; os handles de entrega
e ACK também não podem ser reutilizados. IDs nativas ficam apenas no journal
privado. A saída pública contém só handles, job de origem, lane, estados e
horários. Reler/exportar `confirmed` sem entrega, ACK ou horários válidos falha
fechado; não há reconstrução automática de evidência perdida.

Transições normais: `reserved → queued → attempting → delivered → confirmed`.
Uma reserva é commitada antes da fila; `attempting` é commitado antes de tocar
no transporte. Duplicata da mesma sonda ou autorização é recusada. Falha entre
reserva e enqueue deixa um pedido para revisão, nunca reparado/repetido sozinho.
Cancelamento só é permitido em `reserved/queued`; concorre atomicamente com
o claim. Não é possível cancelar/matar uma entrega que já começou.

Timeout tem resultado incerto: não cancela uma chamada em voo nem reenvia.
Uma coroutine ainda não enviada verifica a reserva e aborta se o timeout já
a marcou como `review`. Uma chamada já no transporte pode terminar tarde;
seu resultado não promove o estado automaticamente. O operador reconcilia
esse caso no recibo do transporte; não há comando de retry/resume-send.
`attempting` encontrado após crash também é NO-GO/revisão, nunca retomada.

`accepted=true` exige **entrega final e ACK humano válido do Alê**, identificando
sonda, execução e delivery_ref. `ok`, `queued`, exit 0, `delivered` sem ACK e
ausência de erro mantêm `accepted=false`. O ACK é uma atestação humana
registrada pelo executor após ouvir o Alê, não autenticação automática dele.
Não converter silêncio ou um ACK de outra sonda em confirmação.

## Comandos para uma futura operação autorizada

**Não executar agora.** Não existem janela ou autorização vigentes. O executor
técnico prepara os documentos privados; Leonard verifica o head revisado, perfil,
rota/destino do watchdog e contrato do adaptador, escolhe lane e janela de até
120 segundos. Ele acompanha e dá GO antes de `submit`. Alê confirma pelo canal
operacional habitual; nenhum grupo ou cliente participa.

O executor cria um arquivo JSON privado 0600, fora do repositório, sem copiar
conteúdo de e-mail, tokens ou configuração inteira. Campos obrigatórios:

```json
{
  "probe_id": "probe_11111111111111111111111111111111",
  "approval_ref": "apr_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "job_id": "a990438df230",
  "lane": "normal",
  "home": "/caminho/privado/do/perfil-resolvido",
  "valid_from": 1790000000.0,
  "valid_until": 1790000120.0,
  "approved_by": "leonard",
  "recipient_role": "ale",
  "target_kind": "operator_dm",
  "target": {"platform": "telegram", "chat_id": "ID_PRIVADA_CONFERIDA", "thread_id": null}
}
```

Exemplo deliberadamente sintético, vencido e não utilizável. Gerar handles novos
para uma autorização nova; nunca trocar handle para repetir autorização antiga.
Arquivo 0600 e proprietário local são exigidos; isso preserva privacidade,
não substitui o GO do Leonard. `$HERMES_PROFILE` e os caminhos abaixo são
variáveis operacionais fornecidas e conferidas pelo executor, sem inferência.

```bash
hermes -p "$HERMES_PROFILE" cron probe-alert preflight --approval-file "$APROVACAO_PRIVADA"
# Só inventário, read_only=true, route_verified=false, delivery_authorized=false.
# NÃO é GO; não resolve plugins porque essa descoberta pode inicializar arquivos.

# Somente depois do contrato real revisado, nova janela e GO explícito:
hermes -p "$HERMES_PROFILE" cron probe-alert submit --approval-file "$APROVACAO_PRIVADA"
hermes -p "$HERMES_PROFILE" cron probe-alert status "$SONDA_ID"
```

`submit` resolve a rota operacional; o consumidor a reconfere e compara o
snapshot e a autorização imediatamente antes do único envio. O prazo limita
o início da tentativa. Não executar `cron run`, não editar o job/script/agenda,
não provocar falha, não chamar entrega genérica e não alterar destinatário.

Após `state=delivered`, o executor registra em outro JSON privado 0600:
`probe_id`, `execution_id` e `delivery_ref` exatamente como no recibo;
`ack_ref=ack_<32 hex>` novo; `received_by="ale"`; `received_at` UTC epoch da
confirmação humana explícita, não anterior à entrega nem no futuro.

```bash
hermes -p "$HERMES_PROFILE" cron probe-alert ack --receipt-file "$ACK_PRIVADO"
hermes -p "$HERMES_PROFILE" cron probe-alert status "$SONDA_ID"
# Aceite apenas se accepted=true, state=confirmed e ambos os handles presentes.
```

Não há polling que envie/reenvie; `status` só abre o journal em URI `mode=ro`
e `query_only`. A espera é do operador consultando esse status e ouvindo o
Alê. Sem confirmação até o prazo decidido por Leonard: NO-GO; preservar o
pedido e os recibos para revisão. Não ampliar a janela automaticamente.

## Impacto e volta

Mudam o parser/dispatch do CLI e o consumidor de entrega do scheduler, com
um pacote novo. Nenhum core tool, ciclo do watchdog, agenda ou configuração
é alterado. Instalar uma futura versão exigiria substituir código e reinício
planejado do processo que carrega o consumidor; não há hot reload prometido.
Uma implementação do contrato do adaptador também exigiria revisão e eventual
reinício do seu dono. **Nada foi instalado ou reiniciado por este trabalho.**

Antes de uma volta autorizada, impedir novas autorizações/submits e inventariar
os estados pelo `status`. Para cada sonda ainda não tentada:

```bash
hermes -p "$HERMES_PROFILE" cron probe-alert cancel "$SONDA_ID"
hermes -p "$HERMES_PROFILE" cron probe-alert status "$SONDA_ID"
```

Leonard confere `cancelled` ou o resultado já terminal. Se `attempting/review`
ou entrega ainda em trânsito, parar a volta e reconciliar sem matar/repetir.
Só após essa conferência o responsável por implantação pode voltar à versão
anterior usando o procedimento de release aprovado, não comandos improvisados
aqui. Não apagar/migrar/recriar journal, fila, tombstones ou autorizações.
O envelope enfileirado possui `deliver=local` e `failure_deliver=local`: um
consumidor anterior não o transforma em alerta genérico; também não prova
entrega. O journal retém a evidência e as reservas para evitar replay futuro.

## Validação sintética reproduzível

Usar checkout isolado e interpretador de teste, nunca o runtime instalado.
O runner limpa credenciais e cria homes temporários antes dos imports.

```bash
HERMES_PYTHON=/caminho/venv-de-testes/bin/python bash scripts/run_tests.sh \
  tests/cron/test_alert_probe.py tests/cron/test_delivery_queue.py \
  tests/cron/test_relay_fronted_delivery.py tests/hermes_cli/test_cron_parser_builder.py \
  tests/cron/test_cron_live_delivery_confirmation.py \
  tests/cron/test_cron_home_target_profile_scope.py -q
HERMES_PYTHON=/caminho/venv-de-testes/bin/python bash scripts/demo_cron_alert_probe.sh
python3 -m py_compile cron/alert_probe/*.py hermes_cli/cron.py \
  hermes_cli/subcommands/cron.py cron/scheduler_delivery.py tests/cron/test_alert_probe.py
bash -n scripts/demo_cron_alert_probe.sh
git diff --check
gitleaks git --redact --log-opts='origin/main..HEAD'
```

A demo executa os cenários ponta a ponta normal/falha, com/sem message_id,
somente com transporte falso. Os testes também cobrem ausência de contrato,
ACK/referências nulos, handles privados inválidos, respostas não finais,
cancelamento, timeout, crash antes de enqueue, replay, mudança de rota e
dois perfis A → B → A. Isso prova invariantes sintéticas, não entrega ao Alê.

### Resultado desta preparação (21/12/2026)

- Base do PR: **103 testes passaram**, nos seis arquivos de sonda/fila/rota/parser/
  confirmação/perfis; 53 são da candidata. Demo: quatro cenários passaram.
- Compatibilidade: o mesmo delta foi aplicado em worktree isolada do HEAD
  instalado `f00d0df`, com 76 testes passando nos quatro primeiros arquivos
  do comando acima (o parser dessa base tem um cenário adicional). Somente
  nessa cópia de teste, o hook `tests/conftest.py::pytest_unconfigure` deixou
  de chamar `_reap_session_hermes_processes`: não inspecionar ambientes nem
  sinalizar processos era limite desta tarefa. Não é mudança proposta nem
  teste executado contra o runtime vivo. A aplicação usou diff de contexto
  curto, pois o corpo posterior de `_deliver_result` diverge entre as bases.
- `py_compile`, `bash -n`, `diff --check` e gitleaks no delta passaram.
  As duas bases conservaram o job sintético byte a byte e nenhum corpo foi
  chamado; transporte nativo e relay foram falsos. A revisão independente
  do head final, contrato real e prova de recebimento continuam pendentes.
