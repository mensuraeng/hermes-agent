# Candidato de manutenção coordenada — BLOCKED / NO-GO

Este documento descreve código proposto, sem instalação, reinício, ponte viva ou envio de teste. Não é GO de produção. Base do candidato: PR 3, commit 14c0502a4b871f50144338cbc5b460ee04565d0c, sobre preservation/installed-f00d0df. Instalado de referência: f00d0df125db6873dd3fc11807d06f2e1e1cb2c2. Aprovar ou mesclar uma dessas mudanças não autoriza atualizar o instalado.

## Efeito na janela

**A primeira carga exige reiniciar o gateway.** O adapter Python e o watcher já importados não recarregam com cópia de arquivos ou reinício apenas do filho Node. Portanto a reserva de 22/12, 16h–16h30, exclusivamente da bridge, permanece NO-GO. Uma janela separada, autorizada pelo Leonard, deve carregar e validar o candidato; o reinício inicial do gateway pode interromper seus outros canais e bots. Não existe hot reload proposto.

Depois dessa carga prévia, a manutenção coordenada atua apenas no filho bridge conhecido pelo proprietário. O gateway e os demais adaptadores continuam em execução; bots que compartilham a mesma bridge ficam indisponíveis junto com ela. O hold suspende polling e novas requisições do adapter, conserva o lock da plataforma e impede recuperação fatal e respawn pelo watcher. Shutdown global continua soberano: o hold não sobrevive à morte do proprietário.

Orçamento do protocolo: até 5 segundos para drenar o polling cancelado, até 5 segundos para aguardar o filho após término gracioso e até 30 segundos de observação autenticada após um único respawn. I/O, preparação e conferência acrescentam tempo. Não são duração medida nem SLA; reservar 5 minutos para parada/início é apenas planejamento, com o restante da meia hora reservado à conferência e retorno. Timeout deixa hold ativo e exige decisão, sem kill forçado, retries de spawn ou liberação automática.

Mensagens e efeitos em voo não têm garantia de drenagem neste candidato. A fila em memória do processo Node desaparece com a parada; a reentrega pelo provedor não foi provada. Pode haver atraso ou perda para o consumidor local. Clientes percebem ausência ou atraso de atendimento, sem aviso automático; a Raquel permanece sem resposta habilitada. Falta de sessão conectada, número vinculado ou qualquer exigência de QR/reautenticação é NO-GO, sem ler, copiar, exportar ou recriar sessão.

## Contrato e fronteiras

Configuração não secreta em `PlatformConfig.extra`, desligada por padrão:

```yaml
owner_policy: /POLITICA_APROVADA
bridge_maintenance_enabled: true
bridge_maintenance_directory: /MAILBOX_PRIVADO
```

O diretório precisa existir previamente, ser absoluto/canônico, privado (0700), do usuário do proprietário e inacessível ao sandbox do consumidor. A política continua sob custódia do proprietário. Nenhum segredo passa pelo mailbox ou pelo consumidor. `bridge_argv` repassa `--owner-policy`; uma bridge previamente adotada não comprova esses argumentos e é recusada para adoção quando a política está configurada.

Na carga inicial, antes do primeiro spawn gerenciado com manutenção habilitada, o proprietário lê somente a política não secreta explicitamente configurada, exige arquivo regular privado e congela os bytes em um snapshot próprio imutável com SHA-256. Cria uma cópia privada (diretório 0700, arquivo somente leitura 0400); o argv do filho aponta para essa cópia e inclui `--owner-policy-sha256`. O loader Node verifica o hash dos bytes efetivamente lidos antes de criar o proprietário e publica o compromisso no health autenticado. O respawn e sua prova recusam qualquer divergência da política original, da cópia, das permissões ou do compromisso carregado, conservando o hold. Uma cópia Unix somente leitura não é imutabilidade do sistema de arquivos contra o próprio UID: o snapshot em memória e a checagem pelo loader fecham também a troca entre a conferência Python e a leitura Node. Nenhum conteúdo de política é colocado em recibo ou log.

