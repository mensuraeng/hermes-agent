# Conferência do porte e retorno isolado

O commit de código conferido foi `439638f57ce05a42e84bed1be783c7c9a4a0d468`,
descendente direto da instalação preservada. A documentação posterior não altera
runtime. A conferência integral do workflow permanece com o coordenador no Surface,
no SHA final exato. Os números da revisão do PR original não são resultados deste porte.

A suíte de conferência do módulo no Mac terminou com **72 passes, zero falhas e
zero skips**: 32 de arquivos de áudio, 24 de recusa e deduplicação, 2 de distinção
entre arquivo e `VOICE`, 8 de preservação de `VOICE` e **6 contratos de rollback**.
Usou runner oficial, extra `messaging`, ambiente PM recém-construído com os locks
desta base, dois workers e perfis temporários. Os comandos literais estão em
`../surface-workflow-commands.md`. Nenhuma barreira adicional entrou neste porte.

A rotina `rehearse_telegram_audio_rollback.py` usa clone temporário e estado de
controle. Parte de `f00d0df`, cria arquivo frio e hashes, aplica o candidato, cria
um envelope misto pendente e confirma recusa de retorno sem modificar o banco.
Uma transição de controle libera a conferência de restauração; não representa
execução real da fila. A execução real de FIFO e retenção de origens/mídia pertence
aos dois contratos de drenagem incluídos nos seis contratos acima.

Depois preserva o estado candidato separadamente, remove banco/sidecars e mídia,
restaura o arquivo frio, compara SHA256 de cada arquivo e volta ao `f00d0df` exato.
Não abriu gateway, não acessou perfil vivo e não guardou áudio ou mensagem real.
O diretório temporário é removido ao concluir. Saída obtida:

```json
{
  "archive_sha256": "6772f877aa4fc994c55ac23cca5400d09b93904e517eca6aaa04edd5e24c7501",
  "baseline_commit_restored": "f00d0df125db6873dd3fc11807d06f2e1e1cb2c2",
  "candidate_commit": "439638f57ce05a42e84bed1be783c7c9a4a0d468",
  "candidate_snapshot_separate": true,
  "checker_read_only": true,
  "live_gateway_accessed": false,
  "pending_mixed_blocked": true,
  "profiles": 1,
  "restored_files": 3,
  "restored_hashes_match": true,
  "result": "PASS"
}
```

Comando de reprodução no checkout do SHA a conferir, com Python isolado:

```bash
"$PYTHON" docs/deploy/evidence/rehearse_telegram_audio_rollback.py
```

Critérios: `PASS`, três arquivos restaurados com hashes iguais, pendência mista
bloqueada, checker somente leitura, snapshot candidato separado e commit baseline
exato. O SHA do arquivo frio varia por execução, pois o formato tar inclui
metadados temporais; igualdade dentro da mesma execução é a propriedade conferida.
Essa prova não afirma comportamento de produção, acesso ao provedor ou reversão
de efeitos externos. Restauração após tráfego real exige reconciliação própria.

Conferências estáticas: Ruff passou nos arquivos Python do porte e da rotina
isolada; o ratchet de saúde contra a base preservada terminou com zero bloqueios
e zero avisos. As quatro aberturas SQLite da rotina têm exceção documentada por
operarem somente em diretório temporário sem proprietário vivo. A busca editorial
no roteiro e nas evidências terminou sem ocorrências. A sintaxe Bash do roteiro
passou em `bash -n`.
