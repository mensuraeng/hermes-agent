// Local read-only audit for the Arco WhatsApp bridges (MENSURA 3000, MIA 3003).
// Kept in its own file so upstream updates of bridge.js/bridge_helpers.js do not delete it.
// Every inbound/outbound message and every status update is appended as one JSONL line.
// Restored by Raquel on 28/10/2026 after an update dropped the audit helpers.
import path from 'path';
import { appendFileSync, chmodSync, closeSync, mkdirSync, openSync } from 'fs';

export function createReadonlyAudit({ path: auditPath, enabled = true } = {}) {
  const metrics = { enabled: Boolean(enabled), ready: false, writeCount: 0, initErrors: 0, writeErrors: 0, lastAuditAt: null, lastAuditErrorAt: null };
  if (!metrics.enabled) return { append: () => false, health: () => ({ ...metrics }) };
  try {
    if (!auditPath) throw new Error('audit path not configured');
    mkdirSync(path.dirname(auditPath), { recursive: true, mode: 0o700 });
    closeSync(openSync(auditPath, 'a', 0o600));
    chmodSync(auditPath, 0o600);
    metrics.ready = true;
  } catch { metrics.initErrors += 1; metrics.lastAuditErrorAt = new Date().toISOString(); }
  function append(record) {
    if (!metrics.ready) return false;
    try {
      appendFileSync(auditPath, `${JSON.stringify(record)}\n`, { encoding: 'utf8', mode: 0o600 });
      metrics.writeCount += 1; metrics.lastAuditAt = new Date().toISOString(); return true;
    } catch { metrics.writeErrors += 1; metrics.lastAuditErrorAt = new Date().toISOString(); return false; }
  }
  return { append, health: () => ({ ...metrics }) };
}

function contactCards(content) {
  const list = [];
  const one = content?.contactMessage ? [content.contactMessage] : [];
  const many = content?.contactsArrayMessage?.contacts || [];
  for (const c of [...one, ...many]) {
    const v = String(c?.vcard || '');
    const waid = (v.match(/waid=(\d+)/) || [])[1] || '';
    const tel = (v.match(/TEL[^:]*:([+\d][\d\s\-()]+)/) || [])[1] || '';
    list.push({ displayName: c?.displayName || '', waid, tel: tel.trim() });
  }
  return list;
}

export function makeAuditors({ auditPath, enabled }) {
  const audit = createReadonlyAudit({ path: auditPath, enabled });
  function message(msg, content, chatId, senderId, isGroup) {
    try {
      const c = content || {};
      let body = ''; let mediaType = ''; let messageType = 'protocol';
      if (c.conversation) { body = c.conversation; messageType = 'text'; }
      else if (c.extendedTextMessage?.text) { body = c.extendedTextMessage.text; messageType = 'text'; }
      else if (c.imageMessage) { body = c.imageMessage.caption || ''; mediaType = 'image'; messageType = 'media'; }
      else if (c.videoMessage) { body = c.videoMessage.caption || ''; mediaType = 'video'; messageType = 'media'; }
      else if (c.audioMessage) { mediaType = 'audio'; messageType = 'media'; }
      else if (c.documentMessage) { body = c.documentMessage.caption || c.documentMessage.fileName || ''; mediaType = 'document'; messageType = 'media'; }
      else if (c.stickerMessage) { mediaType = 'sticker'; messageType = 'media'; }
      else if (c.reactionMessage) body = c.reactionMessage.text || '';
      else if (!msg?.message) messageType = 'null';
      let contacts;
      const cards = contactCards(c);
      if (cards.length) { contacts = cards; body = cards.map((k) => `[Contact: ${k.displayName} ${k.waid || k.tel}]`).join(' '); mediaType = 'contact'; messageType = 'contact'; }
      audit.append({ ts: new Date().toISOString(), id: msg?.key?.id || '', accountKey: 'default', fromMe: Boolean(msg?.key?.fromMe), chatId, senderId, isGroup, messageType, mediaType, body, messageKeys: Object.keys(msg?.message || {}), ...(contacts ? { contacts } : {}) });
    } catch { /* audit never breaks routing */ }
  }
  function update(key, upd) {
    try {
      audit.append({ ts: new Date().toISOString(), id: key?.id || '', accountKey: 'default', fromMe: Boolean(key?.fromMe), chatId: key?.remoteJid || '', senderId: key?.participant || key?.remoteJid || '', isGroup: String(key?.remoteJid || '').endsWith('@g.us'), messageType: 'protocol', mediaType: '', body: '', eventKind: 'messages.update', updateKeys: Object.keys(upd || {}), status: Number.isFinite(upd?.status) ? upd.status : null, messageTimestamp: upd?.messageTimestamp || null });
    } catch { /* idem */ }
  }
  return { message, update, append: audit.append, health: audit.health };
}
