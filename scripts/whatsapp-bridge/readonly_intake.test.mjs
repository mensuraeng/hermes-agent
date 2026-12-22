import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { pathToFileURL, fileURLToPath } from 'node:url';

// Actual bridge entry point with a synthetic socket; no account/session/network
// beyond its loopback HTTP listener. Every fixture is generated here.
test('actual intake gates retention and leaves all history to its recovery owner', async (t) => {
  const source = path.dirname(fileURLToPath(import.meta.url));
  const root = fs.mkdtempSync(path.join(fs.realpathSync(os.tmpdir()), 'intake-contract-'));
  const baileys = pathToFileURL(path.join(source, 'node_modules/@whiskeysockets/baileys/lib/index.js')).href;
  const socket = path.join(root, 'socket.mjs');
  fs.writeFileSync(socket, `
    export * from ${JSON.stringify(baileys)};
    import {initAuthCreds} from ${JSON.stringify(baileys)};
    import {EventEmitter} from 'node:events';
    import {Readable} from 'node:stream';
    export let current;
    export const downloads=[];
    export async function useMultiFileAuthState(){const creds=initAuthCreds();creds.me={id:'owner@lid'};return {state:{creds},saveCreds(){}}}
    export async function fetchLatestBaileysVersion(){return {version:[2,3000,1]}}
    export async function fetchLatestWaWebVersion(){return {version:[2,3000,1]}}
    export async function downloadMediaMessage(msg,format){downloads.push({id:msg.key.id,format});return format==='stream'?Readable.from([Buffer.from('fixture')]):Buffer.from('fixture')}
    export function makeWASocket({auth}){
      current={ev:new EventEmitter(),ws:new EventEmitter(),authState:auth,user:{id:'owner@lid'},async sendPresenceUpdate(){},async readMessages(){},async groupMetadata(){return {subject:'synthetic',participants:[]}}};
      setImmediate(()=>{current.ev.emit('connection.update',{connection:'open'});process.send({ready:true})});return current;
    }
  `);
  fs.writeFileSync(path.join(root, 'entry.mjs'), `
    import {registerHooks} from 'node:module';
    registerHooks({resolve(s,c,next){if(s==='@whiskeysockets/baileys')return {url:${JSON.stringify(pathToFileURL(socket).href)},shortCircuit:true};return next(s,c)}});
    const fixture=await import(${JSON.stringify(pathToFileURL(socket).href)});
    await import(${JSON.stringify(pathToFileURL(path.join(source,'bridge.js')).href)});
    process.on('message',async ({event,payload})=>{
      try {await Promise.all(fixture.current.ev.listeners(event).map(fn=>fn(payload)));process.send({downloads:fixture.downloads})}
      catch {process.send({error:'synthetic dispatch failed'})}
    });
  `);
  const session = path.join(root, 'session');
  const child = spawn(process.execPath, [path.join(root,'entry.mjs'), '--session',session,'--port','0','--mode','bot'], {
    env: { PATH: process.env.PATH, HOME: root, TMPDIR: root, WHATSAPP_ALLOWED_USERS: 'allowed@lid',
      WHATSAPP_GROUP_POLICY:'allowlist', WHATSAPP_GROUP_ALLOWED_USERS:'allowed@g.us',
      HERMES_IMAGE_CACHE_DIR:path.join(root,'images'), HERMES_AUDIO_CACHE_DIR:path.join(root,'audio'),
      HERMES_DOCUMENT_CACHE_DIR:path.join(root,'documents'), HERMES_WHATSAPP_BRIDGE_TOKEN:'synthetic-token' },
    stdio:['ignore','pipe','pipe','ipc'],
  });
  let output='';child.stdout.on('data',data=>output+=data);child.stderr.on('data',data=>output+=data);
  t.after(async()=>{if(child.exitCode===null){const exit=once(child,'exit');child.kill();await exit}fs.rmSync(root,{recursive:true,force:true})});
  const receive = async () => {
    const abort = AbortSignal.timeout(10000);
    try { return (await once(child,'message',{signal:abort}))[0]; }
    catch { assert.fail(`fixture failed: ${output}`); }
  };
  assert.equal((await receive()).ready,true);
  const dispatch = async (event,payload) => { const response=receive();child.send({event,payload});const value=await response;assert(!value.error);return value; };
  const msg=(id,chat='allowed@lid')=>({key:{id,remoteJid:chat,participant:chat.endsWith('@g.us')?'allowed@lid':undefined},
    message:{documentMessage:{mimetype:'application/pdf',fileLength:7,fileName:'synthetic.pdf'}}});
  for(const syncType of [0,1,6]) {
    const value=await dispatch('messaging-history.set',{syncType,peerDataRequestSessionId:'synthetic-request',messages:[msg(`history-${syncType}`)]});
    assert.equal(value.downloads.length,0,'history responses have exactly one owner outside the archive');
  }
  await dispatch('messages.upsert',{type:'notify',messages:[msg('dm-denied','denied@lid'),msg('group-denied','denied@g.us')]});
  const transient=msg('ephemeral');transient.message={ephemeralMessage:{message:transient.message}};
  await dispatch('messages.upsert',{type:'notify',messages:[transient]});
  const admitted=[msg('dm'),msg('group','allowed@g.us')];
  await dispatch('messages.upsert',{type:'notify',messages:admitted});
  const final=await dispatch('messages.upsert',{type:'append',messages:admitted});
  const rows=fs.readFileSync(path.join(session,'readonly-messages.jsonl'),'utf8').trim().split('\n').map(JSON.parse);
  assert.deepEqual(rows.filter(r=>r.id.endsWith(':m')).map(r=>r.id),['dm:m','group:m']);
  assert.equal(final.downloads.filter(r=>r.format==='stream').length,2);
  assert.equal(final.downloads.some(r=>r.id.includes('denied')),false);
});
