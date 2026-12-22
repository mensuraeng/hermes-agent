# Item 467 — entrega isolada, 22/12/2026

Base: `3da3ea1b1bc8d7c3ec597dbbfd1938610ec2a2b3`. SHA final no recibo do worker/PR.
Nenhuma leitura de sessão/JSONL/mídia/log real ou sinal a processo real foi feito.
Somente filhos sintéticos dos próprios testes foram encerrados. Instalação/aceite
ao vivo ficam com Leonard. Há um desvio de isolamento no hook, descrito abaixo;
não se afirma ausência de escrita em ~/.hermes.

## Implementação

bridge.js mantém downloadMediaMessage e socket existentes. readonly_media.js
arquiva documentos/imagens/vídeos/áudio, inclusive grupos admitidos pelo gate;
streaming, teto configurável, folha 0700, arquivos 0600, temporário exclusivo,
rename, limpeza em erro, nomes sanitizados + hash + extensão MIME validada.
Nenhum nome original compõe caminho. Recusa nomes com separadores/../NUL/controles
ou mais de 255 bytes; recusa MIME fora da allowlist. Linha aditiva :m protocol,
body vazio, status, mediaPath/fileName/mimetype/isGroup. Recibos e JSONL impedem
novo download/append na reentrega, history e reinício. Extração do gateway reutiliza
arquivo, sem segundo download. Startup omite caminho da sessão/lista de telefones.
Ver README-readonly-media.md para flags, esquema e operação.

O carry pertence ao bridge: ele já detém socket, group policy e extração.
A combinação com o shim consome somente as capacidades opcionais safe/audioOff,
sem modificar wrapper/disjuntor. O mesmo transcritor recebe cópia descartável
0600, mantendo o áudio arquivado. Falha fica isolada do restante da mensagem.

Wrapper real autorizado: ~/.hermes/scripts/whatsapp-bridge-silencio/bridge_labels.mjs,
linhas 13–29, substitui imports somente do bridge. shim_baileys.mjs:12,21–39
carrega audio_recover opcional e preserva cinco falhas numa janela móvel de dez
minutos; sucesso não zera, desligamento permanente até reinício. Implementação
original e seus testes não foram alterados. Commits locais 5b53816/13d795a não
estão nos refs publicados consultados; audio_recover.mjs não existe no clone do
branch publicado. Dependência operacional ainda não publicada deve ser resolvida
por Leonard para instalação reproduzível somente pelas PRs.

Segundo commit hermes-scripts: `08c8f2b9d3619e2b8b9d80765f9568f67be8b5cb`,
base publicada origin/feat/migracao-openclaw-hermes
`c1383c748e9695c0892939106919253b9b68de51`. Como o transcritor também não está
nesse branch, adiciona o arquivo autorizado completo com somente a mudança
funcional do log, mais teste. Nenhum commit local não publicado foi incorporado.
A correção depende do audio_recover operacional ainda não publicado. Log só
registra type/contagem/status, sem ID, caminho, texto ou exceção original.

## Testes e evidências

Node 22.23.1; npm ci --ignore-scripts --no-audit --no-fund na pasta da ponte,
cache manual só no workspace. Python/dependências dos testes em venv descartável.
O hook automático de commit teve o desvio descrito abaixo. Testes Python com HOME/HERMES_HOME/HERMES_RUNTIME_DIR
sintéticos e HERMES_PYTHON apontando para
scripts/whatsapp-bridge/node_modules/.item467-python/bin/python.

- `node --test scripts/whatsapp-bridge/*.test.mjs`: **67 testes: 66 aprovados,
  zero falhas, um ignorado** (Chromium real, preexistente). Dezoito contratos novos
  cobrem PDF/DOCX/XLSX/imagem/vídeo DM e grupo, áudio de grupo, permissões,
  transcritor que remove input, nome/MIME malicioso, symlink folha/ancestral,
  teto declarado/stream/exato, falha de download, duplicata concorrente/reinício/
  mudança de diretório, reutilização na extração, linhas antigas e guard opcional.
- `node --check scripts/whatsapp-bridge/bridge.js` e readonly_media.js:
  aprovados; `git diff --check`: aprovado.
- `scripts/run_tests.sh tests/gateway/test_whatsapp_owned_bridge_restart.py tests/gateway/test_whatsapp_connect.py tests/gateway/test_runner_fatal_adapter.py -q`:
  **28 aprovados, zero falhas, cinco ignorados por plataforma Linux/Windows**.
  Tentativa anterior inconclusiva por psutil ausente no teardown; instalado só
  no venv temporário, nova execução completa terminou exit 0.
- No segundo checkout, `python3 tests/test_whatsapp_transcriber_log.py`:
  **um teste aprovado**, sucesso e falha; py_compile aprovado.
