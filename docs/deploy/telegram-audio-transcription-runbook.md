# Telegram audio STT — janela do Leonard

Somente Leonard executa este roteiro na janela autorizada pelo Alê. Este PR não foi
implantado. Merge e saída de rascunho pertencem ao coordenador. Execute em Bash com
`set -euo pipefail` e `umask 077`. Não use `set -x`, não publique logs, bancos,
configuração, identificadores, mensagens ou transcrições. Backups abaixo contêm
estado privado e ficam exclusivamente no armazenamento protegido do operador.

## Parâmetros e bloqueios antes da janela

Preencha valores reais; os testes de caminhos abaixo devem passar. `MERGE` é o SHA
completo aprovado **depois** do merge, nunca o nome de um branch. `CANDIDATE` é um
checkout separado desse mesmo SHA, com ambiente Hermes provisionado pelo PM.
`PYTHON` é seu interpretador PM. `LEDGERS` deve incluir TODOS os perfis servidos,
inclusive os sem tráfego Telegram. Não copie `.env` nem configuração para evidência.

```bash
set -euo pipefail
umask 077
export COPYFILE_DISABLE=1
INSTALL=/usr/local/lib/hermes-agent
: "${MERGE:?SHA completo do merge aprovado}"
: "${CANDIDATE:?checkout separado validado}"
: "${PYTHON:?Python provisionado pelo PM}"
: "${BACKUP_ROOT:?diretorio privado de backup fora dos perfis}"
# Declarar explicitamente, sem descobrir perfis a partir de mensagens:
# PROFILE_HOMES=(/caminho/perfil-default /caminho/perfil-adicional)
test "${#PROFILE_HOMES[@]}" -gt 0
LEDGERS=()
for home in "${PROFILE_HOMES[@]}"; do LEDGERS+=("$home/state.db"); done
test "${#MERGE}" = 40
test "$(git -C "$CANDIDATE" rev-parse HEAD)" = "$MERGE"
test -z "$(git -C "$CANDIDATE" status --porcelain)"
```

**Bloqueio de topologia:** Hermes não fornece um comando universal que bloqueie
todos os produtores e continue executando as admissões já enfileiradas. Leonard
deve fornecer três executáveis locais revisados para sua topologia:
`FENCE_ON`, `FENCE_CHECK`, `FENCE_OFF`. Eles abrangem Telegram e demais ingressos,
CLI/TUI, cron/kanban e produtores externos de todos os perfis; `FENCE_CHECK` sai
zero somente enquanto o bloqueio continua efetivo. Eles não podem interromper
as tarefas já admitidas. Os comandos exatos de uso são:

```bash
: "${FENCE_ON:?executavel local para bloquear produtores}"
: "${FENCE_CHECK:?executavel local para verificar bloqueio}"
: "${FENCE_OFF:?executavel local para liberar produtores}"
test -x "$FENCE_ON"; test -x "$FENCE_CHECK"; test -x "$FENCE_OFF"
"$FENCE_ON"
"$FENCE_CHECK"
```

Aborte antes de qualquer alteração se esses executáveis não estiverem definidos,
revisados e verificados. `hermes pause` e o marcador global de drain **não**
substituem esse bloqueio: também podem estacionar trabalho pendente. Não invente
comandos de firewall nem pare transporte necessário à conclusão em andamento.

## 1. Pré-checagem (somente leitura)

```bash
PREVIOUS=$(git -C "$INSTALL" rev-parse HEAD)
git -C "$INSTALL" branch --show-current
git -C "$INSTALL" rev-parse HEAD
test -z "$(git -C "$INSTALL" status --porcelain)"
git -C "$CANDIDATE" merge-base --is-ancestor "$PREVIOUS" "$MERGE"
git -C "$CANDIDATE" diff --stat "$PREVIOUS" "$MERGE"
hermes gateway list
hermes gateway status
hermes gateway service-status --json
df -Pk "$INSTALL" "$BACKUP_ROOT" "${PROFILE_HOMES[@]}"
du -sk "${PROFILE_HOMES[@]}"
command -v ffprobe
ffprobe -version
"$PYTHON" -c 'import gateway.run, speech.transcription.audio; print("STT imports OK")'
```

