# Item 467 — correções da revisão PR #9, 22/12/2026

Base preservada: `3da3ea1b1bc8d7c3ec597dbbfd1938610ec2a2b3`.
Head revisado anterior: `db2e29643d74b9e3a874bfa244bb68e7f1645ade`.
O SHA final desta correção consta no recibo do worker e na PR.
PR #9: https://github.com/mensuraeng/hermes-agent/pull/9 (draft, sem merge).
PR #36 aprovada, sem mudança nesta rodada:
https://github.com/mensuraeng/hermes-scripts/pull/36,
`08c8f2b9d3619e2b8b9d80765f9568f67be8b5cb`, base
`c1383c748e9695c0892939106919253b9b68de51`.

## Correções e regressões sintéticas

1. `bridge_helpers.js:432` copia os bytes arquivados para os caches já aceitos
   pelo gateway. Não amplia raízes aceitas. Recusa/falha do arquivo permite o
   download normal. Testes Node verificam cópia distinta e fallback; coletor real
   Python recebe PDF e OGG nos caches do perfil, sem imprimir caminhos.
2. `readonly_media.js:219` agenda STT em segundo plano; a promessa de extração
   espera somente o arquivo. Teste suspende o transcritor e entrega áudio e a
   próxima mensagem antes de liberá-lo. O transcritor ainda usa cópia descartável
   0600, nunca remove o anexo retido.
3. Removido o listener genérico de histórico de `bridge.js`. Histórico, inclusive
   ON_DEMAND, tem somente o proprietário cancelável original `audio_recover`.
   Teste versionado da entrada real despacha history sync 0/1/6 e verifica zero
   downloads/retentativas do arquivo. Harness isolado sob wrapper original chama
   a rota ON_DEMAND real: exatamente um download e um `:t`, nenhum `:m` de histórico.
4. `readonly_media.js:205` protege aquisição/erros de stream e STT pelo guard
   original, separando rejeição por nome/MIME/tamanho e falha de armazenamento.
   Doze recusas de política não consomem orçamento; falha de rede consome uma.
   O transcritor pode retornar zero na falha: agora exige o status sem conteúdo
   `status=ok` da PR #36; status failed/ausente falha no guard. Teste cobre exit
   zero com falha. `:m` salvo sem `:t` retoma STT na reentrega/reinício sem outro
   download. `:m` de falha continua definitivo, conforme contrato de deduplicação.
5. O arquivo só é chamado na extração depois de modo, owner, DM e allowlist de
   grupo (`bridge.js:888`); `readonly_media.js:251` exclui envelopes ephemeral,
   view-once e contexto de expiração, inclusive aninhados. Testes usam a entrada
   real com DM/grupo recusados e admitidos, história e envelopes transitórios.
   O audit básico e o gravador de metadados do shim continuam com seu alcance
   anterior; esta mudança limita a nova retenção persistente de bytes.
6. `owned_bridge_restart.py:22` valida PID e hora de início da filha E do pai,
   PPID, executável exato, token exato do script em argv e posse da porta.
   `owned_bridge_restart.py:35` repete todos os campos imediatamente antes do SIGTERM;
   psutil também protege contra PID reutilizado. Oito testes recusam identidade
   alterada, inclusive mudança entre validações; só a filha correta recebe sinal.
   O plano abaixo cobre ativação do adaptador, versão carregada e volta.
7. As dependências operacionais não publicadas estão identificadas por hashes
   abaixo. Não foram incorporadas à PR, alteradas ou substituídas pelo worker.
8. `readonly_media.js:105` exige tamanho positivo e igual ao declarado quando
   presente. Testes cobrem vazio com/sem declaração, truncado e excesso declarado,
   sem arquivo final nem parcial. Tetos e recusa de symlink seguem cobertos.
9. `adapter.py:846` resolve JSONL, habilitação do audit e opt-in STT pelo escopo
   do perfil. YAML extra pode definir `readonly_audit_path` e
   `audit_audio_transcribe`. Os parâmetros entram no fingerprint; testes com
   escopo secundário comprovam ausência de herança do perfil de lançamento.
