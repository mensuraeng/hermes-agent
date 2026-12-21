/** Maintenance-only write-ahead preservation. No replay and no transport. */
import { constants as C, lstatSync, realpathSync, openSync, fstatSync,
  readSync, writeSync, fsyncSync, closeSync, unlinkSync, renameSync } from 'node:fs';
import path from 'node:path';
import { createHash, randomBytes } from 'node:crypto';

const LIMIT = 32 * 1024 * 1024;
const FRAME_LIMIT = 256 * 1024;
const INITIAL = '0'.repeat(64);
const denied = () => new Error('queue_preservation_denied');
const hash = text => createHash('sha256').update(text).digest('hex');

function privateStat(stat, directory = false) {
  if ((directory ? !stat.isDirectory() : !stat.isFile()) || stat.uid !== process.getuid()
      || (stat.mode & 0o077) || (!directory && stat.nlink !== 1)) throw denied();
}

function exists(filename) {
  try { lstatSync(filename); return true; }
  catch (error) { if (error.code === 'ENOENT') return false; throw denied(); }
}

function syncDirectory(directory) {
  const fd = openSync(directory, C.O_RDONLY | C.O_DIRECTORY | C.O_NOFOLLOW);
  try { fsyncSync(fd); } finally { closeSync(fd); }
}

function writeAll(fd, bytes) {
  let offset = 0;
  while (offset < bytes.length) {
    const n = writeSync(fd, bytes, offset, bytes.length - offset);
    if (!n) throw denied();
    offset += n;
  }
}

function readPrivate(fd, filename, limit) {
  const info = fstatSync(fd), named = lstatSync(filename);
  privateStat(info); privateStat(named);
  if (info.dev !== named.dev || info.ino !== named.ino || info.size > limit) throw denied();
  const buffer = Buffer.alloc(info.size);
  let offset = 0;
  while (offset < buffer.length) {
    const n = readSync(fd, buffer, offset, buffer.length - offset, offset);
    if (!n) throw denied();
    offset += n;
  }
  return buffer;
}

function readOwner(filename) {
  const fd = openSync(filename, C.O_RDONLY | C.O_NOFOLLOW | C.O_NONBLOCK);
  try {
    const owner = JSON.parse(readPrivate(fd, filename, 512).toString('utf8'));
    if (owner.version !== 1 || !Number.isSafeInteger(owner.pid) || owner.pid < 1
        || !/^[a-f0-9]{64}$/.test(owner.nonce) || Object.keys(owner).length !== 3) throw denied();
    return owner;
  } finally { closeSync(fd); }
}

function createExclusive(filename) {
  return openSync(filename, C.O_RDWR | C.O_NOFOLLOW | C.O_CREAT | C.O_EXCL, 0o600);
}

function sameInode(fd, filename) {
  const info = fstatSync(fd), named = lstatSync(filename);
  privateStat(info); privateStat(named);
  if (info.dev !== named.dev || info.ino !== named.ino) throw denied();
}

/** Offline operator action only. Never called by bootstrap or automatic retry.
 * A dead owner's lock is quarantined, not deleted. Partial initialization,
 * pending commits and divergent history still require separate reconciliation.
 */
export function recoverArchiveWriter(directory, { authorized, expectedOwner } = {}) {
  let guard;
  const mutex = path.join(directory, 'queue-archive.recovery');
  try {
    if (authorized !== true || !path.isAbsolute(directory) || realpathSync(directory) !== directory) throw denied();
    privateStat(lstatSync(directory), true);
    guard = createExclusive(mutex);
    writeAll(guard, Buffer.from('EXPLICIT_RECOVERY\n')); fsyncSync(guard); syncDirectory(directory);
    const lock = path.join(directory, 'queue-archive.writer');
    const owner = readOwner(lock);
    if (!expectedOwner || owner.pid !== expectedOwner.pid || owner.nonce !== expectedOwner.nonce
        || owner.version !== expectedOwner.version) throw denied();
    try { process.kill(owner.pid, 0); throw denied(); }
    catch (error) { if (error.code !== 'ESRCH') throw denied(); }
    const quarantine = path.join(directory, `queue-archive.writer-recovered.${owner.nonce}`);
    if (exists(quarantine)) throw denied();
    // The recovery guard blocks new constructors; an existing live owner was
    // refused above. PID reuse deliberately requires manual reconciliation.
    renameSync(lock, quarantine); syncDirectory(directory);
    return { state: 'writer_quarantined', history_modified: false };
  } catch { throw denied(); }
  finally {
    if (guard !== undefined) {
      try { sameInode(guard, mutex); unlinkSync(mutex); syncDirectory(directory); }
      finally { closeSync(guard); }
    }
  }
}