Conferir que o executável `hermes` pertence à instalação esperada, todos os perfis
estão inventariados, serviço e método de partida são conhecidos e há espaço livre
para pelo menos três cópias do estado de todos os perfis mais a instalação.
Leonard confere localmente o provedor STT selecionado e sua credencial/modelo
disponível, sem imprimir valores; o teste funcional da etapa 6 confirma acesso ao
provedor. Import e `ffprobe` sozinhos não comprovam acesso ao STT.
Abortar por árvore suja, divergência, falta de dependência/espaço, serviço
desconhecido ou delta instalado→merge sem revisão. Em 17/12/2026, a leitura git
encontrou instalação detached em `f00d0df125db6873dd3fc11807d06f2e1e1cb2c2`;
revalidar, nunca assumir que continua igual.

**Bloqueio confirmado na preparação:** esse commit instalado não é ancestral do
candidato `471fbb5b1e711b0cb852be0f5d271109ff1467c9`: existem 22 commits exclusivos
do instalado e 8.500 exclusivos do candidato. Portanto a pré-checagem de ancestry
atualmente aborta. Este roteiro não autoriza substituir essa instalação divergente.
Antes da janela, o coordenador precisa preparar/revisar uma estratégia que preserve
as alterações instaladas e repetir a validação no artefato resultante. Aprovação
do PR contra sua base não aprova esse delta completo de implantação.

## 2. Backup consistente e verificável

Primeiro bloquear produtores. Com a versão instalada, concluir todo trabalho
antigo normalmente; se não zerar em 900 segundos, abortar a janela. Use o checker
do checkout candidato para listar apenas contagens e esperar (saída 1 é pendência,
2 é erro e exige abortar):

```bash
deadline=$((SECONDS + 900))
while true; do
  "$FENCE_CHECK"
  if "$PYTHON" "$CANDIDATE/scripts/telegram_audio_rollback_check.py" "${LEDGERS[@]}"; then break; else rc=$?; fi
  test "$rc" = 1
  test "$SECONDS" -lt "$deadline"
  sleep 5
done
hermes gateway stop
hermes gateway status
```

Para serviço dedicado a perfil, usar o mesmo seletor oficial `hermes -p NOME
gateway stop` em cada serviço inventariado. Confirmar todos os escritores parados
e nenhuma tarefa/fila em memória ativa; status agregado zero não prova isso.
Aborte se algum escritor sobreviver. Não use `--force`, mate processos ou altere
linhas de admissão para conseguir zero. Não interrompa um stop ainda em curso.

Com todos os escritores parados, o backup frio abaixo inclui banco, WAL/SHM se
existirem e os dois locais possíveis de mídia retida (canônico e legado). Não é
permitido copiar banco vivo ignorando WAL. O código é guardado por SHA, não pelo
arquivo de configuração. Nunca sobrescreva um backup anterior.

```bash
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
BACKUP="$BACKUP_ROOT/telegram-stt-$STAMP"
mkdir -m 700 "$BACKUP"
printf '%s\n' "$PREVIOUS" > "$BACKUP/previous-commit"
for i in "${!PROFILE_HOMES[@]}"; do
  home=${PROFILE_HOMES[$i]}
  parts=(state.db)
  for part in state.db-wal state.db-shm cache/documents document_cache; do
    if test -e "$home/$part"; then parts+=("$part"); fi
  done
  tar -cpf "$BACKUP/profile-$i.tar" -C "$home" "${parts[@]}"
done
(cd "$BACKUP"; shasum -a 256 previous-commit profile-*.tar > SHA256SUMS; shasum -a 256 -c SHA256SUMS)
"$PYTHON" "$CANDIDATE/scripts/telegram_audio_rollback_check.py" "${LEDGERS[@]}"
```

