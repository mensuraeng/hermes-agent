# Preservação da instalação

Branch remoto: `preservation/installed-f00d0df`.
Commit: `f00d0df125db6873dd3fc11807d06f2e1e1cb2c2`.
Base comum: `a6d60eda2aa6d0bf59189a79647ca8e35600a141`.

Bundle incremental criado a partir dos objetos Git locais, sem checkout ou escrita na instalação. Contém os 22 commits abaixo e exige a base comum. `git bundle verify` confirmou integridade e referência.

Arquivo privado preservado em `/Users/aguiaralexandre/orca/artifacts/hermes-agent-preservation/installed-f00d0df.bundle`.
SHA256: `c1dab6df351369dd98ef3ba8e8220ff054da92aece0b93303204c9c6a5f5828c`.

Comandos de reprodução em um clone de trabalho:

```bash
git bundle verify /caminho/installed-f00d0df.bundle
git fetch /caminho/installed-f00d0df.bundle preservation/installed-f00d0df:preservation/installed-f00d0df
git rev-parse preservation/installed-f00d0df
```

O comparador `git cherry 490618ccc68f62842014c8fa5c2f566800dc9993 f00d0df125db6873dd3fc11807d06f2e1e1cb2c2` marcou os 22 com `+`: nenhum equivalente por patch-id no candidato original. Isso não exclui equivalência semântica de trechos; ela não foi afirmada. No novo branch todos são ancestrais preservados integralmente.

| SHA | Assunto |
|---|---|
| `63aa6a3ae992cbace14b6e367576b84f9f28ab74` | carry: restore Sunburst GPT Image 2.5 route |
| `3da3ea1b1bc8d7c3ec597dbbfd1938610ec2a2b3` | carry: retain WhatsApp read-only audit bridge |
| `3c7b71090c1c348d67096ab3a4814df689948f3f` | carry: GPT Image 2.6 Sunburst default, 2.5 legacy, fail-closed unknown Sunburst |
| `fb2ab5d1f0113b65fa307439fec7b2d245b9fe59` | carry: guard Claude Code Keychain mirror against security stdin truncation (#123184) |
| `37579e76409a653aef875b86c1f029b88f054d92` | carry(cron): teto do ledger de execucoes configuravel, padrao 300.000 |
| `3934035ab76ed4fac24d938e998c099303dcbf1a` | carry(arco): registra grupo novo do dono e migração para liberação automática |
| `64f6f433a8037c0ebd23d24d4d12dcfa1743f51f` | carry(arco): captura grupo também pela 1a mensagem do dono |
| `abd62196c50935dd2c65c059d3b7120b32a9b198` | carry(gateway): FIFO recusa mídia ilegível, shutdown watchdog do loop principal e interrupt tolerante |
| `da74f2bf5233983dd89fbd9514fd7dd0bed4f0b0` | carry(whatsapp): trava de envio a grupos, espelho no Telegram e ritmo por grupo (Raquel, MENSURA) |
| `27e4ea8c26ea6ba808de3feca0503c98a01c7fc1` | whatsapp groups: every gate at every entry point (review 1: F1-F4, F8, F9) |
| `b47d3372cd350aa8345230281a743366e10a0a98` | whatsapp groups: review 2 (F3 courtesy allowlist, F4 tick reservation, F8 standalone policy from root env) |
| `656d1f848e25e2982207ef291ab73b5516dc925b` | whatsapp groups: review 3 (A unicode content never courtesy, C one batch per group per tick for the same owner) |
| `2ca072b556039831873c9ff102ea3656e87a4318` | whatsapp groups: review 8 (log raquel_grupos provenance at plugin discovery) |
| `d05b86e924fa04af5775569a7913f0820e5c7fcc` | raquel_grupos: registro de procedência com pid= do processo (liga a linha ao PID servido; linhas de CLI e cron não contam) |
| `f5712db4a6a2c623924f856d61291819f01e4744` | raquel_grupos: logs INFO sem PII (prefixo raquel_grupos:) para mensagem roteada, readback concluído com status e cópia 58 confirmada |
| `4ce7142bd7d4ead636bab5051c1d0a1ec49761db` | Revisão 9 (Raquel nos grupos): procedência também em state/raquel_grupos_procedencia.json (0600, por PID vivo, troca atômica), que não gira com o agent.log |
| `d191bcf5e42249fedab397f044704a67350ca34c` | raquel_grupos: estado de procedência com merge sob flock, sem sobrescrever corrompido, teto 32 com o gateway primeiro |
| `edda22cae55db95c79dd8e5ec911edbaea6a4a78` | raquel_grupos: trava do estado de procedência não bloqueante |
| `1cb6532f8b73931456935c0e9a7efb846e8a4f7f` | raquel_grupos: toda abertura do estado e da trava validada (O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC + fstat) |
| `e089fb1700f904d9c40d0841163c90c9c23e3b5d` | Raquel grupos: fim da conversa aos 15 min sem mensagem nova (era 30) |
| `ebc9254b54cb28286b24d2053931d6d7a3c904ac` | Revisão 15: dupla checagem pela Amy e conduta determinística nos grupos da Raquel |
| `f00d0df125db6873dd3fc11807d06f2e1e1cb2c2` | fix(gateway): filter ACP receipts in the store on shutdown |

O porte usa três commits da funcionalidade original, adaptados às APIs instaladas: origem por anexo, opt-out de arquivo, limite de duração, recusa sem duplicação e verificador de rollback. Não requer dependência nova dos milhares de commits divergentes. Foram mantidas as estruturas de eventos e envelopes instaladas; o campo `media_message_types` é a extensão mínima para preservar a origem por anexo. A alteração de buffer de mídia nativa foi omitida porque esse módulo não existe nesta base. Nenhuma mudança em locks de dependências.
