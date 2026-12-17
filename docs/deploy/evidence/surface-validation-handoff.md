# Validação pendente no Surface Pro 7

O coordenador executa em checkout separado no **head final exato informado pelo
worker_done**. A suíte completa não foi executada no Mac. Os 166 testes de
regressão e 20 contratos da revisão anterior foram informados pelo coordenador;
não são uma nova execução deste worker.

Fontes canônicas: `.github/workflows/tests.yml`, `.github/workflows/lint.yml`,
`.github/actions/setup-pm/action.yml` e `scripts/check`. Provisionar pelo PM os
ambientes de cada job, com seus extras e ferramentas, HOME/HERMES_HOME e runtime
descartáveis, sem credenciais reais. As lanes Linux, especialmente upgrade com
bubblewrap, exigem Linux/WSL com sandbox funcional; Windows nativo não substitui
esses contratos. Registrar skips e indisponibilidade, nunca contá-los como passe.

Comandos do workflow após provisionamento (Bash):

```bash
test "$(git rev-parse HEAD)" = "$FINAL_HEAD"
export OPENROUTER_API_KEY= OPENAI_API_KEY= NOUS_API_KEY=
"$HERMES_PYTHON" -c 'import sqlite3, hermes_agent.compat as compat; compat.install(); import sqlite_support as w; print("sqlite", sqlite3.sqlite_version); assert not w.is_sqlite_wal_reset_vulnerable()'
python scripts/check
# job test: seis slices completas, sem filtro de arquivos
for slice in 1 2 3 4 5 6; do
  HERMES_TEST_SLICE="$slice/6" HERMES_TEST_FORKSERVER=1 HERMES_TEST_POOLED=1 \
    HERMES_TEST_WORKERS=24 HERMES_TEST_FILE_TIMEOUT=600 just test-all
done
```

Job e2e: ambiente com extra `messaging`, toolchain PM completa e TUI compilada
pelos comandos `pnpm install --frozen-lockfile --filter "{./ui-tui}..."
--ignore-scripts` e `pnpm --dir ui-tui run build`. Executar a lane messaging-gated
uma vez, exigindo zero skips:

```bash
scripts/run_tests.sh -rs \
  tests/gateway/test_session_terminal_cwd_restart.py \
  tests/gateway/test_native_role_reauthorization.py \
  tests/gateway/test_native_telegram_startup_recovery.py \
  tests/gateway/test_native_pause_notice.py \
  tests/gateway/test_reset_paused_queue_notice.py \
  tests/gateway/test_native_reply_crash_recovery.py
mapfile -t files < <(find tests/e2e -name 'test_*.py' -not -path 'tests/e2e/core/upgrade/*' | sort)
for slice in 1 2 3 4 5; do
  HERMES_TEST_SLICE="$slice/5" HERMES_TEST_WORKERS=3 \
    HERMES_TEST_FILE_TIMEOUT=900 HERMES_TEST_FILE_RETRIES=1 \
    HERMES_E2E_REQUIRE_TUI=1 \
    scripts/run_tests.sh --include-integration --split-over 300 "${files[@]}"
done
```

Job e2e-upgrade: ambiente separado Python 3.14, histórico/tags completos, Node e
bubblewrap conforme o workflow; executar todos os shards (core + cada subdiretório
com testes). Para cada valor de `SHARD`, o comando exato do job é:

```bash
unset HERMES_TEST_SLICE
python -c "from tests.e2e.core.upgrade._helpers import BWRAP_OK; assert BWRAP_OK, 'bwrap unusable'"
if [ "$SHARD" = core ]; then
  mapfile -t files < <(find tests/e2e/core/upgrade -maxdepth 1 -name 'test_*.py' | sort)
else
  mapfile -t files < <(find "tests/e2e/core/upgrade/$SHARD" -name 'test_*.py' | sort)
fi
[ "${#files[@]}" -gt 0 ]
HERMES_TEST_WORKERS=6 HERMES_TEST_FILE_TIMEOUT=3000 \
  scripts/run_tests.sh --include-integration --split-over 300 "${files[@]}"
```

Preservar `strict_acceptance` do workflow se aplicável. Conferir checkout limpo
antes/depois. Relatar testes, skips, falhas, flakies e duração por lane, separando
contratos de áudio. Reproduzir qualquer falha no mesmo ambiente e comando em outro
checkout da base `f53fea45ee6e5a74cd44d80b1ee448a0a74877dd` para identificar novas
falhas. `python scripts/check` agrega os checks bloqueantes locais; outras lanes
classificadas pelo CI permanecem sujeitas ao workflow correspondente.