O consumidor do PR 27 continua apenas com `status` e `snapshot` por pipes. Mailbox, configuração, arquivos do instalado e transporte não são capacidades do consumidor. Não foi acrescentado endpoint HTTP, ferramenta de modelo, comando de shell ou acesso ao sender. A mudança genérica `gateway.adapter_maintenance.lifecycle_held` permite a um adapter declarar a suspensão de recuperação; erro no hook fecha a recuperação. O fatal handler e o watcher consultam esse estado, inclusive após a preparação lenta de candidatos. O proprietário também recusa hold se já houver fatal, reconexão enfileirada, outro proprietário, perfil secundário ou shutdown.

Limite explícito: clientes legados externos e requisições já em voo não recebem uma trava no servidor Node por este protocolo. Antes do GO é necessária prova de quiescência de todos esses produtores; sem isso, NO-GO. O hold não é uma autorização de envio nem substitui grant_check e allowlist. A extensão de leitura permanece sem habilitar resposta da Raquel.

## Preparação sem efeitos (revisão)

1. Fixar e revisar os hashes completos dos PRs 3, 27 e deste candidato; não mudar o head aprovado do PR 24. Exigir nova revisão independente e checks verdes. O merge do PR 3 não atualiza o instalado.
2. Conferir drift **somente do código** instalado contra o commit f00d0df de referência, sem consultar sessão, credenciais ou conteúdo de clientes. Comparar cada arquivo existente com sua versão nesse commit; arquivos novos devem estar ausentes. Divergência em arquivo a substituir é NO-GO. Mudanças alheias não devem ser sobrescritas.
3. Inventário a revisar: `scripts/whatsapp-bridge/bridge.js`, `scripts/whatsapp-bridge/trusted_owner.js`, `plugins/platforms/whatsapp/adapter.py`, `bridge_sources.py`, `bridge_maintenance.py`, `bridge_maintenance_control.py`, `bridge_maintenance_errors.py` e `bridge_policy_snapshot.py` no mesmo diretório, `gateway/adapter_maintenance.py` e `gateway/run_adapters.py`. Confirmar o diff completo do candidato contra f00d0df; não aplicar reset/checkout do repositório inteiro.
4. Preparar backup privado dos arquivos de código existentes, modos e hashes, e inventário de ausência dos novos. Não incluir sessão, credencial, configuração secreta ou logs. Backup é requisito **antes** de qualquer substituição ou sinal. Conferir disponibilidade do código e dependências já instaladas; não instalar pacotes na janela.
5. Instalação proposta, apenas após GO separado: copiar somente o inventário revisado, preservar modos, conferir hashes e sintaxe; provisionar configuração pelo proprietário sem exportar segredo. Reiniciar o gateway somente na janela específica que o autorize. Este documento não inventa comandos do supervisor: o responsável deve fornecer e aprovar o mecanismo real. Sem ele, NO-GO.
6. Após carga prévia, comprovar que o adapter é o proprietário corrente, do perfil primário, filho gerenciado conhecido, mailbox privado saudável e bridge com política. Ler status autenticado para conexão e vínculo; porta escutando sozinha é insuficiente. O readback do PR 27 usa escopo/janela e UUID da nova instância, provisionados pelo host confiável. Não executar send nem habilitar resposta.

## Sequência exata do protocolo na janela futura

É uma sequência **condicional e não executada**. Só pode começar após os requisitos acima e aprovação da operação. Não usar kill por porta, iniciar Node manualmente ou disputar com o watcher.

O operador lê `status.json` minimizado e fresco (até 5 segundos), guarda `epoch` e `sequence`, e usa um `hold_id` UUID canônico novo. Publica `request.json` por substituição atômica de arquivo privado (0600) no mailbox 0700. O operador deve escrever o JSON sem mostrar conteúdo operacional ou caminhos reais em relatórios. Cada pedido usa sequência exatamente anterior + 1 e validade UTC futura de no máximo 30 segundos (recomendado 15). Pedido antigo, fora de sequência ou de outra epoch não executa efeito; uma recusa consome a sequência, sendo necessário ler o recibo antes de decidir novamente.

