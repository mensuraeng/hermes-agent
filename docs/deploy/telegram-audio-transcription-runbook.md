# Telegram áudio: janela do Leonard

Somente Leonard executa, na janela autorizada pelo Alê. Nenhum comando deste
roteiro foi aplicado à instalação durante a preparação. Merge e saída de rascunho
cabem ao coordenador. Destino: commit aprovado de `deploy/telegram-audio-on-f00d0df`,
partindo de `f00d0df125db6873dd3fc11807d06f2e1e1cb2c2`, preservado em
`preservation/installed-f00d0df`. O PR original não é artefato de implantação.

Execute em Bash. Não use `set -x`; não publique bancos, configuração, credenciais,
identificadores, áudio, mensagens ou transcrições. Os backups são privados.

## 1. Parâmetros e pré-checagem

`TARGET` é o SHA completo aprovado após o merge deste porte, nunca um branch.
`CANDIDATE` é checkout separado desse SHA, com ambiente PM próprio; `PYTHON` aponta
para seu interpretador. Leonard declara `PROFILE_HOMES` com TODOS os perfis
servidos e `SERVICES` com os seletores oficiais de cada gateway: use `default`
para o serviço sem seletor, ou o nome do perfil para serviço dedicado. Não inventarie
perfis lendo mensagens. Não copie configuração para os artefatos de conferência.

```bash
set -euo pipefail
umask 077
export COPYFILE_DISABLE=1
INSTALL=/usr/local/lib/hermes-agent
BASE=f00d0df125db6873dd3fc11807d06f2e1e1cb2c2
: "${TARGET:?SHA completo aprovado}"
: "${CANDIDATE:?checkout separado do TARGET}"
: "${PYTHON:?interpretador PM do candidato}"
: "${BACKUP_ROOT:?armazenamento privado fora dos perfis}"
[ "${#PROFILE_HOMES[@]}" -gt 0 ]
[ "${#SERVICES[@]}" -gt 0 ]
LEDGERS=()
for home in "${PROFILE_HOMES[@]}"; do LEDGERS+=("$home/state.db"); done
[ "${#TARGET}" = 40 ]
[ "$(git -C "$INSTALL" rev-parse HEAD)" = "$BASE" ]
[ "$(git -C "$CANDIDATE" rev-parse HEAD)" = "$TARGET" ]
[ -z "$(git -C "$INSTALL" status --porcelain)" ]
[ -z "$(git -C "$CANDIDATE" status --porcelain)" ]
git -C "$INSTALL" branch --show-current
git -C "$CANDIDATE" merge-base --is-ancestor "$BASE" "$TARGET"
git -C "$CANDIDATE" diff --stat "$BASE" "$TARGET"
hermes gateway list
hermes gateway status
hermes gateway service-status --json
df -Pk "$INSTALL" "$BACKUP_ROOT" "${PROFILE_HOMES[@]}"
du -sk "${PROFILE_HOMES[@]}"
command -v hermes
command -v ffprobe
ffprobe -version
(cd "$CANDIDATE"; "$PYTHON" -c 'import gateway.run, speech.transcription.audio; print("STT imports OK")')
```

Conferir executável, serviço gerenciador, seletores, todos os escritores e perfis,
árvores limpas, ancestry e delta revisado. Exigir espaço livre para três cópias do
estado mais a instalação. Conferir localmente o provedor STT selecionado e sua
credencial/modelo disponível, sem imprimir valores. Imports e `ffprobe` não
comprovam acesso ao provedor; a etapa 6 faz essa conferência. Abortar por qualquer
inconsistência, dependência ausente, espaço insuficiente ou alteração no lock de
dependências: este porte não altera `pyproject.toml`, `uv.lock` nem `pm/lock.json`.

## 2. Espera, parada e segunda conferência a frio

`f00d0df` não reconhece marcador de manutenção. Não há barreira parcial prometida
por este roteiro: enquanto estiver ativo, pode receber novas admissões. A barreira
efetiva é parar TODOS os gateways/escritores pelo comando oficial e confirmar
que permanecem parados. `hermes pause` e o drain global não servem para esvaziar a
fila mantendo claims normais. Não desligue transporte necessário a uma conclusão.

As funções abaixo usam exatamente os seletores do inventário. Para execução sem
serviço gerenciador, o reinício usa `hermes gateway restart --detach` (ou com
`-p`), somente se esse for o modo inventariado; ajuste a função antes da janela.

