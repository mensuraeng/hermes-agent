/** Maintenance-only write-ahead preservation. No replay and no transport. */
import { constants as C, lstatSync, realpathSync, openSync, fstatSync,
  readSync, writeSync, fsyncSync, closeSync } from 'node:fs';
import path from 'node:path';
import { createHash } from 'node:crypto';

const LIMIT = 32 * 1024 * 1024;
const FRAME_LIMIT = 256 * 1024;
const INITIAL = '0'.repeat(64);
const denied = () => new Error('queue_preservation_denied');
const hash = text => createHash('sha256').update(text).digest('hex');

function privateStat(stat, directory = false) {
  if ((directory ? !stat.isDirectory() : !stat.isFile()) || stat.uid !== process.getuid()
      || (stat.mode & 0o077) || (!directory && stat.nlink !== 1)) throw denied();
}

export class QueueArchive {
  constructor(directory) {
    this.failed = false;
    this.fd = undefined;
    try {
      if (!path.isAbsolute(directory) || realpathSync(directory) !== directory) throw denied();
      this.directory = directory;
      this.filename = path.join(directory, 'queue-archive.jsonl');
      this.checkDirectory();
      try {
        this.fd = openSync(this.filename, C.O_RDWR | C.O_APPEND | C.O_NOFOLLOW | C.O_CREAT | C.O_EXCL, 0o600);
        const dirfd = openSync(directory, C.O_RDONLY | C.O_DIRECTORY | C.O_NOFOLLOW);
        try { fsyncSync(dirfd); } finally { closeSync(dirfd); }
      } catch (error) {
        if (error.code !== 'EEXIST') throw denied();
        this.fd = openSync(this.filename, C.O_RDWR | C.O_APPEND | C.O_NOFOLLOW | C.O_NONBLOCK);
      }
      privateStat(fstatSync(this.fd));
      fsyncSync(this.fd);
      const state = this.validate();
      this.sequence = state.sequence;
      this.digest = state.digest;
      this.bytes = state.bytes;
    } catch {
      if (this.fd !== undefined) closeSync(this.fd);
      throw denied();
    }
  }

  checkDirectory() {
    if (realpathSync(this.directory) !== this.directory) throw denied();
    privateStat(lstatSync(this.directory), true);
  }

  validate() {
    this.checkDirectory();
    const stat = fstatSync(this.fd);
    privateStat(stat);
    const named = lstatSync(this.filename);
    privateStat(named);
    if (named.dev !== stat.dev || named.ino !== stat.ino || stat.size > LIMIT) throw denied();
    const buffer = Buffer.alloc(stat.size);
    let offset = 0;
    while (offset < buffer.length) {
      const n = readSync(this.fd, buffer, offset, buffer.length - offset, offset);
      if (!n) throw denied();
      offset += n;
    }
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
    return { sequence, digest, bytes: stat.size };
  }

  append(kind, event) {
    try {
      if (this.failed || !['message', 'delivery'].includes(kind)) throw denied();
      const current = this.validate();
      if (current.sequence !== this.sequence || current.digest !== this.digest || current.bytes !== this.bytes) throw denied();
      // Own the payload before the durable approval point; caller mutation cannot alter it.
      const snapshot = JSON.parse(JSON.stringify(event));
      if (!snapshot || typeof snapshot !== 'object' || Array.isArray(snapshot)) throw denied();
      const record = { version: 1, sequence: this.sequence + 1, previous: this.digest, kind, event: snapshot };
      const checksum = hash(JSON.stringify(record));
      const bytes = Buffer.from(JSON.stringify({ ...record, checksum }) + '\n');
      if (bytes.length > FRAME_LIMIT || this.bytes + bytes.length > LIMIT) throw denied();
      let offset = 0;
      while (offset < bytes.length) {
        const n = writeSync(this.fd, bytes, offset, bytes.length - offset);
        if (!n) throw denied();
        offset += n;
      }
      fsyncSync(this.fd); // Complete before the caller publishes to either memory queue.
      this.sequence += 1;
      this.digest = checksum;
      this.bytes += bytes.length;
    } catch {
      this.failed = true; // A partial write is never truncated or silently repaired.
      throw denied();
    }
  }

  proof() {
    try {
      if (this.failed) throw denied();
      const current = this.validate();
      if (current.sequence !== this.sequence || current.digest !== this.digest || current.bytes !== this.bytes) throw denied();
      return { state: 'preserving_only', durable: true, records: this.sequence,
        chain_sha256: this.digest, bytes: this.bytes, transport_enabled: false, replay_enabled: false };
    } catch {
      this.failed = true;
      return { state: 'failed', durable: false, transport_enabled: false, replay_enabled: false };
    }
  }

  close() { if (this.fd !== undefined) { closeSync(this.fd); this.fd = undefined; } }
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