Conferir todos os hashes `OK`, contagem zero e inventário de perfis. Guardar a
associação índice→perfil apenas na sessão privada do operador; a restauração usa
exatamente o mesmo array. Abortar se faltar banco, arquivo retido ou perfil.

## 3. Drenagem com o candidato

A etapa 2 exige baseline sem pendências, para permitir restaurá-lo sem repetir
efeitos. Para recuperação de uma instalação que **já está no candidato**, manter
essa versão para processar pendências: repetir o loop de 900 segundos da etapa 2
com todos os ledgers e o bloqueio de produtores ativo. O checker lista contagens
de `queued`, `started`, `unknown` e `steering` sem revelar conteúdo.

Não iniciar um segundo gateway apontando aos mesmos bancos. Não executar envelopes
com um leitor antigo e não remover `media_message_types`. Se `started`, `unknown`
ou steering não se resolverem pelo ciclo normal e reconciliação operacional,
abortar e manter o candidato; optar por desligar STT é uma mitigação separada.
Backup de pendências antes dessa drenagem só pode ser recuperado com o candidato,
incluindo mídia retida, nunca sobre a instalação antiga. Não reproduzir esse
backup em paralelo ao estado que já concluiu as mesmas admissões.

## 4. Atualização para o commit exato do merge

Somente após serviço parado, baseline claro e backup verificado:

```bash
"$FENCE_CHECK"
git -C "$INSTALL" fetch https://github.com/mensuraeng/hermes-agent.git "$MERGE"
git -C "$INSTALL" cat-file -e "$MERGE^{commit}"
test "$(git -C "$INSTALL" rev-parse HEAD)" = "$PREVIOUS"
test -z "$(git -C "$INSTALL" status --porcelain)"
git -C "$INSTALL" checkout --detach "$MERGE"
test "$(git -C "$INSTALL" rev-parse HEAD)" = "$MERGE"
```

Abortar em qualquer erro; não usar `hermes update` para seguir branch flutuante.
Se o delta completo exigir alteração de dependências/PM ou migração não coberta
pela revisão, abortar e preparar procedimento específico antes da janela.

## 5. Reinício oficial

```bash
hermes gateway restart
hermes gateway status
hermes gateway service-status --json
"$FENCE_CHECK"
```

Usar `hermes -p NOME gateway restart` para cada serviço por perfil identificado.
Para instalação sem gerenciador de serviço, usar o modo oficial
`hermes gateway restart --detach`, somente se esse era o modo previamente
inventariado. Conferir uma única instância por perfil, commit correto e saúde dos
adaptadores. Em erro, timeout ou exit 75 (ocupado), manter bloqueio e diagnosticar;
não insistir com força. Nenhum desses comandos foi executado na preparação do PR.

## 6. Verificação funcional controlada

Manter produtores reais bloqueados; permitir exclusivamente o canal de teste
sintético autorizado pelo operador. Antes de reabrir tráfego:

```bash
git -C "$INSTALL" rev-parse HEAD
"$PYTHON" "$CANDIDATE/scripts/telegram_audio_rollback_check.py" "${LEDGERS[@]}"
hermes gateway status
```

No cliente Telegram do operador (ação manual, não existe CLI Hermes que gere um
upload Telegram real): enviar um arquivo AUDIO curto e um DOCUMENT `audio/*`
curto, depois gravar uma mensagem VOICE. Conferir transcrição correta, uma única
resposta por entrada e ausência de efeito operacional real. Enviar arquivo de
901 segundos: deve permanecer anexo com recusa clara de STT por exceder 15 minutos,
sem travar o próximo turno. O limite é de arquivos; VOICE conserva a política
anterior. Testar também arquivo com duração ilegível: recusa limpa.

Para cada perfil de teste, guardar privadamente o valor anterior da chave antes
de alterá-la (se ausente, restaurar com `config unset`):

```bash
hermes -p "$PROFILE" config set stt.transcribe_audio_files false
hermes -p "$PROFILE" gateway restart
```

