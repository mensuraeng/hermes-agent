import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { Readable } from 'node:stream';
import { auditMediaOptions, createReadonlyMediaAudit } from './readonly_media.js';
import { makeAuditors } from './readonly_audit_local.js';
import { extractBridgeEvent, getMessageContent } from './bridge_helpers.js';

function fixture(t, extras = {}) {
  const root = fs.mkdtempSync(path.join(fs.realpathSync(os.tmpdir()), 'media-contract-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const auditPath = path.join(root, 'audit.jsonl');
  const auditors = makeAuditors({ auditPath, enabled: true });
  const logs = [], calls = [];
  const options = auditMediaOptions({ directory: path.join(root, 'archive'), maxBytes: 12 });
  const config = { options, auditPath, append: auditors.append, groupAllowed: () => true, log: (r) => logs.push(r), ...extras };
  const download = async (...args) => { calls.push(args); return Readable.from([Buffer.from('fixture')]); };
  return { root, config, auditPath, auditors, logs, calls, download, capture: createReadonlyMediaAudit(config),
    rows: () => fs.readFileSync(auditPath, 'utf8').trim().split('\n').filter(Boolean).map(JSON.parse) };
}
const message = (type = 'document', id = 'synthetic-1', group = false, fields = {}) => ({
  key: { id, remoteJid: group ? 'fixture@g.us' : 'fixture@lid', participant: group ? 'sender@lid' : undefined },
  message: { [`${type}Message`]: { mimetype: { document: 'application/pdf', image: 'image/png', video: 'video/mp4', audio: 'audio/ogg; codecs=opus' }[type], ...fields } },
});
const capture = (f, msg, download = f.download) => f.capture(msg, getMessageContent(msg), download);

test('a second capture instance never downloads an already claimed pending message', async (t) => {
  const f = fixture(t);
  const msg = message();
  let release, entered;
  const started = new Promise(resolve => { entered = resolve; });
  const first = capture(f, msg, async () => { entered(); await new Promise(resolve => { release = resolve; }); return f.download(); });
  await started;
  const other = createReadonlyMediaAudit(f.config);
  assert.equal(await other(msg, getMessageContent(msg), f.download), null);
  release();
  assert.equal((await first).status, 'saved');
  assert.equal(f.calls.length, 1);
  assert.equal(f.rows().filter(r => r.id.endsWith(':m')).length, 1);
});

test('audio archiving and transcription run within the existing optional guard', async (t) => {
  let guarded = false, calls = 0;
  const f = fixture(t, {
    guardAudio: fn => async (...args) => { calls++; guarded = true; try { return await fn(...args); } finally { guarded = false; } },
    transcribe: async () => { assert.equal(guarded, true); },
  });
  await capture(f, message('audio', 'group-audio', true), async () => { assert.equal(guarded, true); return f.download(); });
  await capture(f, message('document', 'document'));
  assert.equal(calls, 1);
});

test('the JSONL receipt prevents another download after changing archive directories', async (t) => {
  const f = fixture(t), msg = message();
  const saved = await capture(f, msg);
  const otherDirectory = path.join(f.root, 'another-archive');
  const reopened = createReadonlyMediaAudit({ ...f.config, options: auditMediaOptions({ directory: otherDirectory }) });
  assert.equal((await reopened(msg, getMessageContent(msg), f.download)).mediaPath, saved.mediaPath);
  assert.equal(f.calls.length, 1);
  assert.equal(fs.existsSync(otherDirectory), false);
});

for (const [type, mimetype, extension] of [
  ['document', 'application/pdf', '.pdf'],
  ['document', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', '.docx'],
  ['document', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', '.xlsx'],
  ['image', 'image/png', '.png'], ['video', 'video/mp4', '.mp4'],
]) {
  test(`retains ${mimetype} from DM and group with private metadata`, async (t) => {
    const f = fixture(t);
    for (const group of [false, true]) {
      const msg = message(type, `synthetic-${group}`, group, { mimetype, fileName: `original${extension}` });
      const saved = await capture(f, msg);
      assert.equal(saved.status, 'saved');
      assert.equal(path.extname(saved.mediaPath), extension);
      assert.equal(saved.fileName, `original${extension}`);
      assert.equal(saved.isGroup, group);
      assert.equal(saved.id, `${msg.key.id}:m`);
      assert.equal(saved.body, '');
      assert.equal(saved.messageType, 'protocol');
      assert.equal(fs.readFileSync(saved.mediaPath, 'utf8'), 'fixture');
      assert.equal(fs.statSync(saved.mediaPath).mode & 0o777, 0o600);
    }
    assert.equal(fs.statSync(f.config.options.directory).mode & 0o777, 0o700);
    assert.equal(fs.statSync(f.auditPath).mode & 0o777, 0o600);
    assert.equal(f.rows().length, 2);
    assert.deepEqual(f.calls.map((c) => c[1]), ['stream', 'stream']);
    assert(!JSON.stringify(f.logs).includes('fixture'));
  });
}

test('group audio uses the same transcriber and real group flag, retains audio after STT deletes input', async (t) => {
  const transcriptions = [];
  const f = fixture(t, { transcribe: async (input, auditPath, record) => {
    transcriptions.push(record);
    assert.equal(fs.statSync(input).mode & 0o777, 0o600);
    assert.equal(fs.readFileSync(input, 'utf8'), 'fixture');
    fs.unlinkSync(input);
    fs.appendFileSync(auditPath, JSON.stringify({ ...record, id: `${record.id}:t`, mediaType: 'audio_transcrito', messageType: 'text', body: '[áudio transcrito] synthetic' }) + '\n');
  } });
  for (const group of [false, true]) {
    const msg = message('audio', `audio-${group}`, group);
    const saved = await capture(f, msg);
    assert.equal(saved.status, 'saved');
    assert(fs.existsSync(saved.mediaPath));
    await capture(f, msg);
    const reopened = { ...f, capture: createReadonlyMediaAudit(f.config) };
    await capture(reopened, msg);
  }
  assert.deepEqual(transcriptions.map((r) => r.isGroup), [false, true]);
  assert.equal(f.calls.length, 2);
  assert.equal(f.rows().filter((r) => r.id.endsWith(':m')).length, 2);
  assert.equal(f.rows().filter((r) => r.id.endsWith(':t')).length, 2);
  assert(!fs.readdirSync(f.config.options.directory).some((n) => n.startsWith('.stt-')));
});

test('group policy denies archive, download and transcription; audit disable preserves routing fallback', async (t) => {
  const f = fixture(t, { groupAllowed: () => false });
  assert.equal(await capture(f, message('audio', 'denied', true)), null);
  assert.equal(await capture(f, message('document', 'denied', true)), null);
  assert.equal(f.calls.length, 0);
  const disabled = { ...f, capture: createReadonlyMediaAudit({ ...f.config, enabled: false }) };
  assert.equal(await capture(disabled, message()), null);
  assert(!fs.existsSync(f.config.options.directory));
});

test('concurrent delivery, reconnect and history sync share one download, file and metadata row', async (t) => {
  const f = fixture(t), msg = message();
  await Promise.all(Array.from({ length: 12 }, () => capture(f, msg)));
  const reopened = { ...f, capture: createReadonlyMediaAudit(f.config) };
  await Promise.all([capture(f, msg), capture(reopened, msg)]);
  assert.equal(f.calls.length, 1);
  assert.equal(f.rows().length, 1);
  assert.equal(fs.readdirSync(f.config.options.directory).filter((n) => n.endsWith('.pdf')).length, 1);
});

test('archive and real gateway helper use one download and the same retained path', async (t) => {
  const f = fixture(t), msg = message();
  const pending = capture(f, msg);
  const event = await extractBridgeEvent({ msg, chatId: msg.key.remoteJid,
    resolveMedia: () => capture(f, msg), downloadMedia: () => { throw Error('second download'); },
    writeMediaFile: () => { throw Error('second write'); } });
  assert.equal(event.mediaUrls[0], (await pending).mediaPath);
  assert.equal(f.calls.length, 1);
});

test('malicious filename and unsupported MIME are refused before download; ids cannot collide or escape', async (t) => {
  const f = fixture(t);
  for (const [i, fileName] of ['../escape.pdf', '/absolute.pdf', 'back\\slash.pdf', 'nul\0.pdf', 'x'.repeat(256)].entries()) {
    const r = await capture(f, message('document', `bad-${i}`, false, { fileName }));
    assert.equal(r.reason, 'invalid_filename');
    assert(!r.mediaPath);
  }
  assert.equal((await capture(f, message('document', 'bad-mime', false, { mimetype: '../../x' }))).reason, 'unsupported_mimetype');
  assert.equal(f.calls.length, 0);
  const a = await capture(f, message('document', '../a/!'));
  const b = await capture(f, message('document', 'a'));
  assert.equal(path.dirname(a.mediaPath), f.config.options.directory);
  assert.notEqual(a.mediaPath, b.mediaPath);
  assert(fs.readdirSync(f.config.options.directory).every((n) => n.length < 255));
});

test('symlink at archive or ancestor is refused and recorded without following it', async (t) => {
  const f = fixture(t), outside = path.join(f.root, 'outside');
  fs.mkdirSync(outside);
  fs.symlinkSync(outside, f.config.options.directory);
  const r = await capture(f, message());
  assert.equal(r.reason, 'unsafe_directory');
  assert.equal(f.calls.length, 0);
  assert.deepEqual(fs.readdirSync(outside), []);
  const nested = { ...f, capture: createReadonlyMediaAudit({ ...f.config,
    options: auditMediaOptions({ directory: path.join(f.config.options.directory, 'nested') }) }) };
  await capture(nested, message('document', 'ancestor'));
  assert.deepEqual(fs.readdirSync(outside), []);
  assert.equal(f.rows().length, 2);
});

test('declared and streaming limits refuse excess bytes and remove partials', async (t) => {
  const f = fixture(t);
  assert.equal((await capture(f, message('document', 'declared', false, { fileLength: 13 }))).reason, 'size_limit');
  assert.equal(f.calls.length, 0);
  const r = await capture(f, message('document', 'actual'), async () => Readable.from([Buffer.alloc(8), Buffer.alloc(5)]));
  assert.equal(r.reason, 'size_limit');
  assert(!fs.readdirSync(f.config.options.directory).some((n) => /\.part$|\.pdf$/.test(n)));
  const boundary = await capture(f, message('document', 'boundary'), async () => Readable.from([Buffer.alloc(12)]));
  assert.equal(boundary.size, 12);
});

test('download failures stay additive, never leak errors and do not stop a following message', async (t) => {
  const f = fixture(t), msg = message();
  const failed = await capture(f, msg, async () => { throw Error('/private/person content contact'); });
  assert.equal(failed.status, 'failed');
  assert.equal(failed.reason, 'download_or_storage_failed');
  await capture(f, msg);
  assert.equal(f.calls.length, 0);
  assert.equal((await capture(f, message('image', 'next'))).status, 'saved');
  assert.equal(f.rows().length, 2);
  assert(!JSON.stringify(f.logs).includes('private'));
});

test('old audit messages, updates and transcripts remain readable alongside additive media rows', async (t) => {
  const f = fixture(t), msg = message();
  f.auditors.message(msg, getMessageContent(msg), msg.key.remoteJid, msg.key.remoteJid, false);
  f.auditors.update(msg.key, { status: 3 });
  f.auditors.append({ ts: new Date().toISOString(), id: 'old:t', chatId: 'fixture@lid', messageType: 'text', body: '[áudio transcrito] synthetic', isGroup: false });
  const before = f.rows();
  await capture(f, msg);
  assert.deepEqual(f.rows().slice(0, 3), before);
  assert.equal(f.rows().filter((r) => !r.eventKind && r.messageType !== 'protocol').length, 2);
});

test('invalid configuration fails closed', () => {
  for (const maxBytes of [0, -1, 'garbage', Infinity]) {
    assert.throws(() => auditMediaOptions({ directory: '/unused', maxBytes }), /invalid_config/);
  }
});