- Artefatos locais ignorados: scripts/whatsapp-bridge/node_modules/.item467-local
  (abaixo, LOCAL). Cópias autorizadas de código externo ficam fora do commit.
  `node "$LOCAL/wrapper_contract.mjs"` da raiz: aprovado com wrapper original,
  socket sintético, quatro downloads stream, transcritor original com
  subprocessos sintéticos, áudio :t com isGroup true, dedup upsert/history,
  modos e /health autenticado. Mesmo harness sobre git archive do carry original
  com TEST_BRIDGE_DIR falha: zero :m versus quatro esperadas, RED → GREEN.
- `HOME=<fake> WHATSAPP_LABELS_FILE=<fake.json> WHATSAPP_LABELS_SNAPSHOT=off node "$LOCAL/breaker_contract.mjs"`:
  aprovado usando shim original: janela móvel, sucesso intercalado/tardio,
  rejeição assíncrona, quinta falha, desligamento permanente.
- `HOME=<fake> WHATSAPP_BRIDGE_DIR=<bridge-workspace> ITEM467_BRIDGE=<bridge-workspace> NODE_OPTIONS=--import=$LOCAL/test-hooks.mjs bash "$LOCAL/original-tests/tests/run_whatsapp_3000.sh"`:
  **RESULTADO: tudo passou**, três suítes originais e syntax checks. Hooks só
  substituem silenciador não autorizado por módulo vazio e bridge_auth vivo pela
  cópia do workspace. O teste original com git show recebeu -C para ler apenas
  código histórico autorizado do repo local. Implementação dos shims inalterada.
- `scripts/run_tests.sh "$LOCAL/test_readers_and_transcriber.py" -q`:
  **três aprovados**. Responder/monitor preservam texto antigo, watchdogs aceitam
  novas linhas/IDs. Parsers delegados preservam a mensagem e acrescentam protocolo
  com identidade distinta. Teste do transcritor preserva isGroup e remove PII do
  log. `bash -n "$LOCAL/readers/whatsapp_mia_bridge.sh"`: aprovado.
  Loops/pipeline autorizados encaminham caminhos, sem outro parser local.

Parsers delegados: execução por AST somente das classes/funções de parsing, sem
mains, configuração, banco ou imports externos. RULES/KEYWORDS sintéticos vazios
não provam heurísticas comerciais, apenas compatibilidade estrutural.
Fontes lidas/copiadas e sha256:

- ~/.hermes/arco-runtime/projects/sentinela-analytics/scripts/ingest_observed_events.py:
  `fa5215cae667be41bb5cca961c45a6003ca6ee4c9eacb5c12118ca028e613c6f`.
- ~/2nd-brain/06-agents/leonard/tools/whatsapp_signal_intelligence.py:
  `92192a22a3fcc4fda7a74200320e49aefb65cb225f374a395bf6599dc788279d`.

Suíte integral Python do repo, Whisper/ffmpeg reais, navegador real, rede
WhatsApp e aceite real: **NÃO EXECUTADOS**. Verificador crítico do segundo repo
prescreve caminho vivo ~/.hermes, portanto NÃO EXECUTADO; teste sintético local
cobre o log. Revisão independente pendente. Linhas :m aumentam contagem de eventos,
mídia e protocolo; dashboards que contam linhas como mensagens devem filtrar
protocol. Não duplicam texto antigo.

## Reinício isolado: prova no workspace

Não foi atestado SHA/configuração do gateway vivo. adaptador aceita
extra.bridge_script em plugins/platforms/whatsapp/adapter.py:670, permitindo
bridge_labels.mjs sem outro adaptador. adapter.py:250 usa spawn_owned;
1043–1055 rotaciona só bearer HTTP, lança node com mesmo --session/porta,
registra PID/fingerprint e espera health. Não apaga credenciais WhatsApp.
502–541 exige prova HMAC antes do bearer/health; 876–915 espera health em duas
fases de 15 s. Poll em 1335; 1128–1150 classifica saída da filha como fatal
recuperável, inclusive SIGTERM quando pai não está encerrando. Código 78/passkey
não é recuperável (864–874).

gateway/run_adapters.py:411 enfileira antes de disconnect; 447 mantém pai vivo
mesmo sem outro adaptador quando há retry. 728–762 watcher, primeira espera 10 s,
ticks 10 s; 828–916 recria adaptador e reconecta. gateway/run.py:3059 backoff
30/60/120/240/300 s, teto 300, sem limite de tentativas recuperáveis.
Supervisão do watcher tem orçamento separado de cinco reinícios (run.py:3527),
depois camada lenta 300 s/seis tentativas (run_adapters.py:669). Ambiente quebrado,
watcher esgotado ou erro não recuperável não garantem relançamento.

Teste versionado tests/gateway/test_whatsapp_owned_bridge_restart.py:
GatewayRunner/WhatsAppAdapter reais, filha HTTP sintética sai via /exit, poll real
enfileira, um tick real relança novo PID. Pai mantém PID e stop não é chamado;
sentinela de sessão sintética e caminho ficam iguais. Somente preflight/deps,
reapers e efeitos alheios à prova são substituídos. Não existe sessão real.
Exit 0 exercitado; tratamento SIGTERM comprovado pela leitura acima.

