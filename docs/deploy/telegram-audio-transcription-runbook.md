# Telegram áudio: janela do Leonard

Somente Leonard executa na janela autorizada pelo Alê. Esta preparação não executa
nenhum comando na instalação. Merge e saída de rascunho cabem ao coordenador.
Origem e retorno: `f00d0df125db6873dd3fc11807d06f2e1e1cb2c2`, preservado em
`preservation/installed-f00d0df`. Destino: SHA completo aprovado após merge de
`deploy/telegram-audio-on-f00d0df`. O PR original não é artefato de implantação.

O arquivo `telegram-audio-window.sh` é o roteiro executável: cada etapa roda em
processo Bash próprio. Uma falha encerra esse processo, preservando o terminal do
operador. Não colar seu conteúdo diretamente no shell. Não usar `set -x`,
`--force`, `--yes`, `--interrupt` nem matar processos. Não publicar configuração,
bancos, credenciais, identificadores, áudio, mensagens ou transcrições.

## 1. Parâmetros e pré-checagem

Preparar privadamente um arquivo Bash `PARAMS`, com modo `600`. Ele é carregado
com `source`: revisar seu conteúdo, sem credenciais. Definir obrigatoriamente:

- `INSTALL`: caminho absoluto da árvore instalada; não há valor padrão.
- `TARGET`: SHA completo aprovado, nunca um branch flutuante.
- `CANDIDATE`: checkout separado, limpo, no `TARGET`, com ambiente PM próprio.
- `PYTHON`: interpretador PM desse candidato.
- `BACKUP_ROOT`: diretório privado existente, fora dos perfis, com modo `700`.
- `PROFILE_HOMES`: array Bash dos diretórios de TODOS os perfis servidos.
- `SERVICES`: array Bash dos seletores de TODOS os serviços gerenciados; `default`
  para o serviço sem seletor e nomes de perfil apenas para serviços dedicados.

Inventariar também CLI/TUI, cron, API e demais escritores. Este roteiro pressupõe
serviços systemd/launchd instalados; outra topologia exige roteiro específico antes
da janela. Não tratar perfil servido pelo multiplexador como serviço dedicado.
O comando `hermes` no `PATH`, após resolver links, deve pertencer a `INSTALL`;
o script aborta se resolver outra árvore. Corrigir o `PATH` antes de prosseguir.

Na janela, definir `SCRIPT` como o caminho absoluto de
`CANDIDATE/docs/deploy/telegram-audio-window.sh` e `PARAMS` como o arquivo privado.
Executar cada comando abaixo separadamente e conferir sua saída antes de avançar.

```bash
bash "$SCRIPT" precheck "$PARAMS"
```

Conferir commit instalado exato, árvores limpas, ancestry e delta aprovado,
seletores e definições dos serviços apontando para a mesma instalação. O comando
oficial usado por seletor é `hermes gateway status --deep` ou
`hermes -p "$PROFILE" gateway status --deep`. Sua sintaxe, além de `start` e `stop`,
foi conferida pela própria CLI com `--help`, em ambiente isolado.

Conferir espaço livre para três cópias do estado mais a instalação, dependências
STT e `ffprobe`. Conferir privadamente provedor, credencial e modelo disponíveis,
sem imprimir valores. Imports não comprovam acesso ao provedor. Abortar por erro,
árvore divergente, inventário incompleto, espaço insuficiente ou alteração em
`pyproject.toml`, `uv.lock` ou `pm/lock.json`: o porte não muda esses arquivos.

## 2. Espera, parada e segunda conferência a frio

`f00d0df` não lê marcador de manutenção. Enquanto ativo, pode admitir trabalho.
A barreira efetiva é parar TODOS os serviços e escritores e conferir zero a frio.
Não usar pausa global para obter zero: ela pode estacionar trabalho pendente.

```bash
bash "$SCRIPT" drain-stop "$PARAMS"
```