export class QueueArchive {
  constructor(directory, { checkpoint = () => {} } = {}) {
    this.failed = false;
    this.fd = undefined;
    this.checkpoint = checkpoint;
    try {
      if (!path.isAbsolute(directory) || realpathSync(directory) !== directory) throw denied();
      this.directory = directory;
      this.filename = path.join(directory, 'queue-archive.jsonl');
      this.commitname = path.join(directory, 'queue-archive.commits');
      this.pendingname = path.join(directory, 'queue-archive.pending');
      this.lockname = path.join(directory, 'queue-archive.writer');
      this.recoveryname = path.join(directory, 'queue-archive.recovery');
      this.checkDirectory();
      if (exists(this.recoveryname)) throw denied();
      this.lockfd = createExclusive(this.lockname);
      this.owner = {version: 1, pid: process.pid, nonce: randomBytes(32).toString('hex')};
      writeAll(this.lockfd, Buffer.from(JSON.stringify(this.owner)));
      fsyncSync(this.lockfd); syncDirectory(directory);
      if (exists(this.recoveryname) || exists(this.pendingname)) throw denied();
      const haveData = exists(this.filename), haveCommit = exists(this.commitname);
      if (haveData !== haveCommit) throw denied();
      if (haveData) {
        this.fd = openSync(this.filename, C.O_RDWR | C.O_APPEND | C.O_NOFOLLOW | C.O_NONBLOCK);
        this.commitfd = openSync(this.commitname, C.O_RDWR | C.O_APPEND | C.O_NOFOLLOW | C.O_NONBLOCK);
      } else {
        this.fd = createExclusive(this.filename); fsyncSync(this.fd);
        this.commitfd = createExclusive(this.commitname);
        writeAll(this.commitfd, this.commitFrame({sequence: 0, digest: INITIAL, bytes: 0}));
        fsyncSync(this.commitfd); syncDirectory(directory);
      }
      const state = this.validate();
      this.sequence = state.sequence;
      this.digest = state.digest;
      this.bytes = state.bytes;
    } catch {
      try { this.close(); } catch { /* Preserve an unverified lock for reconciliation. */ }
      throw denied();
    }
  }

  checkDirectory() {
    if (realpathSync(this.directory) !== this.directory) throw denied();
    privateStat(lstatSync(this.directory), true);
  }

  validate() {
    this.checkDirectory();
    sameInode(this.lockfd, this.lockname);
    if (exists(this.pendingname) || exists(this.recoveryname)) throw denied();
    const buffer = readPrivate(this.fd, this.filename, LIMIT);
    const text = buffer.toString('utf8');
    if (text && !text.endsWith('\n')) throw denied();
    let sequence = 0, digest = INITIAL;
    for (const line of text.split('\n').slice(0, -1)) {
      if (Buffer.byteLength(line) > FRAME_LIMIT) throw denied();
      const frame = JSON.parse(line);
      const { checksum, ...record } = frame;
      if (record.sequence !== ++sequence || record.previous !== digest
          || !['message', 'delivery'].includes(record.kind) || record.version !== 1
          || !record.event || typeof record.event !== 'object' || Array.isArray(record.event)
          || checksum !== hash(JSON.stringify(record))) throw denied();
      digest = checksum;
    }
    const state = { sequence, digest, bytes: buffer.length };
    const committed = readPrivate(this.commitfd, this.commitname, 2 * LIMIT).toString('utf8');
    if (!committed.endsWith('\n')) throw denied();
    let last, expected = 0;
    for (const line of committed.split('\n').slice(0, -1)) {
      if (Buffer.byteLength(line) > 512) throw denied();
      const frame = JSON.parse(line), {checksum, ...record} = frame;
      if (Object.keys(record).length !== 4 || record.version !== 1 || record.sequence !== expected++
          || !Number.isSafeInteger(record.bytes) || record.bytes < 0 || record.bytes > LIMIT
          || !/^[a-f0-9]{64}$/.test(record.digest) || checksum !== hash(JSON.stringify(record))
          || (!last && (record.digest !== INITIAL || record.bytes !== 0))
          || (last && record.bytes <= last.bytes)) throw denied();
      last = record;
    }
    if (!last || last.sequence !== state.sequence || last.digest !== state.digest || last.bytes !== state.bytes) throw denied();
    return state;
  }

