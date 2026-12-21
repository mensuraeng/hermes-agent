import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, realpathSync, chmodSync, readFileSync, writeFileSync,
  appendFileSync, symlinkSync, linkSync, rmSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { QueueArchive, recoverArchiveWriter, preserveEnqueue, preservationFence } from './queue_archive.js';

function fixture(t) {
  const dir = realpathSync(mkdtempSync(path.join(os.tmpdir(), 'queue-synthetic-')));
  chmodSync(dir, 0o700);
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  return { dir, file: path.join(dir, 'queue-archive.jsonl') };
}

test('durable own snapshot precedes memory publication and survives reopen', t => {
  const {dir, file} = fixture(t), queue = [];
  let archive = new QueueArchive(dir);
  const event = { chat: 'SYNTHETIC_CHAT', text: 'ORIGINAL' };
  preserveEnqueue(archive, 'message', queue, event, () => {
    assert.equal(JSON.parse(readFileSync(file, 'utf8')).event.text, 'ORIGINAL');
    assert.equal(archive.proof().durable, true);
    queue.push(event);
  });
  event.text = 'CHANGED';
  preserveEnqueue(archive, 'delivery', queue, { id: 'SYNTHETIC_RECEIPT' });
  const proof = archive.proof();
  assert.equal(proof.records, 2);
  assert.equal(proof.transport_enabled, false);
  assert.equal(proof.replay_enabled, false);
  assert.equal(JSON.stringify(proof).includes('ORIGINAL'), false);
  archive.close();
  archive = new QueueArchive(dir);
  assert.deepEqual(archive.proof(), proof);
  assert.equal(JSON.parse(readFileSync(file, 'utf8').split('\n')[0]).event.text, 'ORIGINAL');
  archive.close();
});

test('partial frame is not truncated or silently repaired', t => {
  const {dir, file} = fixture(t);
  const archive = new QueueArchive(dir);
  archive.append('message', { id: 'SYNTHETIC_A' });
  archive.close();
  appendFileSync(file, '{"partial":');
  const before = readFileSync(file);
  assert.throws(() => new QueueArchive(dir), /^Error: queue_preservation_denied$/);
  assert.deepEqual(readFileSync(file), before);
});

test('reopening rejects removal of one, several or all complete accepted records', t => {
  for (const keep of [2, 1, 0]) {
    const {dir, file} = fixture(t);
    const archive = new QueueArchive(dir);
    for (let i = 0; i < 3; i++) archive.append('message', {id: `SYNTHETIC_${i}`});
    archive.close();
    const prefix = readFileSync(file, 'utf8').split('\n').slice(0, keep).join('\n') + (keep ? '\n' : '');
    writeFileSync(file, prefix);
    assert.throws(() => new QueueArchive(dir), /queue_preservation_denied/);
    assert.equal(readFileSync(file, 'utf8'), prefix);
  }
});

test('a second writer is refused at open before any event is accepted', t => {
  const {dir} = fixture(t);
  const first = new QueueArchive(dir);
  try { assert.throws(() => new QueueArchive(dir), /queue_preservation_denied/); }
  finally { first.close(); }
});

test('tamper poisons the archive and blocks queue publication', t => {
  const {dir, file} = fixture(t), queue = [];
  const first = new QueueArchive(dir);
  first.append('message', { id: 'SYNTHETIC_A' });
  writeFileSync(file, readFileSync(file, 'utf8').replace('SYNTHETIC_A', 'SYNTHETIC_B'));
  assert.equal(first.proof().durable, false);
  assert.throws(() => preserveEnqueue(first, 'message', queue, {id: 'SYNTHETIC_C'}), /queue_preservation_denied/);
  assert.equal(queue.length, 0);
  first.close();
});

test('failure between every commit stage denies reopen without changing history', t => {
  for (const phase of ['intent_written', 'intent_synced', 'intent_directory_synced',
    'data_written', 'data_synced', 'commit_written', 'commit_synced', 'commit_directory_synced']) {
    const {dir, file} = fixture(t), queue = [];
    let inject = false;
    const archive = new QueueArchive(dir, {checkpoint(value) {
      if (inject && value === phase) throw new Error('synthetic_commit_interruption');
    }});
    archive.append('message', {id: 'SYNTHETIC_ACCEPTED'});
    const accepted = readFileSync(file);
    inject = true;
    assert.throws(() => preserveEnqueue(archive, 'message', queue, {id: 'SYNTHETIC_PENDING'}), /queue_preservation_denied/);
    assert.equal(queue.length, 0);
    assert.equal(archive.proof().durable, false);
    archive.close();
    const before = readFileSync(file), commits = readFileSync(path.join(dir, 'queue-archive.commits'));
    assert.deepEqual(before.subarray(0, accepted.length), accepted);
    assert.throws(() => new QueueArchive(dir), /queue_preservation_denied/);
    assert.deepEqual(readFileSync(file), before);
    assert.deepEqual(readFileSync(path.join(dir, 'queue-archive.commits')), commits);
  }
});

