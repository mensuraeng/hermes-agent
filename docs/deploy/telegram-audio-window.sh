#!/usr/bin/env bash
# Only Leonard runs this script in the authorized window.
set -euo pipefail
umask 077
export COPYFILE_DISABLE=1
STAGE=${1:?etapa obrigatória}
CONFIG=${2:?arquivo privado de parâmetros Bash obrigatório}
source "$CONFIG"
: "${INSTALL:?árvore instalada obrigatória}"
: "${TARGET:?SHA completo aprovado obrigatório}"
: "${CANDIDATE:?checkout isolado do TARGET obrigatório}"
: "${PYTHON:?interpretador PM do candidato obrigatório}"
: "${BACKUP_ROOT:?diretório privado obrigatório}"
BASE=f00d0df125db6873dd3fc11807d06f2e1e1cb2c2
[ "${#TARGET}" = 40 ]
[ "${#PROFILE_HOMES[@]}" -gt 0 ]
[ "${#SERVICES[@]}" -gt 0 ]
LEDGERS=()
for home in "${PROFILE_HOMES[@]}"; do LEDGERS+=("$home/state.db"); done
HERMES_BIN=$(command -v hermes) || {
  echo "ABORTAR: executável hermes não encontrado no PATH" >&2
  exit 1
}
"$PYTHON" - "$INSTALL" "$HERMES_BIN" <<'PY'
from pathlib import Path
import sys
root, executable = (Path(value).resolve(strict=True) for value in sys.argv[1:])
if not executable.is_relative_to(root):
    raise SystemExit("ABORTAR: hermes do PATH pertence a outra árvore")
PY
[ "$(git -C "$CANDIDATE" rev-parse HEAD)" = "$TARGET" ]
[ -z "$(git -C "$CANDIDATE" status --porcelain)" ]