```bash
gateway_stop_all() {
  for service in "${SERVICES[@]}"; do
    if [ "$service" = default ]; then hermes gateway stop;
    else hermes -p "$service" gateway stop; fi
  done
}
gateway_start_all() {
  for service in "${SERVICES[@]}"; do
    if [ "$service" = default ]; then hermes gateway restart;
    else hermes -p "$service" gateway restart; fi
  done
}
gateway_status_all() {
  for service in "${SERVICES[@]}"; do
    if [ "$service" = default ]; then hermes gateway status;
    else hermes -p "$service" gateway status; fi
  done
}
ledger_clear() {
  "$PYTHON" "$CANDIDATE/scripts/telegram_audio_rollback_check.py" "${LEDGERS[@]}"
}
wait_clear() {
  local deadline=$((SECONDS + 900)) rc
  while true; do
    if ledger_clear; then return 0; else rc=$?; fi
    [ "$rc" = 1 ] || return 2
    [ "$SECONDS" -lt "$deadline" ] || return 1
    sleep 5
  done
}
if ! wait_clear; then
  printf '%s\n' 'ABORTAR: limite de 900 s ou erro; código instalado inalterado.'
  exit 1
fi
gateway_stop_all
gateway_status_all
```

Conferir serviço efetivamente parado, nenhum processo escritor, nenhuma tarefa ou
fila em memória e nenhum outro CLI/TUI, cron, API ou gateway escrevendo nesses
perfis. Status agregado ou ausência momentânea de tráfego não bastam. Não usar
`--force`, matar processos, cancelar/adulterar admissões para obter zero, nem
interromper uma parada em curso. Se algum escritor sobreviver, abortar sem
atualizar e restabelecer apenas a configuração de serviços original.

Com parada confirmada, executar a segunda conferência:

```bash
if ! ledger_clear; then
  [ "$(git -C "$INSTALL" rev-parse HEAD)" = "$BASE" ]
  gateway_start_all
  gateway_status_all
  printf '%s\n' 'ABORTAR: pendência a frio; f00d0df retomado sem atualização.'
  exit 1
fi
```

Qualquer `queued`, `started`, `unknown`, `steering`, schema desconhecido ou erro de
leitura exige esse aborto. O checker mostra apenas contagens e não altera o banco.
Só avançar com zero em TODOS os bancos e escritores ainda parados.

## 3. Backup datado e SHA256

```bash
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
BACKUP="$BACKUP_ROOT/telegram-stt-$STAMP"
mkdir -m 700 "$BACKUP"
printf '%s\n' "$BASE" > "$BACKUP/baseline-commit"
for i in "${!PROFILE_HOMES[@]}"; do
  home=${PROFILE_HOMES[$i]}
  parts=(state.db)
  for part in state.db-wal state.db-shm cache/documents document_cache; do
    if [ -e "$home/$part" ]; then parts+=("$part"); fi
  done
  tar -cpf "$BACKUP/profile-$i.tar" -C "$home" "${parts[@]}"
done
(cd "$BACKUP"; shasum -a 256 baseline-commit profile-*.tar > SHA256SUMS; shasum -a 256 -c SHA256SUMS)
ledger_clear
```

Conferir todos os hashes `OK`, bancos e mídia retida presentes e zero novamente.
Guardar associação índice→perfil privadamente e manter o mesmo array na restauração.
Abortar por erro, falta de perfil ou escrita concorrente; nunca copiar banco vivo
ignorando WAL, nem sobrescrever backup. Estes arquivos não vão para Git ou relatório.

## 4. Atualização exata

```bash
git -C "$INSTALL" fetch https://github.com/mensuraeng/hermes-agent.git "$TARGET"
git -C "$INSTALL" cat-file -e "$TARGET^{commit}"
[ "$(git -C "$INSTALL" rev-parse HEAD)" = "$BASE" ]
[ -z "$(git -C "$INSTALL" status --porcelain)" ]
ledger_clear
git -C "$INSTALL" checkout --detach "$TARGET"
[ "$(git -C "$INSTALL" rev-parse HEAD)" = "$TARGET" ]
```

Conferir os escritores ainda parados, commit exato e nenhuma mudança no ambiente
PM. Abortar por qualquer erro; não usar `hermes update` para seguir branch flutuante.

## 5. Reinício oficial e conferência

```bash
gateway_start_all
gateway_status_all
hermes gateway service-status --json
[ "$(git -C "$INSTALL" rev-parse HEAD)" = "$TARGET" ]
ledger_clear
```

Conferir uma instância por serviço, perfis corretos, saúde dos adaptadores e ausência
de reinício inesperado. Em timeout, saída 75 ou falha, abortar promoção e diagnosticar;
não insistir com força. Não há marcador de manutenção neste porte para remover.
O gateway ativo volta a aceitar tráfego: esta exposição determina a restrição de
rollback abaixo. Leonard coordena a janela para usar apenas entradas de controle;
isso é organização operacional, não uma barreira técnica de produtores.

## 6. Conferência funcional

No cliente Telegram do operador, enviar manualmente um arquivo `AUDIO` curto e um
`DOCUMENT` com MIME `audio/*`, e gravar uma mensagem `VOICE`. Não existe comando
Hermes para gerar esse upload real. Conferir transcrição correta e resposta única,
sem efeito operacional real. Enviar arquivo de 901 segundos: recusa limpa por
exceder 15 minutos, anexo preservado e próximo turno funcionando. Arquivo de duração
ilegível também deve ter recusa limpa. O teto de 15 minutos é para arquivos;
`VOICE` mantém sua política anterior.

