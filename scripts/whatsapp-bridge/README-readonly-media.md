# Read-only attachment archive

The read-only audit archives documents, images, audio, video and stickers from
upserts admitted by the normal bridge intake through the existing Baileys socket.
DM and group policy, owner/self-chat and allowlist gates run before retention.
History sync (including ON_DEMAND) belongs exclusively to the existing cancellable
recovery module and never starts archive work. Ephemeral/view-once messages,
including nested envelopes and expiration context, are never archived. Disabling the read-only audit
also disables this archive. No session or authentication change is required.

Pass `--audit-media-dir /private/absolute/directory` to choose storage (default:
`readonly-media` inside the selected session directory), and
`--audit-media-max-bytes 26214400` to choose the per-file limit (default 25 MiB).
Directory components must be actual directories, without symlinks; on macOS use
the resolved path rather than a system temporary-directory symlink. The archive
leaf is mode 0700 and files/receipts are 0600. Deployment must keep the directory
and its ancestors under trusted ownership; pathname checks do not protect
against a concurrent directory replacement by another process of the same user.

The filename uses a sanitized message ID, a hash of chat plus ID, and an extension
from the validated MIME allowlist. Sender-provided filenames remain metadata;
path separators, `..`, control characters and names over 255 bytes are refused.
Declared and streamed size limits apply before bytes exceeding the limit are
written; empty streams and any mismatch with a declared length are refused. Files are written exclusively to temporary files, flushed and renamed
atomically; errors remove partial files. Downloads run as streams, without a
second socket or connection. Archive diagnostics contain type, size and status.

Each attachment adds one JSONL row with `id: "<message-id>:m"`,
`eventKind: "media.saved"`, `messageType: "protocol"`, empty `body`, and the
original `chatId`, `senderId`, `fromMe`, `accountKey`, timestamp and real `isGroup`.
A successful row includes `status: "saved"`, `mediaPath`, `fileName`, `mimetype`
and `size`; failures use `status: "failed"` and a generic `reason`. MIME validation
is a metadata allowlist, not inspection or validation of the file contents.
Existing message/update/transcript rows are unchanged. Consumers should use
`status` to distinguish a saved attachment from a failure receipt.

Deduplication is by chat and message ID, across upsert deliveries, extraction
and restarts. The JSONL row and private sidecar receipt prevent repeat download
and repeat `:m` append; failed attempts are also final. Empty receipts denote an
in-flight or interrupted attempt and are deliberately not retried automatically.
A crash can leave an empty receipt or an orphan temporary file; investigate in a
maintenance window before any manual retry. Do not delete receipts to force a
retry while a bridge is running. Moving storage still consults the existing
JSONL first. Parallel independent bridges writing the same JSONL are unsupported.

`WHATSAPP_AUDIT_AUDIO_DIR` retains its existing role as transcription opt-in;
the durable archive location is now selected by the flags above. The same local
`whatsapp_audio_transcribe_audit.py` receives a disposable 0600 copy, preserving
the archive even though that script deletes its input. The existing wrapper's
optional `safe`/`audioOff` capabilities guard audio network failures and local
transcription failures, including group audio. Policy rejection (MIME, name,
size) and storage failures remain archive outcomes and never spend its budget.
STT runs in the background, outside extraction and the normal message batch.
A zero subprocess exit requires the companion script's `status=ok` log contract;
`status=failed` and missing status count as transcription failures.
Re-delivered saved audio lacking `:t` schedules STT without redownloading;
a transcript already recorded or attempted in this process is not repeated. This change does not modify or reset that breaker.
When permanently disabled, audio work stops until bridge restart; document,
image and video capture continues. Stock Baileys has no such wrapper capability.
Transcription subprocess output is captured and its temporary log is removed.
The companion transcriber log fix must be installed separately for diagnostics
outside this bridge's disposable transcription directories.

Old metadata-only documents cannot be recovered from the audit alone: their
media key was not retained. A historical row is not a request to redownload;
only a newly delivered full media message can supply the necessary payload.
Archive retention/deletion remains an operator responsibility; it is not a
backup, and does not make private content safe to share.

Run the bridge contracts with `node --test scripts/whatsapp-bridge/*.test.mjs`.
Fixtures are generated synthetic bytes and never connect to WhatsApp. The
owned-child restart proof is
`tests/gateway/test_whatsapp_owned_bridge_restart.py`, run via
`scripts/run_tests.sh` with an isolated `HERMES_HOME` and runtime directory.

In managed mode set these fields under `platforms.whatsapp.extra` (the adapter's
platform configuration), for example:

```yaml
audit_media_dir: /private/absolute/profile-archive
audit_media_max_bytes: 26214400
readonly_audit_path: /private/absolute/profile-audit.jsonl
audit_audio_transcribe: true
```

Relative paths resolve against the owning profile. Defaults are the selected
session's `readonly-media` / `readonly-messages.jsonl`, 25 MiB, and STT off unless
the owning profile explicitly opts in. Legacy `WHATSAPP_READONLY_AUDIT_PATH`,
`WHATSAPP_READONLY_AUDIT_ENABLED` and `WHATSAPP_AUDIT_AUDIO_DIR` are resolved through
the profile secret scope; a secondary never inherits the launch profile's values.
The adapter passes both archive CLI flags on every managed spawn. Archive paths,
limits, audit settings and local JS module hashes enter the adoption fingerprint.
The retained archive is copied into the existing disposable cache for delivery;
an archive refusal does not suppress the normal media download fallback.