10. `adapter.py:785` repassa `audit_media_dir` e `audit_media_max_bytes` como
    argumentos em todo spawn gerenciado. Teste verifica os valores efetivos.
    `adapter.py:759` agrega hashes dos módulos JS/MJS locais ao fingerprint,
    cobrindo helpers e wrapper na adoção. Teste troca bytes de um módulo e
    confirma fingerprint diferente. README documenta todas as opções.

## Execuções desta rodada

Incidente de carga: antes da orientação recebida às 11:56, suites/checks foram
executados em paralelo e nice 0. O coordenador informou load 42 às 11:50, recusa
do Córtex e queda do runtime Orca, e ajustou os processos em andamento para
nice 19. Não reiniciei as suítes por isso; comandos posteriores de teste/hook
passam a nice 19, uma suíte por vez, com no máximo dois workers.

Todos os setups, runners e hooks desta rodada recebem explicitamente:

```sh
export HOME="$PWD/scripts/whatsapp-bridge/node_modules/.item467-local/fake-home"
export HERMES_HOME="$HOME/profile"
export HERMES_RUNTIME_DIR="$PWD/scripts/whatsapp-bridge/node_modules/.item467-runtime"
LOCAL="$PWD/scripts/whatsapp-bridge/node_modules/.item467-local"
```

Essas atribuições são documentação dos comandos executados, exclusivamente no
workspace. Setup provisionou ferramentas temporárias no destino isolado; nada
foi instalado globalmente ou em produção. Nenhuma leitura de sessão, JSONL,
mídia, logs ou segredos reais; nenhum sinal a processo real. Filhos encerrados
pelos testes pertencem às fixtures. Cópias autorizadas de código externo e
saídas de teste ficam ignoradas em `$LOCAL`, fora do commit.

- `PYTHONDONTWRITEBYTECODE=1 bash setup-hermes.sh --runtime-only --test-environment`:
  exit 0, ferramentas e ambiente de teste verificados por hash no runtime isolado.
- `node --test scripts/whatsapp-bridge/*.test.mjs`: 75 testes, 74 aprovados,
  zero falhas, um skip preexistente de Chromium real.
- `scripts/run_tests.sh tests/gateway/test_whatsapp*.py tests/gateway/test_runner_fatal_adapter.py tests/scripts/test_whatsapp_owned_restart_identity.py -j2 -q`:
  264 aprovados, zero falhas, 12 skips de plataforma; 31 arquivos, exit 0.
- `scripts/run_tests.sh "$LOCAL/test_readers_and_transcriber.py" -j1 -q`:
  três aprovados; leitores antigos aceitam `:m` aditivo e transcritor preserva
  `isGroup`. Parsers delegados exercitados somente por AST, sem mains/config/
  banco/imports externos; não provam heurísticas comerciais.
- `node "$LOCAL/wrapper_contract.mjs"`: aprovado; wrapper original, quatro
  anexos, áudio de grupo, STT da PR #36 com subprocessos sintéticos, dedup,
  permissões, health autenticado e ON_DEMAND exclusivo (1 download/1 transcrição).
- `WHATSAPP_LABELS_FILE=<fixture> WHATSAPP_LABELS_SNAPSHOT=off node "$LOCAL/breaker_contract.mjs"`:
  aprovado com shim original: cinco falhas em dez minutos, janela móvel,
  sucesso intercalado/tardio sem reset, rejeição assíncrona, desligamento permanente.
- `WHATSAPP_BRIDGE_DIR=<ponte-workspace> ITEM467_BRIDGE=<ponte-workspace> NODE_OPTIONS=--import=$LOCAL/test-hooks.mjs bash "$LOCAL/original-tests/tests/run_whatsapp_3000.sh"`:
  RESULTADO: tudo passou, três suítes originais e syntax checks. Hooks substituem
  somente silenciador não autorizado por módulo vazio e bridge_auth vivo pela
  cópia do workspace. Código original do disjuntor não foi modificado.
- RED → GREEN: novas regressões de fallback, política do disjuntor, stream vazio
  e intake foram executadas sobre `git archive db2e296`: quatro falhas funcionais,
  depois verdes no candidato. Fixtures próprias, sem dados externos.
