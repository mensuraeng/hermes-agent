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
snapshot JSON próprio e SHA-256. `fsync` termina antes da publicação nas filas
`messageQueue` e `deliveryQueue`. O limite de 100 itens da fila em memória não
apaga o histórico durável. Arquivo incompleto, adulterado, permissivo, trocado,
lotado ou alterado por outro escritor invalida a prova; nunca é truncado nem
reparado automaticamente. Não há replay, envio ou reconciliação automática.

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
