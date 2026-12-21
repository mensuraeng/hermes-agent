import { createHash, createHmac, randomUUID, timingSafeEqual } from 'node:crypto';
import { openSync, closeSync, fstatSync, readFileSync, constants } from 'node:fs';

const ALIAS = /^[A-Z_]{1,64}$/;
const HEX = /^[a-f0-9]{64}$/;
const MAX_ROWS = 100;
const MAX_AGE = 24 * 60 * 60 * 1000;

export function identityCommitment(secret, identity) {
  const canonical = String(identity || '').replace(/:\d+(?=@)/, '');
  return createHmac('sha256', secret).update('mensura-owner-identity-v1\0').update(canonical).digest('hex');
}

// Only an explicitly selected, private non-secret policy may enable this surface.
export function loadOwnerPolicy(filename, expectedHash = '') {
  if (!filename) {
    if (expectedHash) throw new Error('owner_policy_invalid');
    return null;
  }
  const fd = openSync(filename, constants.O_RDONLY | constants.O_NOFOLLOW);
  try {
    const st = fstatSync(fd);
    if (!st.isFile() || st.uid !== process.getuid() || (st.mode & 0o077) || st.size > 16384) {
      throw new Error('owner_policy_invalid');
    }
    const bytes = readFileSync(fd);
    if (expectedHash && (!HEX.test(expectedHash)
        || createHash('sha256').update(bytes).digest('hex') !== expectedHash)) {
      throw new Error('owner_policy_invalid');
    }
    return JSON.parse(bytes.toString('utf8'));
  } finally {
    closeSync(fd);
  }
}

export function createTrustedOwner({ secret, policy, socketState, now = Date.now }) {
  const instance = randomUUID();
  // Copy policy so a caller cannot widen an existing capability by mutation.
  const cfg = policy ? structuredClone(policy) : null;
  const enabled = Boolean(secret && cfg?.enabled === true && cfg.company === 'mensura'
    && HEX.test(cfg.identity_commitment) && cfg.chats && typeof cfg.chats === 'object'
    && !Array.isArray(cfg.chats) && Object.keys(cfg.chats).length > 0
    && Object.keys(cfg.chats).length <= 50
    && Object.entries(cfg.chats).every(([alias, id]) => ALIAS.test(alias)
      && typeof id === 'string' && id.length <= 128 && id.endsWith('@s.whatsapp.net'))
    && new Set(Object.values(cfg.chats)).size === Object.keys(cfg.chats).length);
  const rows = [];
  let priorSocket;
  let priorIdentity;
  function observation() {
    const state = socketState();
    const identity = state.socket?.user?.id;
    if (state.socket !== priorSocket || identity !== priorIdentity || state.connected !== true) rows.length = 0;
    priorSocket = state.socket;
    priorIdentity = identity;
    const bound = Boolean(enabled && identity && timingSafeEqual(
      Buffer.from(identityCommitment(secret, identity), 'hex'), Buffer.from(cfg.identity_commitment, 'hex')));
    return {
      company: 'mensura', connected: state.connected === true && Boolean(identity),
      number_bound: bound, authenticated_owner: enabled,
      owner_instance: instance, observed_at: new Date(now()).toISOString(),
    };
  }
  function allowed() {
    const proof = observation();
    if (!enabled || !proof.connected || !proof.number_bound) throw new Error('owner_unavailable');
    return proof;
  }
  function capture(event, sourceSocket) {
    const proof = observation();
    if (!enabled || !proof.connected || !proof.number_bound || sourceSocket !== priorSocket) return;
    const alias = Object.keys(cfg.chats).find(key => cfg.chats[key] === event.chatId);
    const timestamp = Number(event.timestamp) * 1000;
    if (!alias || event.isGroup !== false || event.readReceiptKey?.fromMe !== false
        || typeof event.messageId !== 'string' || !event.messageId || event.messageId.length > 128
        || typeof event.body !== 'string' || !event.body || event.body.length > 2000
        || !Number.isFinite(timestamp) || timestamp > now() || now() - timestamp >= MAX_AGE) return;
    const row = { chat: alias, id: event.messageId, fromMe: false,
      ts: new Date(timestamp).toISOString(), body: event.body };
    const old = rows.findIndex(item => item.chat === alias && item.id === row.id);
    if (old >= 0) rows.splice(old, 1);
    rows.push(row);
    if (rows.length > MAX_ROWS) rows.shift();
  }
  function dispatch(request) {
    try {
      if (!request || typeof request !== 'object' || Array.isArray(request)) throw new Error();
      const keys = Object.keys(request).sort().join(',');
      if (request.op === 'status' && keys === 'op') {
        if (!enabled) throw new Error();
        return { ok: true, status: observation() };
      }
      if (request.op !== 'read' || keys !== 'chat,op'
          || !ALIAS.test(request.chat) || !Object.hasOwn(cfg?.chats || {}, request.chat)) throw new Error();
      const proof = allowed();
      const cutoff = now() - MAX_AGE;
      const snapshot = rows.filter(row => row.chat === request.chat && Date.parse(row.ts) > cutoff).slice(-50);
      return { ok: true, status: proof, messages: structuredClone(snapshot) };
    } catch {
      return { ok: false, error: 'owner_capability_denied' };
    }
  }
  return Object.freeze({ capture, dispatch, reset: () => { rows.length = 0; } });
}

export function enqueueOwnerMessage(queue, event, owner, sourceSocket) {
  try {
    owner.capture(event, sourceSocket);
  } catch {
    // A malformed inbound must close the extension without disrupting Hermes.
    owner.reset();
  }
  queue.push(event);
}

// Bind at registration, never at event delivery. The token also fences reuse of
// the same socket object; identity equality alone does not identify a generation.
export function createSocketCallbacks(currentSocket) {
  let generation;
  return socket => {
    const token = {};
    generation = token;
    const current = () => generation === token && currentSocket() === socket;
    return Object.freeze({
      current,
      on(name, callback) {
        socket.ev.on(name, (...args) => {
          if (current()) return callback(...args);
        });
      },
    });
  };
}

// Mount only behind the existing owner authentication middleware. Never hand its
// bearer to the isolated bot; a trusted broker translates the fixed operations.
export function mountTrustedOwner(app, owner) {
  app.post('/owner-capability', (req, res) => {
    const result = owner.dispatch(req.body);
    res.set('Cache-Control', 'no-store');
    res.status(result.ok ? 200 : 403).json(result);
  });
}