Para um perfil de controle declarado em `PROFILE`, guardar privadamente os valores
anteriores e executar:

```bash
hermes -p "$PROFILE" config set stt.transcribe_audio_files false
hermes -p "$PROFILE" gateway restart
```

Reenviar arquivo curto: anexo sem STT; `VOICE` continua transcrito. Restaurar a chave
com `hermes -p "$PROFILE" config set stt.transcribe_audio_files true`, ou
`hermes -p "$PROFILE" config unset stt.transcribe_audio_files` se antes ausente;
reiniciar pelo mesmo comando. Para desligar toda transcrição:

```bash
hermes -p "$PROFILE" config set stt.enabled false
hermes -p "$PROFILE" gateway restart
```

Conferir arquivo e `VOICE` sem STT. Restaurar exatamente a configuração anterior
com `config set` ou `config unset`, e reiniciar. Para perfil default sem seletor,
omitir `-p "$PROFILE"` em todos esses comandos. Abortar promoção por falha,
duplicação ou opt-out ineficaz. Concluir entradas de controle e executar `ledger_clear`.
Registrar só booleanos e contagens, sem conteúdo.

## 7. Rollback para f00d0df

Envelopes novos com `media_message_types` podem misturar arquivo e `VOICE`.
Nunca fazer checkout antigo com pendências novas, remover origens, forçar estados
terminais ou entregar um snapshot novo ao leitor antigo. Primeiro manter o candidato
ativo e executar `wait_clear` (900 s), `gateway_stop_all`, conferir parada completa
e `ledger_clear` a frio. Se não zerar, abortar rollback e manter/reabrir o candidato;
pode desligar STT como mitigação, pelo comando da etapa 6. Sem barreira técnica,
nova admissão entre zero e parada é possível: a conferência a frio é obrigatória.

Antes de restaurar, preservar snapshot frio do candidato em outro diretório datado,
com a receita de arquivos e hashes da etapa 3, sem sobrescrever `BACKUP`. Ele só
pode ser inspecionado com o candidato; não o reexecute em paralelo à instalação.
**Abortar restauração automática se houve trabalho real ou efeitos externos desde
o backup:** restaurar baseline descarta histórico novo e pode repetir efeitos.
É necessária reconciliação específica nesse caso; não há rollback automático seguro.

Somente com serviços parados, zero a frio, backup validado, associação original de
perfis e apenas atividade de controle sem efeitos externos, executar:

```bash
(cd "$BACKUP"; shasum -a 256 -c SHA256SUMS)
[ "$(cat "$BACKUP/baseline-commit")" = "$BASE" ]
ledger_clear
for i in "${!PROFILE_HOMES[@]}"; do
  home=${PROFILE_HOMES[$i]}
  rm -f "$home/state.db" "$home/state.db-wal" "$home/state.db-shm"
  rm -rf "$home/cache/documents" "$home/document_cache"
  tar -xpf "$BACKUP/profile-$i.tar" -C "$home"
  "$PYTHON" -c 'import hashlib,pathlib,sys,tarfile; t=tarfile.open(sys.argv[1]); root=pathlib.Path(sys.argv[2]); assert all(hashlib.sha256(t.extractfile(m).read()).digest() == hashlib.sha256((root/m.name).read_bytes()).digest() for m in t.getmembers() if m.isfile()); print("restored SHA256 OK")' "$BACKUP/profile-$i.tar" "$home"
done
ledger_clear
git -C "$INSTALL" checkout --detach "$BASE"
[ "$(git -C "$INSTALL" rev-parse HEAD)" = "$BASE" ]
gateway_start_all
gateway_status_all
```

Conferir SHA256 de cada arquivo, zero, commit exato e saúde. Por erro parcial, manter
serviço parado e não iniciar leitor antigo sobre restauração incompleta. Não há
marcador de manutenção criado por este roteiro: nenhuma barreira pode ficar ligada
após restauração ou reinício. A evidência isolada está em
`evidence/telegram-audio-rollback.md`; não comprova STT ou topologia de produção.

## Riscos e pendências

- Suíte completa no SHA final e revisão independente ainda são gates do coordenador.
- A primeira janela depende da parada oficial e da conferência a frio; fluxo
  contínuo pode impedir zero e exigir aborto sem alteração de código.
- Uma barreira transacional por banco, desligada por padrão, seria proposta para
  janelas futuras. Foi retirada deste porte porque `f00d0df` não a reconhece e ela
  não protege a primeira janela. Não há implementação nem marcador neste branch.
- O acesso ao provedor, áudio real e comportamento do serviço só serão conferidos
  pelo Leonard na janela; nenhuma execução de produção ocorreu nesta preparação.
