// The audit archive is separate from the disposable gateway caches and STT inputs.
import path from 'node:path';
import fs from 'node:fs';
import { createHash, randomUUID } from 'node:crypto';
import { createInterface } from 'node:readline';
import { execFile } from 'node:child_process';

const EXTENSIONS = new Map(Object.entries({
  'application/pdf': '.pdf', 'application/msword': '.doc',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': '.docx',
  'application/vnd.ms-excel': '.xls',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': '.xlsx',
  'application/vnd.ms-powerpoint': '.ppt',
  'application/vnd.openxmlformats-officedocument.presentationml.presentation': '.pptx',
  'application/zip': '.zip', 'application/octet-stream': '.bin', 'text/plain': '.txt', 'text/csv': '.csv',
  'image/jpeg': '.jpg', 'image/png': '.png', 'image/webp': '.webp', 'image/gif': '.gif', 'image/heic': '.heic',
  'video/mp4': '.mp4', 'video/quicktime': '.mov', 'video/webm': '.webm', 'video/x-matroska': '.mkv',
  'video/3gpp': '.3gp', 'audio/ogg': '.ogg', 'audio/opus': '.opus', 'audio/mpeg': '.mp3',
  'audio/mp4': '.m4a', 'audio/aac': '.aac', 'audio/wav': '.wav', 'audio/webm': '.webm',
}));
const TYPES = ['document', 'image', 'audio', 'ptt', 'video', 'sticker'];
const quietLogger = { trace() {}, debug() {}, info() {}, warn() {}, error() {}, child() { return this; } };
class MediaFailure extends Error {}
const refuse = (reason) => { throw new MediaFailure(reason); };

export function auditMediaOptions({ directory, maxBytes = 25 * 1024 * 1024 }) {
  const limit = Number(maxBytes);
  if (!directory || !Number.isSafeInteger(limit) || limit <= 0) refuse('invalid_config');
  return Object.freeze({ directory: path.resolve(directory), maxBytes: limit });
}

// Check every component, not just the leaf: recursive mkdir follows symlinks.
function privateDirectory(directory) {
  let current = path.parse(directory).root;
  for (const part of directory.slice(current.length).split(path.sep).filter(Boolean)) {
    current = path.join(current, part);
    try { fs.mkdirSync(current, { mode: 0o700 }); } catch (e) { if (e.code !== 'EEXIST') throw e; }
    if (!fs.lstatSync(current).isDirectory()) refuse('unsafe_directory');
  }
  const fd = fs.openSync(directory, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW | fs.constants.O_DIRECTORY);
  try { fs.fchmodSync(fd, 0o700); } finally { fs.closeSync(fd); }
}

function readReceipt(file) {
  const fd = fs.openSync(file, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW);
  try {
    if (!fs.fstatSync(fd).isFile()) refuse('unsafe_receipt');
    const data = fs.readFileSync(fd, 'utf8');
    return data ? JSON.parse(data) : {};
  } finally { fs.closeSync(fd); }
}

function completeReceipt(file, record) {
  const temporary = `${file}.${randomUUID()}.tmp`;
  try {
    fs.writeFileSync(temporary, JSON.stringify(record), { flag: 'wx', mode: 0o600 });
    fs.renameSync(temporary, file);
  } finally { fs.rmSync(temporary, { force: true }); }
}

async function knownRecords(auditPath) {
  const records = new Map();
  const stream = fs.createReadStream(auditPath, { encoding: 'utf8' });
  try {
    for await (const line of createInterface({ input: stream, crlfDelay: Infinity })) {
      try {
        const r = JSON.parse(line);
        if (r.eventKind === 'media.saved' || String(r.id || '').endsWith(':t')) records.set(JSON.stringify([r.chatId, r.id]), r);
      } catch { /* Old malformed/partial audit lines are not media receipts. */ }
    }
  } catch (e) { if (e.code !== 'ENOENT') throw e; }
  return records;
}

function description(content) {
  const type = TYPES.find((t) => content?.[`${t}Message`]);
  return type ? { type: type === 'ptt' ? 'audio' : type, item: content[`${type}Message`] } : null;
}

function metadata(item) {
  const mimetype = String(item.mimetype || 'application/octet-stream').split(';')[0].trim().toLowerCase();
  if (!EXTENSIONS.has(mimetype)) refuse('unsupported_mimetype');
  const fileName = String(item.fileName || '');
  if (Buffer.byteLength(fileName) > 255 || /[\x00-\x1f\x7f/\\]/.test(fileName) || fileName.includes('..')) refuse('invalid_filename');
  return { mimetype, fileName };
}