Campos exatos dos pedidos, sem campos extras:

```text
hold:    op, epoch, sequence, hold_id, expires_at
respawn: op, epoch, sequence, hold_id, expires_at, expected_hash
release: op, epoch, sequence, hold_id, expires_at
```

1. `op=hold`: proprietário estabelece a trava antes de esperar ou sinalizar, cancela/draina polling, fecha seu cliente HTTP e termina somente o filho que já possuía. Esperar recibo com mesma epoch/sequência, `ok=true`, `pending=false`, `held=true`, `phase=stopped`; recibo antigo ou ausente não prova parada. Falha mantém hold.
2. Conferir backup e drift novamente, então substituir somente os arquivos **Node** previstos pela operação aprovada, com hashes exatos. Mudanças Python exigem outra carga do gateway, não cabem neste intervalo. Nunca tocar na sessão. Se não há mudança de código Node aprovada, conservar os arquivos.
3. `op=respawn`, mesmo hold_id, `expected_hash` igual ao hash agregado de 16 hex do código aprovado, calculado por `bridge_sources.bridge_source_hash` sobre bridge.js, bridge_auth.js e trusted_owner.js. O proprietário verifica ausência de listener sem matar terceiros, confere código, revalida sua posse e cria um único filho com argv, bytes e hash da política, ambiente e umask congelados no lançamento; original e cópia precisam continuar idênticos ao snapshot. O loader também recusa bytes que não correspondam ao hash fixado. Não aceita endpoint, PID, sessão ou comando do pedido.
4. Esperar `ready_held`, ainda `held=true`. Health autenticado precisa provar sessão esperada, hash do código, hash da política efetivamente carregada e conexão; status autenticado precisa provar empresa, vínculo, autenticação, UUID da instância e frescor até 5 segundos. Falha ou timeout permanece travado. Fazer readback de leitura com o adaptador do PR 27, atualizando o escopo confiável para a nova instância e janela. Conferir status e snapshot, nunca transporte bruto.
5. Somente com GO de recuperação do atendimento legado, `op=release`. Nova prova autenticada precisa conservar o UUID observado; o proprietário revalida posse e filho vivo depois da espera, então reanexa polling sem espera entre a última checagem e a liberação. A liberação retoma o comportamento legado: não habilita nova capacidade da Raquel. Sem esse GO, manter hold e escalar.

O recibo só traz epoch, sequência, sucesso, pendência, hold, fase e horário, mais erro fixo em recusa. Não traz destino, texto, segredo, identidade de processo ou configuração. A epoch muda na carga do proprietário, tornando arquivos retidos inertes. Não reenviar automaticamente um comando após queda; reconstruir o estado com o responsável.

## Retorno e NO-GO

Distinguir o recibo de um hold concluído de um hold parcial. Somente `phase=stopped`, `held=true`, recibo fresco e filho comprovadamente parado permitem o retorno Node abaixo. Se o hold falhou em uma etapa intermediária e ficou em `holding` (por exemplo, fechamento HTTP ou espera do filho), hold, respawn e release são recusados; nem a morte posterior do filho promove essa fase. Não há rollback exclusivamente Node pelo mailbox nesse estado: conservar a trava e exigir novo plano autorizado de recuperação do proprietário, incluindo eventual reinício do gateway em janela separada. Não forçar processo nem inventar reset local. `control_failed`, após erro do mailbox, também requer essa recuperação; não é uma confirmação de parada.

Para retorno Node aprovado após hold **concluído**: restaurar apenas os arquivos de código respaldados, conferir hashes e pedir um único respawn com o hash anterior conhecido; exigir as mesmas provas antes da liberação. Se o respawn já criou filho e a prova falhou, não existe segundo spawn automático nem reset do estado: é NO-GO com diagnóstico pelo proprietário e novo plano aprovado. Isso privilegia parada segura em vez de recuperação cega.