O script executa `wait_clear`, com limite de **900 segundos**, polling de 5 segundos
e checker do candidato, depois `gateway stop` por seletor e `status --deep`.
Se `stop` perguntar `y/N` por trabalho vivo, responder **N**, nunca `y`.
Isso aborta; aguardar conclusão normal e repetir a etapa, ou encerrar a janela.
Uma parada parcial ou interrupção durante a parada chama explicitamente
`gateway_start_all`, usando `hermes gateway start` por seletor, para restabelecer os
serviços originais. Se algum `start` falhar, manter aborto e diagnosticar; não
forçar interrupção ou insistir na atualização.

Conferir manualmente TODOS os serviços/escritores parados, nenhuma fila em memória
ou tarefa ativa, e só então digitar `FRIO`. Status agregado sozinho não basta.
O checker roda outra vez a frio. Qualquer pendência, `steering`, estado/schema
inconhecido ou erro aborta sem atualizar e sobe de volta o código que estava
instalado, nesta primeira passagem `f00d0df`. Se não houver zero em 900 segundos,
não inicia a parada nem muda código. Nunca alterar estados para obter zero.

Se uma etapa posterior falhar antes da atualização, ou o operador desistir com
serviços parados, a retomada explícita é:

```bash
bash "$SCRIPT" start "$PARAMS"
```

Conferir cada serviço ativo no mesmo commit. Uma falha após checkout exige
conferir o SHA instalado e decidir entre retomar esse código ou a etapa de rollback;
não iniciar serviço sobre recuperação parcial de estado.

## 3. Backup datado e SHA256

Com todos os escritores ainda parados:

```bash
bash "$SCRIPT" backup "$PARAMS"
```

Digitar `FRIO` apenas após nova conferência. O script cria
`BACKUP_ROOT/telegram-stt-AAAAMMDDTHHMMSSZ`, sem sobrescrever diretório, contendo
`baseline-commit` e um `profile-N.tar` por perfil: `state.db`, sidecars existentes,
`cache/documents` e `document_cache`. Executa `shasum -a 256` e sua conferência com
`-c SHA256SUMS`. Guardar a associação índice→perfil privadamente. Acrescentar ao
arquivo `PARAMS` a variável `BACKUP` com o caminho exato informado.
Conferir todos os hashes `OK`, estado e mídia presentes e zero novamente. Abortar
por erro, perfil ausente ou escritor ativo; nunca copiar banco vivo ignorando WAL.

## 4. Atualização exata e partida oficial

```bash
bash "$SCRIPT" update "$PARAMS"
```

Conferir escritores ainda parados e digitar `FRIO`. O script valida backup, zero,
código limpo e origem `BASE`, faz fetch do SHA exato e
`git -C "$INSTALL" checkout --detach "$TARGET"`. Abortar por qualquer erro, sem
`hermes update` ou troca de dependências. Conferir `HEAD` igual ao `TARGET`.

```bash
bash "$SCRIPT" start "$PARAMS"
```

Usa `hermes gateway start`, ou `hermes -p "$PROFILE" gateway start`, pois os
serviços estão parados. Conferir uma instância por serviço, perfis e adaptadores
saudáveis e SHA exato. Em falha, timeout ou saída `75`, abortar promoção e
diagnosticar. Não há marcador de manutenção a remover ou a persistir num reinício.
A partir da partida volta a haver admissões; Leonard coordena entradas de controle
na janela. Essa organização não constitui barreira técnica de produtores.

## 5. Conferência funcional e configuração

Use exclusivamente um perfil de controle **nomeado, dedicado e com serviço próprio**.
Confira que `PROFILE` e `CONTROL_HOME` apontam para esse mesmo perfil no inventário.
Aborte se o serviço for compartilhado. Reiniciar o perfil default reinicia todos os
perfis. Nunca omita `-p`. Se houver trabalho ativo ou uma pergunta `y/N`, responda
**N**, aguarde a conclusão e confira novamente antes de reiniciar.