- `sh scripts/run-lefthook run pre-commit`: exit 0; lint Python e move shims aprovados, jobs JS sem arquivos aplicáveis.
- Gitleaks 8.30.1: staged: exit 0, nenhum segredo; verificação do intervalo final registrada abaixo.
- `sh scripts/hook-just check`: 22 checks; falhas amplas em ruff/health nos arquivos
  não alterados `plugins/image_gen/openai-codex/__init__.py` e
  `tests/plugins/image_gen/test_sunburst_review.py`. As duas ocorrências desta
  mudança (literal de diretório temporário no README e catch amplo) foram corrigidas;
  reexecução: no-tmp aprovado; health ainda reprova em seis ocorrências
  nesses dois arquivos, sem diferença contra a base carry. Nenhuma ocorrência
  restante aponta para os arquivos alterados nesta rodada.
- `node --check` nos módulos da ponte; `git diff --check`: aprovados.

A suíte integral Python do repo, Whisper/ffmpeg reais, Chromium real, WhatsApp
real e aceite operacional: NÃO EXECUTADOS nesta rodada. A revisão independente
anterior rodou a suíte integral e reproduziu sua falha de macOS também na base;
esta rodada roda os contratos Node completos e a seleção gateway acima.
A nova revisão independente ainda é necessária. Linhas `:m` aumentam contagens
por linha/mídia/protocolo; consumidores que contam mensagens devem filtrar protocol.

## Dependências operacionais e preservação da versão

As duas PRs, sozinhas, NÃO reproduzem a instalação. Os três arquivos principais
abaixo não estão na base publicada consultada do hermes-scripts; os commits
locais `5b53816`/`13d795a` não foram levados à PR #36. Estes hashes identificam
as CÓPIAS DE CÓDIGO autorizadas usadas nos testes, não atestam bytes carregados
em produção hoje. Fonte: pasta operacional `~/.hermes/scripts/whatsapp-bridge-silencio`.

| Arquivo | SHA-256 da referência isolada |
|---|---|
| audio_recover.mjs | e81322b67d46e69cd2f47f15d184fc8c1d918cc2067b69ce288e0f3c1c9a8724 |
| bridge_labels.mjs | 365098dbf6f30c0d1552084af1fcc02b84ce66b17233c5232fd0a9b2c7d839b8 |
| shim_baileys.mjs | 98f99a16f0c93e36da42c6e1bb1dd265e96c94ee3b7aeefd765768bd4107cd0c |
| shim_express.mjs | 13eb1b3e82449c8ef59ea817e3219cff7c84bfb233ae19f3374f097bed1ce349 |
| bridge_labels_state.mjs | 453b8f62271defd51443bf980c1861418ea62049a49c3ed760c357aacdf9ed46 |
| labels.mjs | 7e98a37de97a575885955d4db750de259564b032c66733cfa8de9bcfbc0305cf |

Transcritor operacional de referência antes da PR #36:
`56f2202812d96ef3e5d5d7620b382cb9b6f1b95b024c60267178042668e6c119`.
Leonard deve conferir hashes na janela, guardar snapshot privado do código
operacional completo com manifesto SHA-256, e interromper instalação diante de
divergência até identificá-la. Incluir também o silenciador importado pelo wrapper,
que não foi autorizado para cópia/teste aqui. Não versionar cópias desses fontes
externos nesta PR. A correção de log depende desse audio_recover não publicado.

Compatibilidade externa (cópias autorizadas, execução só sobre fixtures):
`~/.hermes/arco-runtime/projects/sentinela-analytics/scripts/ingest_observed_events.py`
sha256 `fa5215cae667be41bb5cca961c45a6003ca6ee4c9eacb5c12118ca028e613c6f`;
`~/2nd-brain/06-agents/leonard/tools/whatsapp_signal_intelligence.py`
sha256 `92192a22a3fcc4fda7a74200320e49aefb65cb225f374a395bf6599dc788279d`.
Nada escrito no 2nd Brain.

## Reinício — evidência e limite da prova