  commitFrame(state) {
    const record = {version: 1, ...state};
    return Buffer.from(JSON.stringify({...record, checksum: hash(JSON.stringify(record))}) + '\n');
  }

  append(kind, event) {
    try {
      if (this.failed || this.appending || !['message', 'delivery'].includes(kind)) throw denied();
      this.appending = true;
      const current = this.validate();
      if (current.sequence !== this.sequence || current.digest !== this.digest || current.bytes !== this.bytes) throw denied();
      // Own the payload before the durable approval point; caller mutation cannot alter it.
      const snapshot = JSON.parse(JSON.stringify(event));
      if (this.failed || !snapshot || typeof snapshot !== 'object' || Array.isArray(snapshot)) throw denied();
      const record = { version: 1, sequence: this.sequence + 1, previous: this.digest, kind, event: snapshot };
      const checksum = hash(JSON.stringify(record));
      const bytes = Buffer.from(JSON.stringify({ ...record, checksum }) + '\n');
      if (bytes.length > FRAME_LIMIT || this.bytes + bytes.length > LIMIT) throw denied();
      const target = {sequence: this.sequence + 1, digest: checksum, bytes: this.bytes + bytes.length};
      let intent;
      try {
        intent = createExclusive(this.pendingname);
        writeAll(intent, this.commitFrame(target)); this.checkpoint('intent_written');
        fsyncSync(intent); this.checkpoint('intent_synced');
        syncDirectory(this.directory); this.checkpoint('intent_directory_synced');
      } finally { if (intent !== undefined) closeSync(intent); }
      writeAll(this.fd, bytes); this.checkpoint('data_written');
      fsyncSync(this.fd); this.checkpoint('data_synced');
      writeAll(this.commitfd, this.commitFrame(target)); this.checkpoint('commit_written');
      fsyncSync(this.commitfd); this.checkpoint('commit_synced');
      syncDirectory(this.directory); this.checkpoint('commit_directory_synced');
      // Both logs are durable before clearing intent. A failed/interrupted
      // commit leaves the intent and requires explicit reconciliation on open.
      unlinkSync(this.pendingname); this.checkpoint('intent_cleared');
      syncDirectory(this.directory); this.checkpoint('commit_complete');
      this.sequence += 1;
      this.digest = checksum;
      this.bytes += bytes.length;
    } catch {
      this.failed = true; // A partial write is never truncated or silently repaired.
      throw denied();
    } finally { this.appending = false; }
  }

  proof() {
    try {
      if (this.failed || this.appending) throw denied();
      const current = this.validate();
      if (current.sequence !== this.sequence || current.digest !== this.digest || current.bytes !== this.bytes) throw denied();
      return { state: 'preserving_only', durable: true, records: this.sequence,
        chain_sha256: this.digest, bytes: this.bytes, transport_enabled: false, replay_enabled: false };
    } catch {
      this.failed = true;
      return { state: 'failed', durable: false, transport_enabled: false, replay_enabled: false };
    }
  }

  close() {
    this.failed = true;
    for (const key of ['fd', 'commitfd']) {
      if (this[key] !== undefined) { closeSync(this[key]); this[key] = undefined; }
    }
    if (this.lockfd !== undefined) {
      const fd = this.lockfd; this.lockfd = undefined;
      try { sameInode(fd, this.lockname); unlinkSync(this.lockname); syncDirectory(this.directory); }
      finally { closeSync(fd); }
    }
  }
}

export function preserveEnqueue(archive, kind, queue, event, publish) {
  if (archive) archive.append(kind, event);
  if (publish) publish(); else queue.push(event);
}

export function preservationFence(archive) {
  return (req, res, next) => {
    if (!archive || ((req.method === 'GET' && req.path === '/health')
        || (req.method === 'POST' && req.path === '/owner-capability'))) return next();
    // Denies unknown future routes too. The unauthenticated proof was mounted earlier.
    return res.status(503).json({ error: 'maintenance_preservation_only' });
  };
}
