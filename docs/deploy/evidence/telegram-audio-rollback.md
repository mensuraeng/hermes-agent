# Conferência do porte e retorno isolado

A correção mantém `_classify_inbound_media` como `staticmethod`, com `runner`
opcional e configuração explícita no caminho de execução. Antes da correção,
a suíte existente de wake word reproduziu **6 falhas por `TypeError` e 29 passes**.
Depois, seus **35 casos passaram**, sem alterar esse arquivo de contratos.

A conferência ampliada no Surface cobre **120 testes** em sete arquivos, com
83 casos de áudio, 35 de wake word e dois de deriva documental. Os sete casos
adicionais verificam o padrão de anexos, a privacidade da saída do comando,
a limpeza de processos e a continuidade da fila em caso de bloqueio do provedor
ou da tentativa local. O runner oficial usa um worker e perfis temporários.
Comandos em `../surface-workflow-commands.md`.
A conferência integral do workflow permanece com o coordenador no Surface.

O roteiro executável usa `status --deep`, confirmado com `--help` pela CLI em
ambiente isolado, e `start` após a parada. Exige `INSTALL`, verifica o executável
resolvido no `PATH` e preserva o shell interativo. A resposta a qualquer pergunta
`y/N` de trabalho vivo é `N`. Retorno primário muda só código após zero a frio;
a recuperação manual de estado fica separada e retém o candidato em quarentena.

## Ensaio isolado

A rotina `rehearse_telegram_audio_rollback.py` cria repositório temporário com
objetos compartilhados somente para leitura e checkout esparso dos caminhos de
runtime alterados. Evita enumerar/copiar refs e materializar a árvore inteira via
clone, que excedeu 300 segundos na revisão. Não configura remoto nem permite
busca preguiçosa de objetos; ausência de objeto aborta. Cada comando tem limite de
120 segundos e a saída registra tempo de preparação Git e tempo total.

Parte do `f00d0df` exato, guarda arquivo frio e hashes, aplica candidato e cria
uma admissão mista de controle. O checker recusa retorno sem alterar bytes.
Uma transição de controle libera o gate; não representa execução real de fila.
Os contratos de admissão durável cobrem essa execução e retenção de origens/mídia.

Após zero e snapshot candidato, retorna ao `f00d0df` e confere que **todos os bytes
de estado permanecem iguais aos do candidato**, inclusive a mídia acrescentada.
Separadamente, volta ao candidato, cria outro snapshot, move estado e mídia para
quarentena datada, extrai o backup baseline e confere SHA256 dos três arquivos
originais; a quarentena conserva todos os bytes do candidato. Volta novamente ao
`f00d0df` exato. Não remove estado para executar nenhuma dessas operações.

A saída JSON contém `result=PASS`, `code_only_state_unchanged=true`,
`manual_recovery_quarantined=true`, `quarantine_hashes_match=true`,
`restored_hashes_match=true`, `pending_mixed_blocked=true`,
`candidate_media_retained=true`, `live_gateway_accessed=false`, SHA do candidato,
SHA256 do arquivo frio e tempos em segundos. A saída do SHA final é anexada ao PR.

Comando de reprodução no checkout limpo do SHA a conferir, com Python isolado:

```bash
"$PYTHON" docs/deploy/evidence/rehearse_telegram_audio_rollback.py
```

O arquivo frio varia por execução por incluir metadados temporais; a propriedade
conferida é igualdade de hashes dentro de cada execução. Não acessa perfil vivo,
não abre gateway e não guarda conteúdo real. A limpeza do diretório temporário
ocorre ao terminar. Esta prova não comprova STT real, topologia de produção ou
reversão de efeitos externos. Recuperação após tráfego real exige ordem própria.

## Controle de configuração em diretório temporário

Em Linux com Python 3.14, conferimos as 84 versões aplicáveis de
`uv export --offline --frozen --no-dev --extra messaging --no-hashes --no-emit-project`.
O interpretador de testes já tinha as dependências do núcleo. Os nove wheels
restantes, conferidos pelo SHA-256 do lock, ficaram somente no caminho de
importação, sem instalação. Este ensaio exercita o YAML, sem carregar os SDKs de
mensageria nem iniciar serviços. `ruamel-yaml==0.18.16` presente, `yaml` ausente.

Executamos em Bash os quatro blocos da seção 5 na ordem publicada, com a mesma
cópia privada, `enabled: false`, chave de arquivo ausente e um comentário no
arquivo sintético. Saída com código 0 em 3,47 s:

```text
ativar SHA256 OK enabled=True transcribe_audio_files=True
sem-arquivos SHA256 OK enabled=True transcribe_audio_files=False
sem-stt SHA256 OK enabled=False transcribe_audio_files=False
restaurar SHA256 OK enabled=False transcribe_audio_files=ausente
```

O original, a cópia com modo 600, o manifesto e o arquivo restaurado coincidiram
em `9f3530df8735984053772a557be1a60fc05db5cb328737215cdda0996e61c52f`.
Com YAML inválido, `ParserError` e código 1 em 0,762 s, o hash antes e depois foi
`b5199f87e995b92d631807540d8ad582f0788cb3c6ba77b0bdd3b267e1973378`.
Com o interpretador isolado por `-I -S`, `ModuleNotFoundError` para `ruamel`
e código 1 em 0,811 s, o primeiro hash permaneceu idêntico. Ambos abortaram
antes de criar a cópia. Diretório de cópia repetido, edição externa e cópia
adulterada também retornaram 1 sem modificar o arquivo de controle.
