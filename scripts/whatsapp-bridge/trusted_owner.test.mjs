import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash, randomBytes } from 'node:crypto';
import { mkdtempSync, writeFileSync, chmodSync, symlinkSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { EventEmitter } from 'node:events';
import {
  createTrustedOwner, identityCommitment, enqueueOwnerMessage, loadOwnerPolicy, mountTrustedOwner, createSocketCallbacks,
} from './trusted_owner.js';
import { createBridgeAuthMiddleware } from './bridge_auth.js';

function fixture(overrides = {}) {
  const secret = randomBytes(32).toString('hex');
  const socket = { user: { id: 'ACCOUNT_A:7@synthetic' } };
  const state = { socket, connected: true };
  let time = Date.UTC(2026, 11, 21, 12);
  const policy = { enabled: true, company: 'mensura',
    identity_commitment: identityCommitment(secret, 'ACCOUNT_A@synthetic'),
    chats: { CUSTOMER: 'CHAT_A@s.whatsapp.net', OTHER: 'CHAT_B@s.whatsapp.net' } };
  const owner = createTrustedOwner({ secret, policy, socketState: () => state, now: () => time, ...overrides });
  const event = (id = 'INBOUND_A') => ({ messageId: id, chatId: policy.chats.CUSTOMER,
    isGroup: false, readReceiptKey: { fromMe: false }, body: 'Synthetic inbound', timestamp: time / 1000 });
  return { owner, state, policy, secret, event, advance: delta => { time += delta; } };
}

test('registration fences old emitter inbound and connection proof after replacement', () => {
  const f = fixture();
  const queue = [];
  const bind = createSocketCallbacks(() => f.state.socket);
  const old = f.state.socket;
  old.ev = new EventEmitter();
  old.user.id = 'UNBOUND_ACCOUNT@synthetic';
  const stale = bind(old);
  let observations = 0;
  const capture = f.owner.capture;
  const owner = { ...f.owner, capture(...args) { observations++; capture(...args); } };
  stale.on('messages.upsert', event => enqueueOwnerMessage(queue, event, owner, old));
  stale.on('connection.update', update => { f.state.connected = update.connection === 'open'; });
  const replacement = { user: { id: 'ACCOUNT_A@synthetic' }, ev: new EventEmitter() };
  f.state.socket = replacement;
  f.state.connected = false;
  f.owner.reset();
  // Even before replacement handlers register, the old object is not current.
  old.ev.emit('connection.update', { connection: 'open' });
  assert.equal(f.owner.dispatch({ op: 'status' }).status.connected, false);
  const active = bind(replacement);
  active.on('connection.update', update => { f.state.connected = update.connection === 'open'; });
  active.on('messages.upsert', event => enqueueOwnerMessage(queue, event, owner, replacement));
  replacement.ev.emit('connection.update', { connection: 'open' });
  old.ev.emit('connection.update', { connection: 'close' });
  old.ev.emit('messages.upsert', f.event('STALE_INBOUND'));
  assert.equal(observations, 0, 'stale inbound must not invoke attestation');
  assert.deepEqual(queue, []);
  const snapshot = f.owner.dispatch({ op: 'read', chat: 'CUSTOMER' });
  assert.equal(snapshot.status.connected, true);
  assert.equal(snapshot.status.number_bound, true);
  assert.deepEqual(snapshot.messages, []);
  replacement.ev.emit('messages.upsert', f.event('CURRENT_INBOUND'));
  assert.equal(observations, 1);
  assert.equal(queue.length, 1);
  assert.equal(f.owner.dispatch({ op: 'read', chat: 'CUSTOMER' }).messages[0].id, 'CURRENT_INBOUND');
});

test('generation invalidates reused socket handlers and suspended continuations', async () => {
  const f = fixture();
  const socket = f.state.socket;
  socket.ev = new EventEmitter();
  const bind = createSocketCallbacks(() => f.state.socket);
  const stale = bind(socket);
  const queue = [];
  let release;
  const extraction = new Promise(resolve => { release = resolve; });
  stale.on('messages.upsert', async () => {
    const event = await extraction;
    if (!stale.current()) return;
    enqueueOwnerMessage(queue, event, f.owner, socket);
  });
  const pending = socket.ev.listeners('messages.upsert')[0]();
  const active = bind(socket); // Same object, different generation.
  let staleCalls = 0;
  stale.on('connection.update', () => { staleCalls++; });
  socket.ev.emit('connection.update', { connection: 'open' });
  assert.equal(staleCalls, 0);
  assert.equal(active.current(), true);
  assert.equal(stale.current(), false);
  release(f.event('SUSPENDED_INBOUND'));
  await pending;
  assert.deepEqual(queue, []);
  assert.deepEqual(f.owner.dispatch({ op: 'read', chat: 'CUSTOMER' }).messages, []);
});

test('bounded snapshot survives queue consumption, copies data and fences socket epochs', () => {
  const f = fixture();
  const queue = [];
  const input = f.event();
  enqueueOwnerMessage(queue, input, f.owner, f.state.socket);
  const before = structuredClone(queue);
  const first = f.owner.dispatch({ op: 'read', chat: 'CUSTOMER' });
  assert.equal(first.ok, true);
  assert.deepEqual(queue, before);
  assert.equal(first.messages[0].id, input.messageId);
  input.body = 'mutated in Hermes';
  first.messages[0].body = 'mutated by reader';
  queue.splice(0, queue.length);
  assert.equal(f.owner.dispatch({ op: 'read', chat: 'CUSTOMER' }).messages[0].body, 'Synthetic inbound');
  assert.deepEqual(f.owner.dispatch({ op: 'read', chat: 'OTHER' }).messages, []);
  const malformed = { ...f.event(), timestamp: Symbol('invalid') };
  enqueueOwnerMessage(queue, malformed, f.owner, f.state.socket);
  assert.equal(queue.at(-1), malformed);
  assert.deepEqual(f.owner.dispatch({ op: 'read', chat: 'CUSTOMER' }).messages, []);
  for (let i = 0; i < 120; i++) enqueueOwnerMessage(queue, f.event(`INBOUND_${i}`), f.owner, f.state.socket);
  assert.equal(f.owner.dispatch({ op: 'read', chat: 'CUSTOMER' }).messages.length, 50);
  f.advance(24 * 60 * 60 * 1000);
  assert.deepEqual(f.owner.dispatch({ op: 'read', chat: 'CUSTOMER' }).messages, []);
  enqueueOwnerMessage(queue, f.event(), f.owner, f.state.socket);
  f.owner.reset();
  assert.deepEqual(f.owner.dispatch({ op: 'read', chat: 'CUSTOMER' }).messages, []);
  const oldSocket = f.state.socket;
  f.state.socket = { user: { id: oldSocket.user.id } };
  enqueueOwnerMessage(queue, f.event(), f.owner, oldSocket);
  assert.deepEqual(f.owner.dispatch({ op: 'read', chat: 'CUSTOMER' }).messages, []);
  enqueueOwnerMessage(queue, f.event(), f.owner, f.state.socket);
  f.state.socket.user.id = 'ACCOUNT_B@synthetic';
  assert.equal(f.owner.dispatch({ op: 'status' }).status.number_bound, false);
  assert.equal(f.owner.dispatch({ op: 'read', chat: 'CUSTOMER' }).ok, false);
  f.state.socket.user.id = oldSocket.user.id;
  assert.deepEqual(f.owner.dispatch({ op: 'read', chat: 'CUSTOMER' }).messages, []);
  f.state.connected = false;
  assert.equal(f.owner.dispatch({ op: 'status' }).status.connected, false);
  assert.equal(f.owner.dispatch({ op: 'read', chat: 'CUSTOMER' }).ok, false);
});

test('authenticated surface is explicit, private, alias scoped and disabled by default', () => {
  const f = fixture();
  const proof = f.owner.dispatch({ op: 'status' }).status;
  assert.equal(proof.number_bound, true);
  assert.equal(proof.authenticated_owner, true);
  assert.equal(proof.company, 'mensura');
  assert.equal(proof.observed_at, new Date(Date.UTC(2026, 11, 21, 12)).toISOString());
  assert.notEqual(proof.owner_instance, fixture().owner.dispatch({ op: 'status' }).status.owner_instance);
  assert.equal(JSON.stringify(proof).includes('ACCOUNT_'), false);
  f.policy.chats.NEW = 'CHAT_C@s.whatsapp.net';
  for (const request of [null, [], {}, { op: 'send' }, { op: 'typing' }, { op: 'read', chat: 'NEW' },
    { op: 'read', chat: 'CHAT_A@s.whatsapp.net' }, { op: 'status', extra: true },
    { op: 'read', chat: 'CUSTOMER', limit: 10000 }]) {
    assert.deepEqual(f.owner.dispatch(request), { ok: false, error: 'owner_capability_denied' });
  }
  for (const overrides of [{ policy: null }, { secret: '' }, { policy: { enabled: true } }]) {
    const disabled = fixture(overrides).owner;
    assert.equal(disabled.dispatch({ op: 'status' }).ok, false);
    assert.equal(disabled.dispatch({ op: 'read', chat: 'CUSTOMER' }).ok, false);
  }
  for (const changes of [{ isGroup: true }, { readReceiptKey: { fromMe: true } },
    { timestamp: NaN }, { timestamp: Date.UTC(2030, 0) / 1000 }, { body: 'x'.repeat(2001) }]) {
    f.owner.capture({ ...f.event(), ...changes }, f.state.socket);
  }
  assert.deepEqual(f.owner.dispatch({ op: 'read', chat: 'CUSTOMER' }).messages, []);
  const stack = [];
  const app = { post: (_path, handler) => stack.push(handler) };
  // Exercise the actual auth middleware ahead of the actual mounted handler,
  // without creating a listener or importing the side-effecting bridge entry.
  const auth = createBridgeAuthMiddleware(f.secret);
  mountTrustedOwner(app, f.owner);
  function call(authorization) {
    const res = { code: 200, set() { return this; }, status(code) { this.code = code; return this; },
      json(body) { this.body = body; return this; } };
    const req = { headers: { authorization }, body: { op: 'status' } };
    auth(req, res, () => stack[0](req, res));
    return res;
  }
  assert.equal(call('').code, 401);
  assert.equal(call(`Bearer ${f.secret}`).body.status.number_bound, true);
  const dir = mkdtempSync(join(tmpdir(), 'owner-policy-'));
  try {
    const file = join(dir, 'policy.json');
    writeFileSync(file, JSON.stringify(f.policy), { mode: 0o600 });
    assert.deepEqual(loadOwnerPolicy(file), f.policy);
    chmodSync(file, 0o644);
    assert.throws(() => loadOwnerPolicy(file));
    symlinkSync(file, join(dir, 'link'));
    assert.throws(() => loadOwnerPolicy(join(dir, 'link')));
    assert.equal(loadOwnerPolicy(''), null);
  } finally { rmSync(dir, { recursive: true, force: true }); }
});


test('pinned policy bytes reject changed scope even with a valid policy', () => {
  const f = fixture();
  const dir = mkdtempSync(join(tmpdir(), 'owner-policy-pinned-'));
  try {
    const file = join(dir, 'policy.json');
    const bytes = JSON.stringify(f.policy);
    const hash = createHash('sha256').update(bytes).digest('hex');
    writeFileSync(file, bytes, { mode: 0o600 });
    assert.deepEqual(loadOwnerPolicy(file, hash), f.policy);
    writeFileSync(file, JSON.stringify({ ...f.policy, chats: { ...f.policy.chats, NEW_SCOPE: 'SYNTHETIC_B@s.whatsapp.net' } }));
    assert.throws(() => loadOwnerPolicy(file, hash));
    assert.throws(() => loadOwnerPolicy(file, 'invalid'));
    assert.throws(() => loadOwnerPolicy('', hash));
  } finally { rmSync(dir, { recursive: true, force: true }); }
});
