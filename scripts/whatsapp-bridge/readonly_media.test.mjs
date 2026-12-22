import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { Readable } from 'node:stream';
import { auditMediaOptions, createReadonlyMediaAudit, isRetainableMessage, localAudioTranscriber } from './readonly_media.js';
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

test('audio network and transcription use the existing optional guard', async (t) => {
  let guarded = false, calls = 0;
  const f = fixture(t, {
    guardAudio: fn => async (...args) => { calls++; guarded = true; try { return await fn(...args); } finally { guarded = false; } },
    transcribe: async () => { assert.equal(guarded, true); },
  });
  await capture(f, message('audio', 'group-audio', true), async () => { assert.equal(guarded, true); return f.download(); });
  await f.capture.flushTranscriptions();
  await capture(f, message('document', 'document'));
  assert.equal(calls, 2);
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
    await f.capture.flushTranscriptions();
    await capture(reopened, msg);
    await reopened.capture.flushTranscriptions();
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

test('archive and gateway helper use one download and deliver a separate cache copy', async (t) => {
  const f = fixture(t), msg = message();
  const pending = capture(f, msg);
  const event = await extractBridgeEvent({ msg, chatId: msg.key.remoteJid,
    resolveMedia: () => capture(f, msg), downloadMedia: () => { throw Error('second download'); },
    cacheDirs: { document: path.join(f.root, 'document_cache') } });
  assert.notEqual(event.mediaUrls[0], (await pending).mediaPath);
  assert.equal(path.dirname(event.mediaUrls[0]), path.join(f.root, 'document_cache'));
  assert.equal(fs.readFileSync(event.mediaUrls[0], 'utf8'), 'fixture');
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


test('Whisper never holds extraction or the next message in a batch', async (t) => {
  let release, entered;
  const started = new Promise(resolve => { entered = resolve; });
  const f = fixture(t, { transcribe: async () => { entered(); await new Promise(resolve => { release = resolve; }); } });
  const msg = message('audio', 'suspended-stt', true);
  const event = await extractBridgeEvent({ msg, chatId: msg.key.remoteJid,
    resolveMedia: () => capture(f, msg), cacheDirs: { audio: path.join(f.root, 'audio_cache') } });
  await started;
  try {
    assert.equal(event.mediaUrls.length, 1);
    assert.equal((await capture(f, message('document', 'next-message'))).status, 'saved');
  } finally { release(); await f.capture.flushTranscriptions(); }
});

test('archive rejection preserves normal delivery fallback', async (t) => {
  const f = fixture(t), msg = message('document', 'normal', false, { fileLength: 13 });
  let normalDownloads = 0;
  const event = await extractBridgeEvent({ msg, chatId: msg.key.remoteJid,
    resolveMedia: () => capture(f, msg),
    downloadMedia: async () => { normalDownloads++; return Buffer.from('normal'); },
    cacheDirs: { document: path.join(f.root, 'document_cache') } });
  assert.equal(normalDownloads, 1);
  assert.equal(fs.readFileSync(event.mediaUrls[0], 'utf8'), 'normal');
});

test('archive policy refusals do not spend the audio breaker failure budget', async (t) => {
  let failures = 0;
  const f = fixture(t, { guardAudio: fn => async (...args) => {
    try { return await fn(...args); } catch { failures++; }
  } });
  for (let i = 0; i < 6; i++) {
    await capture(f, message('audio', `large-${i}`, true, { fileLength: 100 }));
    await capture(f, message('audio', `mime-${i}`, true, { mimetype: 'unsupported' }));
  }
  assert.equal(failures, 0);
  await capture(f, message('audio', 'network-fail', true), async () => { throw Error('synthetic'); });
  assert.equal(failures, 1);
});

test('transient envelopes never enter the durable archive', async (t) => {
  const f = fixture(t), original = message();
  for (const envelope of ['ephemeralMessage', 'viewOnceMessage', 'viewOnceMessageV2', 'viewOnceMessageV2Extension']) {
    const msg = { ...original, message: { documentWithCaptionMessage: { message: { [envelope]: { message: original.message } } } } };
    assert.equal(isRetainableMessage(msg), false);
    assert.equal(await capture(f, msg), null);
  }
  assert.equal(await capture(f, message('image', 'expiring', false, { contextInfo: { expiration: 100 } })), null);
  assert.equal(f.calls.length, 0);
  assert(!fs.existsSync(f.config.options.directory));
});

test('empty and truncated streams fail before publication and leave no partial media', async (t) => {
  const f = fixture(t);
  for (const [id, bytes, declared, reason] of [
    ['empty', '', 10, 'empty_stream'], ['unknown-empty', '', undefined, 'empty_stream'],
    ['short', 'abc', 7, 'size_mismatch'], ['long', 'abcdefg', 3, 'size_mismatch'],
  ]) {
    const record = await capture(f, message('document', id, false, { fileLength: declared }),
      async () => Readable.from([Buffer.from(bytes)]));
    assert.equal(record.reason, reason);
    assert.equal(record.status, 'failed');
  }
  assert(fs.readdirSync(f.config.options.directory).every(name => name.endsWith('.json')));
});

test('saved audio without a transcript resumes STT after restart without downloading again', async (t) => {
  const f = fixture(t), msg = message('audio', 'crash-before-stt', true);
  const saved = await capture(f, msg);
  let transcripts = 0;
  const restarted = createReadonlyMediaAudit({ ...f.config, transcribe: async () => { transcripts++; } });
  assert.equal((await restarted(msg, getMessageContent(msg), f.download)).mediaPath, saved.mediaPath);
  await restarted.flushTranscriptions();
  await restarted(msg, getMessageContent(msg), f.download);
  await restarted.flushTranscriptions();
  assert.equal(transcripts, 1);
  assert.equal(f.calls.length, 1);
});

test('zero-exit transcriber with failed status consumes one guarded transcription failure', async (t) => {
  const f = fixture(t);
  const script = path.join(f.root, 'fake-transcriber.py');
  fs.writeFileSync(script, "import pathlib,sys\n(pathlib.Path(sys.argv[1]).parent/'transcribe.log').write_text('type=audio chars=0 status=failed\\n')\n");
  let failures = 0;
  const captureAudio = createReadonlyMediaAudit({ ...f.config, transcribe: localAudioTranscriber(script),
    guardAudio: fn => async (...args) => { try { return await fn(...args); } catch { failures++; } } });
  const msg = message('audio', 'failed-whisper', true);
  assert.equal((await captureAudio(msg, getMessageContent(msg), f.download)).status, 'saved');
  await captureAudio.flushTranscriptions();
  assert.equal(failures, 1);
});