## Leonard — janela 02:40, não executado pelo worker

1. Revisão independente; instalar SHAs aprovados com backup de código anterior,
   preservando wrapper/audio_recover operacional. Conferir que gateway carregado
   corresponde ao caminho acima, filha gerenciada e watcher saudável. Sem essa
   prova, **precisa reinício do gateway inteiro na janela das 02:40**.
2. Após conferir identidade por PID/PPID/porta (nunca substring de argv), comando
   exato zsh/bash para encerrar somente filha:

   ```sh
   bridge_pid=$(lsof -nP -t -iTCP:3000 -sTCP:LISTEN | sort -u)
   test -n "$bridge_pid" && test "$(printf '%s\n' "$bridge_pid" | wc -l | tr -d ' ')" = 1 || exit 1
   gateway_pid=$(ps -o ppid= -p "$bridge_pid" | tr -d ' ')
   test "$gateway_pid" = 45355 || exit 1
   test "$(ps -o comm= -p "$bridge_pid" | xargs basename)" = node || exit 1
   kill -TERM "$bridge_pid"
   ```

   45355 é a referência informada, não uma identidade permanente: se mudou,
   parar e verificar pai atual, sem substituir às cegas. Nunca pkill/killall,
   sinal ao pai ou grupo. Esperar detecção do poll/watch e novo PID na porta
   3000 com mesmo pai; health autenticado connected, sem QR/passkey. Usar cliente
   autorizado existente, sem imprimir bearer/exportar credenciais.
3. Sessão preservada: mesmo diretório configurado, pai vivo e nenhum novo
   pareamento; health connected. Não abrir credenciais nem comparar seus hashes
   ativos, pois Baileys pode atualizá-las normalmente.
4. Aceite só por metadados: PDF DM 3EB0024A203872AF92FA22, 22/12 09:01; áudio
   de 18/12 no grupo Gestão de Ativos. Selecionar IDs exatos sem dump do JSONL:
   uma linha :m, status saved, arquivo regular sem symlink, modo 0600, tamanho
   positivo e <= teto, MIME correto, isGroup false/true respectivamente, pasta
   0700. Áudio :t deve ter isGroup true; não imprimir body. Sem abrir conteúdo,
   transcrição ou mídia. Recibo do aceite só contagens/tipo/tamanho/status/modo/
   isGroup. PDF histórico sem mediaKey não é recuperável pelo ID: ausência de :m
   é esperada até reentrega completa autorizada. Mesmo limite para áudio antigo
   sem payload recuperável.
5. Reentrega autorizada: confirmar :m único e tamanho/mtime iguais, sem conteúdo.
   Falha de mídia deve registrar motivo genérico e deixar próxima mensagem seguir.

Rollback: restaurar somente código anterior do bridge/transcritor, preservar
sessão, JSONL e anexos (não apagar :m). Reiniciar só filha se relançamento foi
confirmado. Se não reconectar, exigir pareamento ou watcher falhar, parar
retentativas manuais e reiniciar gateway inteiro na janela acordada. Sem merge.

## Limitações

Rejeição de symlink não equivale a openat fixado contra troca concorrente por
processo do mesmo UID; diretório e ancestrais precisam ser confiáveis. Crash pode
deixar recibo vazio/temporário e impedir retry automático; duas pontes independentes
escrevendo mesmo JSONL não são suportadas. MIME valida metadado, não conteúdo.
Tipos fora da allowlist são recusados. Retenção não é automática. Mídia antiga
sem mediaKey não é recuperável a partir do audit. Logs novos/startup omitem PII;
não foi feita auditoria geral de logs históricos da aplicação.

## Desvio de isolamento no pre-commit

O commit inicial acionou lefthook: lint Python e check --only shims passaram,
mas scripts/hook-just executou scripts/run-in-hermes-env, que provisionou via
setup-hermes.sh --runtime-only sem HOME/HERMES_RUNTIME_DIR isolados. Essas
variáveis estavam ausentes. setup-hermes.sh:109 usa $HOME/.hermes/tools e a
saída informou instalação de dependências; portanto houve acesso de ferramentas
a esse store e não é possível afirmar ausência de escrita em ~/.hermes/tools
ou cache de ferramentas do usuário. Isso viola a fronteira solicitada, embora
não tenha envolvido sessão, mídia, JSONL, logs operacionais ou sinal a processo
real. O coordenador foi avisado imediatamente ao identificar o efeito. Nenhuma
inspeção ou tentativa de remoção do estado vivo foi feita. Próximos comandos
Git usam HOME/HERMES_HOME/HERMES_RUNTIME_DIR isolados; hooks não são repetidos
sem isolamento. Os testes funcionais foram executados com isolamento explícito.