test('missing or truncated commitment is denied; a legacy data-only log is not adopted', t => {
  for (const content of ['', 'SYNTHETIC_INVALID']) {
    const {dir} = fixture(t), archive = new QueueArchive(dir);
    archive.append('message', {id: 'SYNTHETIC_A'}); archive.close();
    writeFileSync(path.join(dir, 'queue-archive.commits'), content);
    assert.throws(() => new QueueArchive(dir), /queue_preservation_denied/);
  }
  const {dir, file} = fixture(t);
  writeFileSync(file, '', {mode: 0o600});
  assert.throws(() => new QueueArchive(dir), /queue_preservation_denied/);
});

test('interruption after durable commitment retains the entire event without memory publication', t => {
  for (const phase of ['intent_cleared', 'commit_complete']) {
    const {dir, file} = fixture(t), queue = [];
    const archive = new QueueArchive(dir, {checkpoint(value) {
      if (value === phase) throw new Error('synthetic_ack_interruption');
    }});
    assert.throws(() => preserveEnqueue(archive, 'message', queue, {id:'SYNTHETIC_COMMITTED'}), /queue_preservation_denied/);
    assert.equal(queue.length, 0); archive.close();
    const before = readFileSync(file), reopened = new QueueArchive(dir);
    assert.equal(reopened.proof().records, 1);
    assert.deepEqual(readFileSync(file), before); reopened.close();
  }
});

async function writerProcess(t, dir, crashPhase = '') {
  const source = `
    const {QueueArchive} = await import(process.env.SYNTHETIC_ARCHIVE_MODULE);
    let archive;
    process.on('message', command => {
      try {
        if (command === 'open') {
          archive = new QueueArchive(process.env.SYNTHETIC_DIRECTORY, {checkpoint(phase) {
            if (phase === process.env.SYNTHETIC_CRASH_PHASE) process.exit(71);
          }});
          process.send({opened:true});
        }
        if (command === 'append') { archive.append('message', {id:'SYNTHETIC_CHILD'}); process.send({accepted:true}); }
        if (command === 'close') { archive.close(); process.send({closed:true}); }
      } catch { process.send({denied:true}); }
    });
    process.send({ready:true});
  `;
  const child = spawn(process.execPath, ['--input-type=module', '-e', source], {
    env: {...process.env, SYNTHETIC_ARCHIVE_MODULE: path.join(import.meta.dirname, 'queue_archive.js'),
      SYNTHETIC_DIRECTORY: dir, SYNTHETIC_CRASH_PHASE: crashPhase}, stdio: ['ignore', 'ignore', 'ignore', 'ipc'],
  });
  t.after(() => child.kill('SIGKILL'));
  assert.deepEqual((await once(child, 'message', {signal: AbortSignal.timeout(5000)}))[0], {ready:true});
  return child;
}

async function request(child, command) {
  const reply = once(child, 'message', {signal: AbortSignal.timeout(5000)});
  child.send(command);
  return (await reply)[0];
}

test('real processes contend: only one opens, accepts and holds the lifetime lock', async t => {
  const {dir} = fixture(t);
  const children = await Promise.all([writerProcess(t, dir), writerProcess(t, dir)]);
  const replies = await Promise.all(children.map(child => request(child, 'open')));
  assert.equal(replies.filter(reply => reply.opened).length, 1);
  assert.equal(replies.filter(reply => reply.denied).length, 1);
  const winner = children[replies.findIndex(reply => reply.opened)];
  assert.deepEqual(await request(winner, 'append'), {accepted:true});
  assert.throws(() => new QueueArchive(dir), /queue_preservation_denied/);
  assert.deepEqual(await request(winner, 'close'), {closed:true});
  const reopened = new QueueArchive(dir);
  assert.equal(reopened.proof().records, 1); reopened.close();
});

test('owner death leaves a lock; only explicit recovery of the dead owner preserves history', async t => {
  const {dir, file} = fixture(t), child = await writerProcess(t, dir);
  assert.deepEqual(await request(child, 'open'), {opened:true});
  assert.deepEqual(await request(child, 'append'), {accepted:true});
  const owner = JSON.parse(readFileSync(path.join(dir, 'queue-archive.writer'), 'utf8'));
  assert.throws(() => recoverArchiveWriter(dir, {authorized:true, expectedOwner:owner}), /queue_preservation_denied/);
  const stopped = once(child, 'exit'); child.kill('SIGKILL'); await stopped;
  const before = readFileSync(file), commitments = readFileSync(path.join(dir, 'queue-archive.commits'));
  assert.throws(() => new QueueArchive(dir), /queue_preservation_denied/);
  assert.throws(() => recoverArchiveWriter(dir, {expectedOwner:owner}), /queue_preservation_denied/);
  assert.throws(() => recoverArchiveWriter(dir, {authorized:true, expectedOwner:{...owner, nonce:'0'.repeat(64)}}), /queue_preservation_denied/);
  assert.deepEqual(recoverArchiveWriter(dir, {authorized:true, expectedOwner:owner}),
    {state:'writer_quarantined', history_modified:false});
  assert.deepEqual(readFileSync(file), before);
  assert.deepEqual(readFileSync(path.join(dir, 'queue-archive.commits')), commitments);
  assert.deepEqual(JSON.parse(readFileSync(path.join(dir, `queue-archive.writer-recovered.${owner.nonce}`), 'utf8')), owner);
  const reopened = new QueueArchive(dir);
  assert.equal(reopened.proof().records, 1); reopened.close();
});