Antes da primeira alteração, confirme o perfil e suspenda edições concorrentes
do arquivo. Em Bash, defina `PROFILE`, `CONTROL_HOME`, `CANDIDATE`, `PYTHON` e
`BACKUP_ROOT` conforme o inventário. Escolha um nome **novo** para `STT_COPY` em
cada ensaio. Mantenha a mesma sessão Bash e o mesmo diretório até restaurar.
Cada etapa abaixo roda com interrupção em erro. Em qualquer saída diferente de
zero, pare a sequência, preserve a cópia e confira o estado em privado. Nunca
continue para o reinício após uma falha.

```bash
STT_COPY="${BACKUP_ROOT:?}/stt-controle-01"
controle_stt() (
  set -euo pipefail
  umask 077
  : "${PROFILE:?}" "${CONTROL_HOME:?}" "${CANDIDATE:?}" "${PYTHON:?}" "${STT_COPY:?}"
  [ "$PROFILE" != default ] || exit 1
  "$PYTHON" -P "$CANDIDATE/docs/deploy/telegram-audio-control.py" \
    "$1" "$PROFILE" "$CONTROL_HOME" "$STT_COPY"
)
controle_stt ativar
```

O utilitário lê o YAML persistido com `hermes_yaml` do candidato, que usa
`ruamel-yaml` do núcleo. O comando `config get` resolve defaults e oculta
ausências. Antes da primeira alteração, o utilitário cria uma cópia privada
exclusiva, registra o SHA-256 e o caminho do perfil e relê os três arquivos.
Cada etapa verifica o hash, o perfil e o estado esperado antes de substituir
`config.yaml` atomicamente. Não sobrescreva a cópia nem publique seu conteúdo.
Exija `SHA256 OK`, confira os dois booleanos e só então execute separadamente
`hermes -p "$PROFILE" gateway restart` no serviço dedicado após **cada** etapa
bem-sucedida, inclusive a restauração. O utilitário não reinicia serviços.

A transcrição de arquivos começa desligada. Com as duas opções ativas, enviar
`AUDIO`, `DOCUMENT` com MIME `audio/*` e `VOICE` curtos pelo Telegram de controle.
Conferir transcrição, resposta única e próximo turno. Um arquivo de 901 segundos
ou com duração ilegível deve permanecer anexo. Em falha do provedor, conferir o
aviso direto. O prazo `stt.audio_file_timeout_seconds` é de 120 s por arquivo,
incluindo a tentativa local. Os 74 s observados no ensaio variam conforme a
carga da máquina e não constituem um prazo garantido.

**Saturação.** O processo compartilha oito vagas para chamadas de STT de arquivos.
Se um SDK síncrono ignorar o prazo, a fila avança, mas a chamada retém sua vaga
até retornar. Com oito vagas ocupadas, a nona falha imediatamente sem executar STT.
Não há limite de memória por chamada nem recuperação automática das vagas se o
SDK nunca retornar. Acompanhe a memória residente do processo, a duração das
tentativas e a contagem de `STT ... error=TimeoutError`, sem coletar conteúdo.
Aborte a promoção e suspenda novos envios se houver falhas imediatas após
timeouts, crescimento contínuo de memória ou ausência de recuperação após o
prazo. Não provoque saturação no serviço. Preserve a cópia para restauração
controlada e encaminhe o incidente ao responsável pelo serviço.

```bash
controle_stt sem-arquivos
```

Após conferir e reiniciar, verificar arquivo como anexo e `VOICE` com STT.

```bash
controle_stt sem-stt
```

Após conferir e reiniciar, verificar arquivo e `VOICE` sem STT.

```bash
controle_stt restaurar
```

A restauração repõe os bytes originais, inclusive as chaves ausentes, e recusa
alterações externas. Conferir o resultado, reiniciar o perfil dedicado e validar
o estado inicial. Abortar a promoção por erro, duplicação ou divergência.

## 6. Rollback primário: somente código para f00d0df

Não restaurar banco nem mídia no retorno normal. Envelopes novos e mistos mantêm
`media_message_types`; nunca retirar origens, apagar envelopes ou forçar conclusão.
O leitor antigo não restaura envelopes novos pendentes, mas histórico terminal
permanece intacto e pode ser inspecionado pelo candidato.