`adapter.py:672` aceita `extra.bridge_script`, inclusive bridge_labels.mjs;
`:250` usa spawn_owned, `:1080` lança com mesma sessão/porta e novo bearer HTTP,
`:913` espera health em duas fases de 15 s; `:502` exige prova HMAC antes de bearer.
`:1163` trata saída SIGTERM da filha como fatal recuperável quando o pai continua.
Passkey/código 78 não é recuperável (`:903`). Não apaga credenciais WhatsApp.
`gateway/run_adapters.py:411` enfileira antes do disconnect e `:447` mantém o pai
vivo quando há retry; `:728` watcher e `:828` reconexão. Primeiro tick 10 s;
backoff 30/60/120/240/300 s (`gateway/run.py:3059`), teto 300 sem limite de
retentativas recuperáveis. Supervisão do watcher tem orçamento distinto de cinco
reinícios, depois camada lenta 300 s/seis tentativas. Falha de ambiente ou watcher
esgotado impede garantia absoluta. Nenhum estado vivo foi inspecionado.

`tests/gateway/test_whatsapp_owned_bridge_restart.py:19`: runner e adaptador reais,
filha HTTP sintética sai por /exit e por SIGTERM em dois casos. Novo PID, pai com
mesmo PID, stop não chamado, mesmo caminho e sentinela da sessão sintética.
Preflight/reapers e dependências alheias à prova são substituídos. Não é teste
WhatsApp nem atestado do processo vivo.

**Para ativar esta entrega completa, é necessário reiniciar o gateway inteiro na
janela das 02:40**: as correções 9/10 e o novo fingerprint são Python; o processo
pai já carregado não as recebe reiniciando só a filha. O PID 45355 informado é
referência histórica, nunca alvo fixo. Leonard precisa identificar o HOME/perfil,
executável e checkout do pai pela gestão operacional autorizada. Se for gateway
standalone/default desse perfil, o comando de gestão é
`HERMES_HOME="$VERIFIED_PROFILE_HOME" "$HERMES_CLI" --profile "$VERIFIED_PROFILE_NAME" gateway restart`.
Para host multiplexado, um restart de perfil pode só recriar adaptadores com
Python antigo (`hermes_cli/gateway_profile_lifecycle.py:118`); precisa restart do
host identificado, `"$HERMES_CLI" --profile default gateway restart --all`, somente
se essa for a identidade confirmada. Não adivinhar serviço, perfil ou unidade;
sem identificação, parar e usar a janela com o responsável. CLI trata supervisor
externo sem criar outro gateway (`hermes_cli/gateway.py:5415`).

## Roteiro Leonard — janela 02:40, NÃO EXECUTADO pelo worker

1. Registrar SHAs aprovados, identidade do gateway (PID + início), perfil/HOME,
   script e executável exatos, wrapper esperado, watcher e método de gestão.
   Criar backup privado 0700 com nome único UTC + SHA anterior; manifesto SHA-256
   do código anterior e da candidata. Sem sessão, dados ou segredos nesse backup.
   Incluir todos os arquivos listados em `git diff --name-status 3da3ea1b1b..HEAD`
   e o transcritor da PR #36; registrar quais arquivos são novos e quais já existem.
   Preservar a pasta operacional completa e seus imports identificados acima.
2. Instalar somente código aprovado e opções do perfil; não sobrescrever wrapper,
   audio_recover, sessão, feed ou anexos. Reiniciar o gateway identificado para
   carregar Python novo. Confirmar novo início do pai, filha sob esse pai, mesmo
   perfil/sessão, health connected sem QR/passkey. Validar hashes instalados,
   `scriptHash` autenticado e fingerprint gravado pelo adaptador novo; ele precisa
   corresponder ao ambiente efetivo e hashes dos módulos aprovados. Um health
   connected sozinho não prova versão nova. Nunca imprimir bearer ou credenciais.