async function saveStream({ msg, item, file, directory, maxBytes, download }) {
  const declared = item.fileLength == null ? 0 : Number(item.fileLength);
  if (!Number.isSafeInteger(declared) || declared < 0) refuse('invalid_size');
  if (declared > maxBytes) refuse('size_limit');
  const temporary = path.join(directory, `.${randomUUID()}.part`);
  let fd, stream, reserved = false, size = 0;
  try {
    stream = await download(msg, 'stream', {}, { logger: quietLogger });
    privateDirectory(directory); // A replaced directory must be rejected after network I/O too.
    fd = fs.openSync(temporary, 'wx', 0o600);
    for await (const chunk of stream) {
      const buffer = Buffer.from(chunk);
      if (buffer.length > maxBytes - size) refuse('size_limit');
      let written = 0;
      while (written < buffer.length) written += fs.writeSync(fd, buffer, written, buffer.length - written);
      size += buffer.length;
    }
    if (size === 0) refuse('empty_stream');
    if (item.fileLength != null && size !== declared) refuse('size_mismatch');
    fs.fsyncSync(fd);
    fs.closeSync(fd); fd = undefined;
    privateDirectory(directory);
    // Reserve the final name exclusively, so rename can replace only our own empty slot.
    fs.closeSync(fs.openSync(file, 'wx', 0o600)); reserved = true;
    fs.renameSync(temporary, file); reserved = false;
    return size;
  } finally {
    stream?.destroy?.();
    if (fd !== undefined) fs.closeSync(fd);
    fs.rmSync(temporary, { force: true });
    if (reserved) fs.rmSync(file, { force: true });
  }
}

export function localAudioTranscriber(script) {
  return (file, auditPath, record) => new Promise((resolve, reject) => {
    execFile('/usr/bin/python3', [script, file, auditPath, JSON.stringify(record)],
      { timeout: 750000, maxBuffer: 1024, windowsHide: true }, (error) => {
        if (error) return reject(error);
        // The deployed script exits zero even on ffmpeg/Whisper failure. PR #36's
        // content-free status is the subprocess result contract, never stdout/text.
        try {
          const status = fs.readFileSync(path.join(path.dirname(file), 'transcribe.log'), 'utf8');
          if (!/status=ok\s*$/.test(status)) return reject(new Error('transcription_failed'));
          resolve();
        } catch { reject(new Error('transcription_status_unavailable')); }
      });
  });
}

async function transcribeCopy({ record, directory, auditPath, transcribe }) {
  // The existing transcriber deletes its input. Never give it the retained attachment.
  privateDirectory(directory);
  const temporary = fs.mkdtempSync(path.join(directory, '.stt-'));
  const input = path.join(temporary, `input${path.extname(record.mediaPath)}`);
  try {
    fs.copyFileSync(record.mediaPath, input, fs.constants.COPYFILE_EXCL);
    fs.chmodSync(input, 0o600);
    await transcribe(input, auditPath, { ...record, id: record.id.slice(0, -2), messageType: 'media', eventKind: undefined });
  } finally { fs.rmSync(temporary, { recursive: true, force: true }); }
}

/** One archive operation per (chat, id), shared by admitted upserts and gateway extraction.
 * Receipts survive restarts; a pending receipt is deliberately never retried automatically.
 * guardAudio/audioOff are optional wrapper capabilities; the stock Baileys has neither.
 */
