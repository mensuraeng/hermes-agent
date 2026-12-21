# Item 444/418 — composição e preservação candidata

Estado **NO-GO**, somente PR draft e testes sintéticos. Não houve instalação,
bridge viva, credencial, sessão, envio, reinício ou merge. Janela proposta:
23/12/2026, 03h15–04h, ainda não autorizada; revisão até 22/12 às 18h SP.

## Composição e ordem

Base instalada: `preservation/installed-f00d0df`, commit
`f00d0df125db6873dd3fc11807d06f2e1e1cb2c2`.
Aplicação por ancestralidade, sem cherry-pick dos mesmos patches:

1. #3 `14c0502a4b871f50144338cbc5b460ee04565d0c`: extensão de proprietário
   com política e capacidades somente status/snapshot.
2. #5 `4165834fd172b53ccf5c741ce47a80727dd85012`: manutenção coordenada,
   política imutável e cleanup garantido.
3. Este draft: preservação explícita e gate de prova antes de parar o filho.
4. Pacote scripts #24 `3148015b4710c75f4fc1574f38de716bbc84b792` seguido de
   #27 `24e2f7615e90eb82a73db92ef477396bc1a7b38d`, em repositório separado.
   O PR de composição scripts fixa hashes dos dois componentes e faz a
   conferência offline. Não se aplica o diretório scripts sobre a raiz agent.

As duas relações de ancestralidade agent foram verificadas. A composição é
linear: nenhum conflito de merge entre #3 e #5. Esta camada altera os mesmos
arquivos de bridge/manutenção de propósito, e seus hashes substituem os de #5;
copiar apenas a bridge ou apenas o adapter produz versão incompatível/NO-GO.

## O que está preservado

`queue_archive.js` oferece log de eventos append-only, privado ao proprietário:
diretório canônico 0700, arquivo regular 0600, mesmo UID, sem symlink/hardlink,
limite de 32 MiB e de 256 KiB por frame. Cada frame tem sequência, hash anterior,
snapshot JSON próprio e SHA-256. A cadeia sozinha não prova retenção da cauda
entre execuções. Um segundo log privado, `queue-archive.commits`, registra o
último estado aceito (sequência, tamanho e hash), incluindo compromisso inicial
vazio. A abertura compara ambos integralmente; remoção de um, vários ou todos
os registros do arquivo de eventos diverge do compromisso e é recusada.
Um arquivo legado sem compromisso não é adotado automaticamente.

Protocolo por evento, antes de publicar nas filas `messageQueue` e `deliveryQueue`:

1. Criar marcador exclusivo `queue-archive.pending`, escrever o estado pretendido,
   sincronizar o marcador e depois o diretório.
2. Gravar o evento completo e sincronizar o arquivo de eventos.
3. Acrescentar o compromisso ao segundo log, sincronizá-lo e depois o diretório.
4. Remover apenas o marcador transitório e sincronizar novamente o diretório.
   Só então concluir `append` e permitir publicação em memória.

Qualquer marcador restante impede abertura e exige reconciliação explícita;
nenhum histórico é truncado, apagado ou reparado na falha. Interrupção depois
do compromisso durável, mas antes da confirmação ao chamador, pode deixar um
evento completo no arquivo sem publicação em memória. Não se faz retry/replay
automático. Se o marcador reaparecer após crash, a abertura recusa por cautela.
Os testes são de falhas injetadas, não de energia/disco físico. Uma alteração
coordenada maliciosa dos dois logs e metadados pelo mesmo UID não é detectável
por esta referência local; não se afirma proteção contra rollback do volume.

O limite de 100 itens em memória não apaga os logs. Arquivo incompleto,
adulterado, permissivo, trocado, lotado ou divergente do compromisso invalida a
prova. Não há replay, envio ou reconciliação automática.

## Escritor único e recuperação

`queue-archive.writer` é criado exclusivamente antes de abrir os logs e mantido
por toda a vida da instância. Contém PID e nonce privados; uma segunda abertura
é recusada antes de aceitar eventos, inclusive entre processos. O fechamento
normal fecha os logs e libera somente a própria trava, com conferência de inode.
A morte inesperada deixa a trava e bloqueia a próxima abertura; não há expiração,
roubo automático, limpeza por timeout ou inferência de morte por idade.
O bootstrap não instala limpeza automática de trava em sinais: o término do
processo pelo hold também pode deixá-la. Uma próxima abertura exige recuperação
certificada, não apenas respawn; isso permanece gate do roteiro e da janela.

`recoverArchiveWriter` é uma interface offline, não exposta pelo bootstrap,
HTTP, consumidor ou retry. Exige confirmação explícita de autorização, a
identidade exata da trava e prova de PID inexistente. PID vivo, PID reutilizado,
permissão insuficiente ou identidade divergente recusam recuperação. Uma trava
de recuperação exclusiva bloqueia novos escritores; a trava antiga vai para
quarentena com nonce, mantendo o registro anterior. Os dois logs não são
alterados. Trava parcial, marcador pendente ou compromisso divergente continuam
exigindo reconciliação separada. Morte durante a própria recuperação deixa
NO-GO para intervenção certificada; não é reparada automaticamente.

Essa interface não é um comando operacional certificado nem uma concessão de
alçada. Sua eventual execução depende de autorização e procedimento do Leonard;
não foi executada em arquivos reais. No teste, mata-se somente um subprocesso
sintético dono de fixture temporária, sem serviço, gateway ou bridge.