test('process exit at each unfinished commit stage preserves accepted prefix and denies reopen after lock recovery', async t => {
  for (const phase of ['intent_written', 'intent_synced', 'intent_directory_synced',
    'data_written', 'data_synced', 'commit_written', 'commit_synced', 'commit_directory_synced']) {
    const {dir, file} = fixture(t), first = new QueueArchive(dir);
    first.append('message', {id:'SYNTHETIC_ACCEPTED'}); first.close();
    const accepted = readFileSync(file), child = await writerProcess(t, dir, phase);
    assert.deepEqual(await request(child, 'open'), {opened:true});
    const owner = JSON.parse(readFileSync(path.join(dir, 'queue-archive.writer'), 'utf8'));
    const stopped = once(child, 'exit'); child.send('append');
    assert.equal((await stopped)[0], 71);
    const before = readFileSync(file), commitments = readFileSync(path.join(dir, 'queue-archive.commits'));
    assert.deepEqual(before.subarray(0, accepted.length), accepted);
    recoverArchiveWriter(dir, {authorized:true, expectedOwner:owner});
    assert.throws(() => new QueueArchive(dir), /queue_preservation_denied/);
    assert.deepEqual(readFileSync(file), before);
    assert.deepEqual(readFileSync(path.join(dir, 'queue-archive.commits')), commitments);
  }
});

test('unsafe directory, symlink and hardlink are rejected', t => {
  const {dir, file} = fixture(t);
  chmodSync(dir, 0o755);
  assert.throws(() => new QueueArchive(dir), /queue_preservation_denied/);
  chmodSync(dir, 0o700);
  const other = path.join(dir, 'other');
  writeFileSync(other, '', {mode: 0o600});
  symlinkSync(other, file);
  assert.throws(() => new QueueArchive(dir), /queue_preservation_denied/);
  rmSync(file);
  linkSync(other, file);
  assert.throws(() => new QueueArchive(dir), /queue_preservation_denied/);
});

test('capacity failure leaves memory unpublished and fails closed', t => {
  const {dir} = fixture(t), queue = [];
  const archive = new QueueArchive(dir);
  assert.throws(() => preserveEnqueue(archive, 'message', queue, { text: 'S'.repeat(256 * 1024) }), /queue_preservation_denied/);
  assert.equal(queue.length, 0);
  assert.equal(archive.proof().durable, false);
  archive.close();
});

test('preservation fence denies every legacy and unknown route without transport', () => {
  const fence = preservationFence({}), allowed = [];
  for (const [method, route] of [['GET','/messages'], ['POST','/send'], ['POST','/edit'],
    ['POST','/send-media'], ['POST','/send-poll'], ['POST','/send-location'],
    ['POST','/typing'], ['POST','/read'], ['GET','/chats'], ['DELETE','/future']]) {
    const result = {};
    const res = { status(code) {result.status=code;return this;}, json(value) {result.value=value;} };
    fence({method, path:route}, res, () => allowed.push(route));
    assert.equal(result.status, 503);
    assert.deepEqual(result.value, {error:'maintenance_preservation_only'});
  }
  assert.deepEqual(allowed, []);
  for (const [method, route] of [['GET','/health'], ['POST','/owner-capability']]) {
    fence({method,path:route}, {}, () => allowed.push(route));
  }
  assert.deepEqual(allowed, ['/health','/owner-capability']);
});

test('legacy unconfigured helper preserves behavior; wiring covers both queues', () => {
  const queue = [];
  preserveEnqueue(null, 'message', queue, { id: 'SYNTHETIC_A' });
  assert.equal(queue.length, 1);
  const bridge = readFileSync(new URL('./bridge.js', import.meta.url), 'utf8');
  assert.equal((bridge.match(/enqueuePreservedMessage\(/g)||[]).length, 3);
  assert.equal((bridge.match(/enqueueOwnerMessage\(/g)||[]).length, 1);
  assert.equal((bridge.match(/deliveryQueue\.push\(/g)||[]).length, 0);
  assert.ok(bridge.indexOf('app.use(preservationFence(queueArchive))') < bridge.indexOf("app.post('/send'"));
});