3. Para futura troca SÓ de JavaScript, com adaptador novo já carregado e supervisor
   comprovado, registrar em snapshot privado os campos abaixo com psutil (tempos
   `create_time()` completos, não hora arredondada de ps). Revisar porta 3000,
   PPID e script EXATO; não inferir identidade por substring. Com valores dessa
   identidade revisada, o comando exato para encerrar somente a filha é:

   ```sh
   "$GW_PYTHON" "$APP_ROOT/scripts/whatsapp-bridge/owned_bridge_restart.py" \
     --pid "$BRIDGE_PID" --started "$BRIDGE_STARTED" \
     --parent-pid "$GATEWAY_PID" --parent-started "$GATEWAY_STARTED" \
     --executable "$NODE_EXACT_PATH" --script "$WRAPPER_EXACT_PATH" \
     --port 3000 --signal
   ```

   GW_PYTHON é o interpretador verificado com psutil; APP_ROOT contém o helper
   aprovado. Sem --signal ele só valida. Com --signal revalida todos os campos
   imediatamente antes do sinal. Qualquer divergência/erro: nenhum retry cego.
   Esperar poll/watch/backoff e novo PID/início da filha, pai com mesma identidade,
   porta 3000, health autenticado connected e versão esperada. Não usar pkill,
   killall, sinal ao grupo ou ao pai. Sessão preservada = mesmo destino e conexão
   sem novo pareamento, não comparar hashes de credenciais mutáveis.
4. Aceite por metadados: PDF DM de message_id `3EB0024A203872AF92FA22`, 22/12 09:01,
   e áudio de 18/12 no grupo Gestão de Ativos (Leonard seleciona ID exato sem
   imprimir conversa). Verificar `:m` único, status saved, arquivo regular sem
   symlink, 0600, bytes positivos/<= teto, MIME PDF/áudio, isGroup false/true,
   diretório 0700; áudio `:t` com isGroup true. Não abrir conteúdo ou imprimir body,
   ID pessoal/caminho completo no recibo. Histórico não é arquivado automaticamente:
   o PDF antigo sem mediaKey não é recuperável só pelo ID; precisa reentrega
   completa autorizada, relacionando IDs se mudar. Recuperação ON_DEMAND do áudio
   antigo gera só `:t` pelo proprietário original; para aceite de retenção precisa
   upsert completo admitido e não transitório. Ausência de `:m` antes disso é
   esperada. Sem payload/consentimento, registrar aceite real NÃO EXECUTADO.
5. Na reentrega admitida, confirmar um `:m` e mesmo tamanho/mtime, sem ler bytes.
   Testar próxima mensagem enquanto STT está pendente; não esperar Whisper para
   entrega. Resultado público só contagens, tipo, tamanho, modo, isGroup e status.

## Rollback

Usar o backup UTC + SHA do passo 1, conferir manifesto, restaurar TODOS os
arquivos substituídos (inclui adapter.py, bridge.js, bridge_helpers.js,
readonly_audit_local.js e transcritor conforme inventário) e remover SOMENTE
arquivos de código novos registrados no inventário quando não existiam antes
(por exemplo readonly_media.js; helper de operador pode ficar no workspace).
Restaurar o conjunto exato do wrapper/audio_recover/imports do mesmo snapshot,
caso tenham sido tocados pelo operador. Nunca remover sessão, JSONL, anexos,
recibos ou linhas `:m`; leitores antigos continuam compatíveis.
Como há Python alterado, fazer rollback pelo restart do MESMO gateway identificado
na janela e validar novo início, perfil, wrapper, hashes anteriores, fingerprint
anterior compatível e health connected sem novo pareamento. Para rollback somente
JS com pai correto já carregado, repetir o helper com uma NOVA identidade revisada,
sem reutilizar PID/início antigo. Falha de watcher, reconexão ou prova de versão:
parar tentativas de reinício da filha e usar gestão do gateway na janela.

## Limites e desvio anterior

Crash pode deixar recibo vazio/parcial e impedir retry automático. Não há suporte
a duas pontes independentes no mesmo JSONL, inspeção de conteúdo MIME ou limpeza
automática de retenção. Proteção por pathname não cobre troca concorrente de
ancestral por processo do mesmo UID; ancestrais precisam ser confiáveis.

O pre-commit anterior (10:04) provisionou sem HOME/destino isolados. A revisão
independente confirmou facts.json e bytecode em ~/.hermes/tools. Essa ocorrência
continua registrada, sem alegar isolamento retroativo. Nesta rodada setup,
pre-commit e commit recebem isolamento explícito; não inspecionei, apaguei nem
alterei ~/.hermes/tools. A apuração/remediação anterior é tratada separadamente.
