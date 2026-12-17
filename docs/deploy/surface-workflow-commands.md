# Conferência integral no Surface

Responsável: coordenador e worker próprio no Surface. Não executada no Mac.
Usar Linux/WSL com suporte aos recursos exigidos pelos workflows. Registrar SHA
exato do novo PR, sistema, ferramentas, extras, contagens, falhas e skips; comparar
falhas com `preservation/installed-f00d0df` em checkout isolado se necessário.
Não usar o head ou os workflows do PR original: a base instalada tem três slices.

As fontes são `.github/workflows/tests.yml`, `.github/workflows/lint.yml` e
`.github/actions/setup-pm/action.yml` neste branch. Os comandos abaixo preservam
as entradas executáveis dessas fontes. Provisionar cada ambiente isoladamente;
nenhum deles aponta para instalação ou perfil real. Usar o PM e o bootstrap do
checkout, conforme a ação local, para Python, pnpm e o ambiente de conferência.
Para a lane comum, a ação pede grupos `dev`, `test` e extras `all`, `anthropic`,
`bedrock`, `mistral`, `fal`, `modal`, `daytona`, `parallel-web`, `keychain`.
A lane E2E pede toolchain `all` e troca `keychain` por `messaging`.

Checagens e três slices comuns (Bash, no checkout do SHA aprovado):

```bash
[ "$(git rev-parse HEAD)" = "$EXPECTED_HEAD" ]
export OPENROUTER_API_KEY= OPENAI_API_KEY= NOUS_API_KEY=
python scripts/check
"$HERMES_PYTHON" -c "import sqlite3, sys, hermes_agent.compat as compat; compat.install(); import sqlite_support as w; v = w.is_sqlite_wal_reset_vulnerable(); print(f'Python {sys.version.split()[0]}, SQLite {sqlite3.sqlite_version}, WAL-reset vulnerable: {v}'); sys.exit(1 if v else 0)"
for slice in 1 2 3; do
  HERMES_TEST_SLICE="$slice/3" HERMES_TEST_FORKSERVER=1 HERMES_TEST_WORKERS=32 HERMES_TEST_FILE_TIMEOUT=600 just test-all
done
```

Lane com SDKs de mensageria e E2E, após provisionar o ambiente específico pelo PM:
instalar `tmux`, disponibilizar o Node do PM e construir a TUI. Exigir SQLite sem a
vulnerabilidade WAL; a checagem no workflow usa `compat.install()` como acima.

```bash
pnpm install --frozen-lockfile --filter "{./ui-tui}..." --ignore-scripts && pnpm --dir ui-tui run build
set -o pipefail
scripts/run_tests.sh -rs \
  tests/gateway/test_session_terminal_cwd_restart.py \
  tests/gateway/test_native_role_reauthorization.py \
  tests/gateway/test_native_telegram_startup_recovery.py \
  tests/gateway/test_native_pause_notice.py \
  tests/gateway/test_reset_paused_queue_notice.py \
  tests/gateway/test_native_reply_crash_recovery.py
mapfile -t files < <(find tests/e2e -name 'test_*.py' -not -path 'tests/e2e/core/upgrade/*' | sort)
HERMES_TEST_WORKERS=3 HERMES_TEST_FILE_TIMEOUT=900 HERMES_TEST_FILE_RETRIES=0 HERMES_E2E_REQUIRE_TUI=1 scripts/run_tests.sh --include-integration "${files[@]}"
```

Os seis arquivos com SDK devem terminar sem skips, como exige o workflow.
`HERMES_E2E_STRICT_ACCEPTANCE` recebe o mesmo valor aprovado para a execução remota.
Credenciais reais ficam ausentes; os workflows limpam `OPENROUTER_API_KEY`,
`OPENAI_API_KEY` e `NOUS_API_KEY`. Não guardar valores em relatório.

A lane upgrade é separada: histórico completo, Node 26, `uv` 0.12.13,
Python 3.14 e `bubblewrap` funcional no Linux. O workflow possui esta instalação
específica, reproduzida abaixo somente num ambiente descartável da lane:

```bash
uv python install 3.14
uv sync --locked --python 3.14 --extra all --group dev --extra anthropic --extra mistral --extra fal --extra modal --extra daytona --extra parallel-web --extra keychain
sudo apt-get update -qq
sudo apt-get install -y -qq bubblewrap
sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0 || true
source .venv/bin/activate
python -c "from tests.e2e.core.upgrade._helpers import BWRAP_OK; assert BWRAP_OK, 'bwrap unusable'"
python -c "import sqlite3, hermes_agent.compat as compat; compat.install(); import sqlite_support as w; print('sqlite', sqlite3.sqlite_version); assert not w.is_sqlite_wal_reset_vulnerable()"
mapfile -t shards < <(python - <<'PY'
import pathlib
root = pathlib.Path('tests/e2e/core/upgrade')
if any(root.glob('test_*.py')):
    print('core')
for directory in sorted(root.iterdir()):
    if directory.is_dir() and not directory.name.startswith(("_", ".")) and any(directory.rglob('test_*.py')):
        print(directory.name)
PY
)
for SHARD in "${shards[@]}"; do
  if [ "$SHARD" = core ]; then
    mapfile -t files < <(find tests/e2e/core/upgrade -maxdepth 1 -name 'test_*.py' | sort)
  else
    mapfile -t files < <(find "tests/e2e/core/upgrade/$SHARD" -name 'test_*.py' | sort)
  fi
  [ "${#files[@]}" -gt 0 ]
  HERMES_TEST_WORKERS=6 HERMES_TEST_FILE_TIMEOUT=3000 scripts/run_tests.sh --include-integration "${files[@]}"
done
```

A lane upgrade acima usa o procedimento específico de seu workflow; não aplicar
`uv sync` ao ambiente de runtime Hermes. A suíte verde anterior no PR original
não valida este porte. CI remoto cancelado por cobrança não foi descrito como verde.

Comando ampliado após a revisão, executado no Mac e a repetir no SHA final com
extra `messaging`: 76 verificações do módulo (72 originais mais quatro de falha),
35 de wake word e duas de documentação, total 113.

```bash
HERMES_TEST_WORKERS=2 HERMES_TEST_FILE_TIMEOUT=180 scripts/run_tests.sh \
  tests/gateway/test_telegram_audio_file_stt.py \
  tests/gateway/test_telegram_audio_refusal_dedup.py \
  tests/gateway/test_telegram_audio_rollback.py \
  tests/gateway/test_telegram_audio_vs_voice.py \
  tests/gateway/test_telegram_voice_v0_regressions.py \
  tests/gateway/test_spoken_wake_word_gate.py \
  tests/ci/test_docs_drift.py
```