export function createReadonlyMediaAudit({ options, auditPath, append, enabled = true,
  groupAllowed = () => false, transcribe, guardAudio = (fn) => fn, audioOff = () => false,
  log = (status) => console.log('[bridge] audit media:', status) }) {
  const active = new Map(), transcriptions = new Map(), completed = new Set();
  let known;
  const records = () => (known ||= knownRecords(auditPath));
  const appendRecord = async (record) => {
    const ids = await records();
    const key = JSON.stringify([record.chatId, record.id]);
    if (ids.has(key)) return;
    if (!append(record)) refuse('audit_unavailable');
    ids.set(key, record);
  };
  const archive = async (msg, media, download) => {
    const chatId = String(msg.key?.remoteJid || '');
    const id = String(msg.key?.id || '');
    const isGroup = chatId.endsWith('@g.us');
    if (!id || id.length > 256 || !chatId) return null;
    let record = { ts: new Date().toISOString(), id: `${id}:m`, accountKey: 'default',
      fromMe: Boolean(msg.key?.fromMe), chatId, senderId: msg.key?.participant || chatId, isGroup,
      messageType: 'protocol', mediaType: media.type, body: '', eventKind: 'media.saved',
      fileName: '', mimetype: '', status: 'failed' };
    let receipt;
    try {
      const previous = (await records()).get(JSON.stringify([chatId, `${id}:m`]));
      if (previous) return { record: previous, fresh: false };
      privateDirectory(options.directory);
      const digest = createHash('sha256').update(JSON.stringify([chatId, id])).digest('hex');
      const stem = `${id.replace(/[^A-Za-z0-9_-]/g, '').slice(0, 64) || 'media'}-${digest}`;
      const candidate = path.join(options.directory, `${stem}.json`);
      try { fs.closeSync(fs.openSync(candidate, 'wx', 0o600)); } catch (e) {
        if (e.code !== 'EEXIST') throw e;
        const previous = readReceipt(candidate);
        if (previous.id) await appendRecord(previous);
        return { record: previous.id ? previous : null, fresh: false };
      }
      receipt = candidate;
      Object.assign(record, metadata(media.item));
      if (media.type === 'audio' && audioOff()) refuse('audio_disabled');
      const file = path.join(options.directory, `${stem}${EXTENSIONS.get(record.mimetype)}`);
      const size = await saveStream({ msg, item: media.item, file, ...options, download });
      Object.assign(record, { status: 'saved', mediaPath: file, size });
    } catch (error) {
      record.reason = error instanceof MediaFailure ? error.message : 'download_or_storage_failed';
    }
    if (receipt) completeReceipt(receipt, record);
    await appendRecord(record);
    log({ type: media.type, status: record.status, size: record.size || 0 });
    return { record, fresh: true };
  };
  // Archive policy/storage failures never consume the recovery breaker's budget.
  const guardedDownload = (download) => async (...args) => {
    let stream;
    await guardAudio(async () => { stream = await download(...args); })();
    if (!stream) throw new Error('audio_download_failed');
    return {
      async *[Symbol.asyncIterator]() {
        try { yield* stream; } catch (error) {
          await guardAudio(() => { throw error; })();
          throw error;
        }
      },
      destroy() { stream.destroy?.(); },
    };
  };
  const scheduleTranscription = async (record) => {
    if (!record || record.status !== 'saved' || record.fromMe || !transcribe || audioOff()) return;
    const key = JSON.stringify([record.chatId, record.id]);
    const transcriptKey = JSON.stringify([record.chatId, `${record.id.slice(0, -2)}:t`]);
    if (completed.has(key) || transcriptions.has(key) || (await records()).has(transcriptKey)) return;
    const job = Promise.resolve().then(guardAudio(async () => {
      await transcribeCopy({ record, directory: options.directory, auditPath, transcribe });
    })).catch(() => log({ type: 'audio', status: 'transcription_failed' }))
      .finally(() => { completed.add(key); transcriptions.delete(key); });
    transcriptions.set(key, job);
  };
  function capture(msg, content, download) {
    const media = description(content);
    if (!enabled || !media || !isRetainableMessage(msg)
        || (String(msg.key?.remoteJid || '').endsWith('@g.us') && !groupAllowed(msg))) return Promise.resolve(null);
    const key = JSON.stringify([msg.key?.remoteJid, msg.key?.id]);
    if (active.has(key)) return active.get(key);
    const job = Promise.resolve().then(async () => {
      const { record } = await archive(msg, media, media.type === 'audio' ? guardedDownload(download) : download);
      if (media.type === 'audio') await scheduleTranscription(record);
      return record;
    }).catch(() => { log({ type: media.type, status: 'failed' }); return { status: 'failed' }; })
      .finally(() => active.delete(key));
    active.set(key, job);
    return job;
  }
  capture.flushTranscriptions = async () => { await Promise.all([...transcriptions.values()]); };
  return capture;
}

// Call only after normal intake admission. History has its own cancellable recovery
// owner; this archive consumes upserts only, never history responses (ON_DEMAND too).
export function isRetainableMessage(msg) {
  let content = msg?.message;
  for (let depth = 0; depth < 8 && content; depth++) {
    if (content.ephemeralMessage || content.viewOnceMessage || content.viewOnceMessageV2
        || content.viewOnceMessageV2Extension) return false;
    if (Object.values(content).some(value => value?.viewOnce || value?.contextInfo?.expiration > 0)) return false;
    content = content.documentWithCaptionMessage?.message;
  }
  return true;
}
