# Evidência isolada de rollback

Executado no Mac em 17/12/2026 com Python do ambiente de teste provisionado pelo
PM. Implementação de áudio exercitada: `471fbb5b1e711b0cb852be0f5d271109ff1467c9`.
Sem acesso ao gateway, bancos, mídias ou configuração vivos; sem rede Telegram.

Reprodução a partir do checkout do PR:

```bash
"$HERMES_PYTHON" docs/deploy/evidence/rehearse_telegram_audio_rollback.py
```

O programa cria clone temporário, faz checkout do commit anteriormente instalado
`f00d0df125db6873dd3fc11807d06f2e1e1cb2c2`, cria SQLite e mídia exclusivamente
sintéticos, faz backup frio, aplica o candidato no clone e introduz envelope misto.
O checker bloqueia esse envelope pendente e deixa o banco byte a byte intacto.
Depois de uma transição **sintética** para terminal, preserva snapshot separado do
candidato, restaura o arquivo e retorna o código ao commit anterior. Compara
SHA256 de todos os arquivos restaurados, inclusive mídia canônica e legada;
confirma remoção de mídia exclusiva do candidato e baseline sem pendências.

Resultado observado: PASS; 1 perfil; 3 arquivos restaurados; todos os hashes
iguais; checker somente leitura; envelope misto pendente bloqueado; snapshot
candidato separado; código anterior restaurado; nenhum gateway vivo acessado.
SHA256 do arquivo de backup desta execução:
`9a6328b309d7b7d03092ca397f5b1e48cb272d480d4cf3de31bb4fabc7cf946d`.
O arquivo é descartado com o temporário; o hash identifica a execução, não um
backup de produção. Novas execuções podem gerar outro hash por metadados do tar.

A prova não chama drenagem real: essa parte é exercitada pelos 6 testes em
`tests/gateway/test_telegram_audio_rollback.py`, que usam o runner e persistência
reais em diretórios temporários, com transporte e STT simulados. Os cinco arquivos
do módulo de áudio passaram localmente: **72 testes, 0 falhas**, incluindo esses
6 contratos de rollback. A suíte completa do workflow não foi executada no Mac;
o coordenador a executará no Surface Pro 7 no head final exato.

Limitações de implantação: confirmar o bloqueio de produtores da topologia,
inventário de todos os perfis, acesso real ao provedor STT e smoke Telegram na
janela do Leonard. A restauração de baseline após tráfego real permanece bloqueada
até reconciliação dos efeitos e histórico.
Além disso, o instalado não é ancestral do candidato (22 commits exclusivos
instalados / 8.500 exclusivos candidatos). A implantação aborta na pré-checagem
até existir estratégia revisada para preservar esse delta; a prova sintética de
troca/restauração de código não valida a compatibilidade entre essas versões.