```bash
bash "$SCRIPT" rollback "$PARAMS"
```

Executa `wait_clear` com o candidato ativo (900 s), parada oficial de todos os
seletores, confirmação humana e `ledger_clear` a frio. Cria snapshot frio do
candidato em `BACKUP_ROOT/candidate-rollback-AAAAMMDDTHHMMSSZ`, pelo mesmo comando
`snapshot` da etapa 3, com arquivos e hashes. Depois executa somente
`git -C "$INSTALL" checkout --detach "$BASE"` e `gateway_start_all`.
**Nenhum banco, sidecar ou cache é removido, movido ou restaurado nessa etapa.**

Conferir `HEAD` igual a `f00d0df125db6873dd3fc11807d06f2e1e1cb2c2`, histórico e mídia
preservados e saúde dos serviços. Se não zerar, abortar sem trocar código e manter
candidato; se parada parcial ou zero a frio falhar, `gateway_start_all` reabre o
candidato. O opt-out da etapa 5 pode mitigar STT mantendo o leitor novo. Por falha
do snapshot ou checkout, permanecer parado e diagnosticar antes da retomada.

## 7. Recuperação manual separada do estado

Esta etapa **não faz parte do rollback primário**. Depende de ordem específica do
Alê para recuperação e reconciliação de efeitos externos. Um backup antigo pode
perder histórico recente e repetir efeitos; tráfego real impede restauração sem
essa reconciliação. Manter o candidato e TODOS os escritores parados durante a
operação. Se o código já voltou, preparar retorno ao candidato sob autorização
antes de inspecionar envelopes novos; não executar dois leitores em paralelo.

Só após essa ordem, declarar `RECOVERY_APPROVED=SIM` em `PARAMS`, conferir `BACKUP`
e a associação dos perfis, parar/drenar pelo mesmo procedimento e executar:

```bash
bash "$SCRIPT" drain-stop "$PARAMS"
bash "$SCRIPT" recover-state "$PARAMS"
```

Os comandos literais estão na função `recover_state` do roteiro executável: valida
`HEAD=TARGET`, zero a frio e hashes baseline; executa
`snapshot "$BACKUP_ROOT/candidate-recovery-$(date -u +%Y%m%dT%H%M%SZ)" "$TARGET"`;
para cada perfil cria `.telegram-stt-quarantine-AAAAMMDDTHHMMSSZ` e usa `mv` para
reter `state.db`, `state.db-wal`, `state.db-shm`, `cache/documents` e
`document_cache`, preservando caminhos. Só então extrai o arquivo baseline e
compara SHA256 de cada arquivo restaurado. **Nunca usa `rm`**. A quarentena e o
snapshot candidato ficam retidos para inspeção exclusiva com o candidato.

Conferir hashes iguais, zero e quarentenas completas. Qualquer falha parcial exige
manter parado e reconciliar com a ordem de recuperação; nunca subir leitor antigo
sobre estado incompleto. Após aprovação dessa conferência, o comando de retorno de
código é a etapa `rollback`, que repete as verificações e retorna ao `BASE` exato.
Não apagar quarentenas ou backups sem ordem específica.

## Riscos e pendências

- Suíte completa no SHA final e revisão independente são gates do coordenador.
- Fluxo contínuo pode impedir zero e exigir aborto; a parada e a segunda conferência
  a frio protegem a primeira janela. Não há barreira por marcador neste branch.
- Uma barreira transacional por banco pode ser proposta para janelas futuras;
  `f00d0df` não a reconhece e ela não protegeria esta primeira passagem.
- Acesso ao provedor, uploads reais e serviço são conferências exclusivas do Leonard.
- A prova em `evidence/telegram-audio-rollback.md` cobre retorno só de código e,
  separadamente, recuperação com quarentena e igualdade de hashes; não desfaz
  efeitos externos nem comprova a topologia de produção.
