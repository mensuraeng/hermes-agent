import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, realpathSync, chmodSync, readFileSync, writeFileSync,
  appendFileSync, symlinkSync, linkSync, rmSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { QueueArchive, preserveEnqueue, preservationFence } from './queue_archive.js';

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

test('tamper or competing writer poisons the archive and blocks queue publication', t => {
  const {dir, file} = fixture(t), queue = [];
  const first = new QueueArchive(dir), second = new QueueArchive(dir);
  first.append('message', { id: 'SYNTHETIC_A' });
  assert.throws(() => preserveEnqueue(second, 'message', queue, { id: 'SYNTHETIC_B' }), /queue_preservation_denied/);
  assert.equal(queue.length, 0);
  second.close();
  writeFileSync(file, readFileSync(file, 'utf8').replace('SYNTHETIC_A', 'SYNTHETIC_B'));
  assert.equal(first.proof().durable, false);
  assert.throws(() => first.append('message', { id: 'SYNTHETIC_C' }), /queue_preservation_denied/);
  first.close();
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