Rollback integral para f00d0df inclui adapter e watcher Python e, portanto, exige **reinício autorizado do gateway**; não cabe em rollback exclusivamente da bridge. Restaurar código existente do backup verificado e mover módulos novos para quarentena privada, sem apagar nada, com registro dos hashes; restaurar a configuração não secreta por seu responsável. Usar somente o comando real do supervisor aprovado, nunca sequência inventada. Não manipular sessão nem tentar QR. Código em disco não prova qual módulo o processo carregou.

NO-GO: falta de aprovação separada para instalação/carga; gateway ainda com adapter antigo; revisão/checks pendentes; drift/backup inconclusivos; supervisor desconhecido; mailbox público, sem recibo fresco ou outra epoch; proprietário divergente; fatal/reconnect/shutdown; produtor externo ou efeito em voo não quiescente; listener inesperado; hash divergente; filho sem prova; sessão desconectada/QR; vínculo não comprovado; readback vencido ou recusado; menos tempo do que o necessário ao retorno aprovado. Faltando requisito até 12h de 22/12, transferir a reserva para 23/12, mesmo horário, mantendo os mesmos gates.

Falha de escrita/fsync/replace do mailbox estabelece uma trava `control_failed` e encerra o canal com erro fixo. No shutdown, a task defeituosa é observada e sua falha isolada; a desconexão usa `try/finally` para executar o cleanup soberano mesmo se o encerramento do controle falhar. O erro do recibo não autoriza recuperar ou liberar atendimento automaticamente.

## Evidência sintética e limite da prova

Os testes do controller usam processos falsos, autenticação e HTTP falsos; não executam Node vivo, listener, sessão ou envio. Exercitam fencing anterior à espera, dono divergente, lock de operação, timeout, política no argv imutável, hash/instância/frescor, respawn único e liberação explícita. O mailbox é testado com arquivos sintéticos privados, validade após espera, isolamento de campos e não replay. Os testes do gateway executam os handlers reais com donos sintéticos e impedem criação/conexão durante hold, inclusive quando ele aparece durante uma espera. Suítes existentes de reconexão e erro fatal preservam o comportamento fora de hold. Isso comprova invariantes do código; não mede recuperação real do provedor, entrega de mensagens nem duração de reconexão.


### Regressões da revisão do head 03958f8

F1: o teste Python de ampliação de escopo no mesmo caminho falhou antes da correção (respawn indevidamente aceito), e o teste do loader Node também falhou por aceitar os bytes alterados. A correção fixa bytes/cópia/hash antes do primeiro spawn, revalida antes de respawn e após a última espera, e exige compromisso coincidente no health. Contraprovas adicionais cobrem cópia alterada, permissão de escrita, original ausente, compromisso divergente e alteração durante a prova.

F2: a contraprova usa o mailbox real com escrita de recibo substituída por erro e o disconnect real com processo, sessão HTTP e recursos falsos. Antes, a exceção abortou a desconexão; depois, término do filho, fechamento do log, liberação do lock e marcação de desconexão são exigidos. O encerramento defeituoso estabelece `control_failed` antes do shutdown e não deixa recuperação automática.

F3: falha sintética no fechamento HTTP mantém `holding`, sem sinal nem spawn, e todos os pedidos seguintes são recusados. O roteiro agora restringe o retorno Node a `stopped` e documenta a recuperação autorizada do proprietário para hold parcial.

Validação após as correções: 150 testes Python em sete arquivos pelo runner canônico, cinco testes Node do proprietário, py_compile, node --check, bash -n, gate crítico (nove testes) e diff --check passaram; gitleaks é exigido tanto no staged quanto no novo head antes do push. A integração sintética também confere que o primeiro lançamento do adapter usa a cópia privada e seu hash. Nenhum teste iniciou bridge, processo gerenciado real, sessão ou envio.