gateway() {
  local service=$1; shift
  if [ "$service" = default ]; then hermes gateway "$@";
  else hermes -p "$service" gateway "$@"; fi
}
gateway_start_all() {
  local service failed=0
  for service in "${SERVICES[@]}"; do gateway "$service" start || failed=1; done
  return "$failed"
}
gateway_status_all() {
  local service
  for service in "${SERVICES[@]}"; do gateway "$service" status --deep || return 1; done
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
confirm_cold() {
  local answer
  gateway_status_all || return 1
  printf '%s\n' 'Confirme TODOS os serviços/escritores parados, sem trabalho em memória.'
  read -r -p 'Digite FRIO somente após conferir: ' answer || return 1
  [ "$answer" = FRIO ] || return 1
  ledger_clear
}
stop_for_window() {
  local service answer
  wait_clear || { printf '%s\n' 'ABORTAR: 900 s ou erro; código inalterado.'; return 1; }
  # A partial stop must restore the original services, including on interruption.
  trap 'gateway_start_all; exit 1' INT TERM
  for service in "${SERVICES[@]}"; do
    printf '%s\n' 'Se stop perguntar y/N, responda N: abortar e aguardar; nunca y.'
    if ! gateway "$service" stop; then
      gateway_start_all
      return 1
    fi
  done
  if ! confirm_cold; then
    gateway_start_all
    printf '%s\n' 'ABORTAR: parada ou zero a frio não confirmado; código inalterado.'
    return 1
  fi
  trap - INT TERM
}
snapshot() {
  local destination=$1 commit=$2 i home part
  mkdir -m 700 "$destination"
  printf '%s\n' "$commit" > "$destination/baseline-commit"
  for i in "${!PROFILE_HOMES[@]}"; do
    home=${PROFILE_HOMES[$i]}
    parts=(state.db)
    for part in state.db-wal state.db-shm cache/documents document_cache; do
      if [ -e "$home/$part" ]; then parts+=("$part"); fi
    done
    tar -cpf "$destination/profile-$i.tar" -C "$home" "${parts[@]}"
  done
  (cd "$destination"; shasum -a 256 baseline-commit profile-*.tar > SHA256SUMS; shasum -a 256 -c SHA256SUMS)
  printf '%s\n' "Snapshot privado: $destination"
}
clean_install() {
  [ -z "$(git -C "$INSTALL" status --porcelain)" ]
}
recover_state() {
  : "${BACKUP:?backup baseline obrigatório}"
  : "${RECOVERY_APPROVED:?ordem específica de recuperação obrigatória}"
  [ "$RECOVERY_APPROVED" = SIM ]
  [ "$(git -C "$INSTALL" rev-parse HEAD)" = "$TARGET" ]
  confirm_cold
  (cd "$BACKUP"; shasum -a 256 -c SHA256SUMS)
  [ "$(cat "$BACKUP/baseline-commit")" = "$BASE" ]
  snapshot "$BACKUP_ROOT/candidate-recovery-$(date -u +%Y%m%dT%H%M%SZ)" "$TARGET"
  local i home part quarantine stamp
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  for i in "${!PROFILE_HOMES[@]}"; do
    home=${PROFILE_HOMES[$i]}
    quarantine="$home/.telegram-stt-quarantine-$stamp"
    mkdir -m 700 "$quarantine"
    for part in state.db state.db-wal state.db-shm cache/documents document_cache; do
      if [ -e "$home/$part" ]; then
        mkdir -p "$quarantine/$(dirname "$part")"
        mv "$home/$part" "$quarantine/$part"
      fi
    done
    tar -xpf "$BACKUP/profile-$i.tar" -C "$home"
    "$PYTHON" - "$BACKUP/profile-$i.tar" "$home" <<'PY'
import hashlib
from pathlib import Path
import sys
import tarfile
with tarfile.open(sys.argv[1]) as archive:
    for member in archive.getmembers():
        if member.isfile():
            assert hashlib.sha256(archive.extractfile(member).read()).digest() == hashlib.sha256(
                (Path(sys.argv[2]) / member.name).read_bytes()).digest()
print("restored SHA256 OK")
PY
  done
  ledger_clear
  printf '%s\n' 'Estado recuperado; manter parado até revisão e etapa rollback autorizada.'
}
case "$STAGE" in
  precheck)
    [ "$(git -C "$INSTALL" rev-parse HEAD)" = "$BASE" ]
    clean_install
    git -C "$CANDIDATE" merge-base --is-ancestor "$BASE" "$TARGET"
    git -C "$CANDIDATE" diff --stat "$BASE" "$TARGET"
    hermes gateway list
    gateway_status_all
    df -Pk "$INSTALL" "$BACKUP_ROOT" "${PROFILE_HOMES[@]}"
    du -sk "${PROFILE_HOMES[@]}"
    command -v ffprobe
    ffprobe -version
    (cd "$CANDIDATE"; "$PYTHON" -c 'import gateway.run, speech.transcription.audio; print("STT imports OK")')
    ;;
  drain-stop) stop_for_window ;;
  start) gateway_start_all; gateway_status_all ;;
  backup)
    [ "$(git -C "$INSTALL" rev-parse HEAD)" = "$BASE" ]
    confirm_cold
    snapshot "$BACKUP_ROOT/telegram-stt-$(date -u +%Y%m%dT%H%M%SZ)" "$BASE"
    ledger_clear
    ;;
  update)
    : "${BACKUP:?backup baseline obrigatório}"
    [ "$(git -C "$INSTALL" rev-parse HEAD)" = "$BASE" ]
    (cd "$BACKUP"; shasum -a 256 -c SHA256SUMS)
    [ "$(cat "$BACKUP/baseline-commit")" = "$BASE" ]
    clean_install
    confirm_cold
    git -C "$INSTALL" fetch https://github.com/mensuraeng/hermes-agent.git "$TARGET"
    git -C "$INSTALL" cat-file -e "$TARGET^{commit}"
    git -C "$INSTALL" checkout --detach "$TARGET"
    [ "$(git -C "$INSTALL" rev-parse HEAD)" = "$TARGET" ]
    ;;
  rollback)
    [ "$(git -C "$INSTALL" rev-parse HEAD)" = "$TARGET" ]
    clean_install
    stop_for_window
    snapshot "$BACKUP_ROOT/candidate-rollback-$(date -u +%Y%m%dT%H%M%SZ)" "$(git -C "$INSTALL" rev-parse HEAD)"
    ledger_clear
    git -C "$INSTALL" checkout --detach "$BASE"
    [ "$(git -C "$INSTALL" rev-parse HEAD)" = "$BASE" ]
    gateway_start_all
    gateway_status_all
    ;;
  recover-state) recover_state ;;
  *) printf '%s\n' 'Etapa desconhecida'; exit 2 ;;
esac