O modo exige configuração explícita `queue_archive_directory`, política válida
e manutenção habilitada. Desde o bootstrap, um fence fecha todas as rotas
legadas, inclusive poll destrutivo, envio, mídia, leitura, typing, consulta ao
provedor e rotas futuras desconhecidas. Só passam autenticação de prova,
health e a capacidade do proprietário já limitada a status/snapshot. O bloqueio
vale também para clientes externos que atravessem essa bridge candidata.

O health autenticado fornece somente recibo (contagem, bytes, hash da cadeia e
flags de transporte/replay desabilitados). O proprietário valida identidade,
hash combinado dos quatro módulos JS, hash da política, limites e recibo;
reconfere autoridade e política após a última espera. Sem prova, o hold pode
ficar parcial, mas **não termina o filho**. O modo preservação nunca libera
polling nem respostas: `release` falha fechado. O consumidor não recebe o
arquivo, política, token, mailbox ou transporte.

## Limites que continuam bloqueando a janela

Esta é prova de durabilidade dos eventos aceitos no arquivo, não prova de
entrega/reentrega pelo provedor, nem de zero efeitos anteriores em voo.
Falha de disco antes da aceitação não permite prometer retenção de nova entrada.
Crash durante escrita pode deixar cauda parcial: os frames prévios permanecem,
mas a próxima abertura recusa o arquivo e exige reconciliação certificada.
O arquivo contém dados operacionais quando usado no futuro: permanece privado,
não entra em Git, logs ou relatório e requer retenção/acesso aprovados.

**O processo f00d0df já carregado não possui este arquivo nem sua prova.**
Copiar o candidato não preserva retroativamente a fila em RAM. Antes da primeira
parada é necessário dreno/preservação certificado do processo antigo; esse
mecanismo não existe no código inspecionado. Sem isso, NO-GO. Não se leu nem
extraiu fila real. O inventário completo de clientes e a suspensão verificável
de cada origem continuam gates separados; não se deduzem deste teste.

**É preciso recarregar o processo Python do gateway default** para carregar
adapter, watcher e módulos novos. Isso ultrapassa uma janela exclusivamente de
bridge e pode interromper outros bots/plataformas. Não há hot reload certificado.
O multiplexer e seu supervisor externo precisam de **comando certificado pelo
Leonard**, tanto para parada quanto para recuperação. Nenhuma sequência foi
inventada ou executada; sem certificação e nova aprovação de impacto, NO-GO.

## Volta e validação

O manifesto do pacote scripts enumera todos os hashes antes/depois. Backup
privado dos fontes é anterior à substituição; sessão e credenciais ficam fora.
Rollback restaura os bytes originais e confere todos os hashes do f00d0df,
mantendo o arquivo de preservação intacto e privado. Módulos novos não devem ser
deixados importáveis por configuração residual. A volta exige recarga do Python
antigo pelo **comando certificado pelo Leonard**, além do encerramento comprovado
do filho candidato; restaurar disco sem recarga deixa o código novo em memória.
Não liberar produtores nem fazer replay sem uma etapa distinta de autorização.

## Evidência sintética

Node: snapshot antes de publicação, reabertura idêntica, corrupção/cauda parcial,
permissões, symlink/hardlink, escritor concorrente, lotação e fence global,
incluindo rotas desconhecidas. Teste estrutural verifica as três entradas de
mensagem, o caminho de delivery e a posição do fence antes das rotas legadas.
Python: recusa de stop sem prova, recibos inválidos, cópia do recibo sem payload,
revalidação de política depois da espera, configuração explícita e alteração de
fingerprint quando o helper muda ou falta. Os testes existentes de manutenção,
watcher, reconnect e falha de gateway permanecem parte do gate da composição.
Nenhum teste abre servidor, inicia bridge ou chama provedor.

Correção dos dois achados altos do PR #7: as contraprovas de truncamento de
registros completos e segunda abertura falharam antes da correção (RED).
Depois passaram (GREEN), com testes adicionais para as oito etapas anteriores
à remoção do marcador (exceção injetada e saída abrupta de subprocesso em cada
etapa), duas etapas posteriores ao compromisso durável,
compromisso ausente/adulterado, disputa de dois processos reais, morte do dono,
recuperação sem autorização/identidade correta, recusa de recuperação de dono
vivo e recuperação explícita de dono morto preservando os bytes dos dois logs.
Não se deduz exclusão real de um teste sequencial de instâncias desatualizadas.

A revisão independente também executou `test_whatsapp_connect.py`: **13 sucessos,
oito falhas e cinco skips**, com as mesmas oito falhas na base `4165834`.
O validador de política rejeita o `MagicMock` das fixtures. É falha preexistente,
não atribuída a este delta; essa suíte adicional **não está verde**. Os testes
verdes de manutenção/reconnect citados acima não substituem esse resultado.

Validação desta correção: 20 testes Node, 167 testes Python em sete arquivos, contrato sintético
entre repositórios, node --check, py_compile, bash -n, gate crítico e diff --check
passaram. O `scripts/check --base 4165834` integral ficou **BLOCKED**: exige
ruff 0.15.22 e só há 0.15.10 disponível no ambiente consultado. A tentativa foi
offline, terminou com código 2 antes dos checks; nenhuma ferramenta foi instalada
e não se afirma lint integral verde. Gitleaks 8.30.1 usa redação integral e os deltas
`fc51347..HEAD` e `4165834..HEAD`, sem scan integral declarado como limpo.