Reenviar arquivo curto: deve chegar como anexo sem STT; VOICE continua transcrito.
Restaurar o valor anterior com `hermes -p "$PROFILE" config set
stt.transcribe_audio_files true` ou `hermes -p "$PROFILE" config unset
stt.transcribe_audio_files`, conforme o valor anterior; reiniciar esse serviço.
Para desligar toda STT, o comando é `hermes -p "$PROFILE" config set stt.enabled
false`, seguido do mesmo restart; arquivo e VOICE devem ficar sem STT. Restaurar
também essa chave exatamente ao valor anterior e reiniciar.

Abortar promoção por qualquer falha, duplicação, ausência de recusa ou opt-out
ineficaz. Registrar só resultados booleanos/contagens, nunca áudio ou texto.
Concluir todas as admissões de teste e conferir zero antes da liberação:

```bash
"$PYTHON" "$CANDIDATE/scripts/telegram_audio_rollback_check.py" "${LEDGERS[@]}"
"$FENCE_OFF"
```

## 7. Rollback sem envelopes mistos no leitor antigo

Voltar ao código anterior **não** torna envelopes novos compatíveis. Primeiro
bloquear produtores e drenar no candidato pela etapa 3; se não zerar em 900 s,
abortar rollback e manter candidato (pode desligar STT). Confirmar tarefas e filas
em memória concluídas; parar todos os escritores pelo comando oficial da etapa 2.
Guardar snapshot frio do estado candidato em outro diretório datado, usando a
receita da etapa 2 sem sobrescrever `BACKUP`, para inspeção somente pelo candidato.

O procedimento de restauração abaixo só é permitido se desde o baseline não
houve trabalho real nem efeitos externos não reconciliados: restaurar baseline
descarta histórico novo, e baseline pendente poderia repetir efeitos. Se tráfego
real já foi liberado, **abortar restauração automática** e manter candidato até
planejar reconciliação; nunca apagar, reescrever origens ou forçar estados.
O snapshot candidato preservado não pode ser aberto/reexecutado pelo leitor
antigo, mesmo que seus envelopes sejam terminais.

Com a associação de perfis original, baseline claro, backup verificado e escritores
parados, Leonard executa:

```bash
"$FENCE_CHECK"
(cd "$BACKUP"; shasum -a 256 -c SHA256SUMS)
test "$(cat "$BACKUP/previous-commit")" = "$PREVIOUS"
"$PYTHON" "$CANDIDATE/scripts/telegram_audio_rollback_check.py" "${LEDGERS[@]}"
for i in "${!PROFILE_HOMES[@]}"; do
  home=${PROFILE_HOMES[$i]}
  # Snapshot candidato já preservado e verificado; remover também sidecars novos.
  rm -f "$home/state.db" "$home/state.db-wal" "$home/state.db-shm"
  rm -rf "$home/cache/documents" "$home/document_cache"
  tar -xpf "$BACKUP/profile-$i.tar" -C "$home"
  "$PYTHON" -c 'import hashlib,pathlib,sys,tarfile; t=tarfile.open(sys.argv[1]); root=pathlib.Path(sys.argv[2]); assert all(hashlib.sha256(t.extractfile(m).read()).digest() == hashlib.sha256((root/m.name).read_bytes()).digest() for m in t.getmembers() if m.isfile()); print("restored SHA256 OK")' "$BACKUP/profile-$i.tar" "$home"
done
"$PYTHON" "$CANDIDATE/scripts/telegram_audio_rollback_check.py" "${LEDGERS[@]}"
git -C "$INSTALL" checkout --detach "$PREVIOUS"
test "$(git -C "$INSTALL" rev-parse HEAD)" = "$PREVIOUS"
hermes gateway restart
hermes gateway status
```

Conferir comparação SHA256 sem diferenças, ledger claro, SHA anterior e saúde.
Em qualquer erro, manter produtores bloqueados e serviço parado; não iniciar
versão antiga sobre restauração parcial. Reabrir com `"$FENCE_OFF"` somente após
smoke da versão antiga. A prova isolada acompanha este roteiro em
`evidence/telegram-audio-rollback.md`; ela não comprova topologia ou STT de produção.
