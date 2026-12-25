import assert from 'node:assert/strict';
import {once,reader} from './live.mjs';
import WebSocket from 'ws';
const data=new Uint8Array([80,75,0,1,2,3,4]);
let uuid='d';
const fake={
  dmt_Project:{getCurrentProjectInfo:async()=>({name:'mock',uuid:'p'})},
  dmt_SelectControl:{getCurrentDocumentInfo:async()=>({documentType:3,uuid,parentProjectUuid:'p',tabId:'tab'})},
  sys_FileManager:{getProjectFile:async()=>new Blob([data])},
  pcb_PrimitiveLine:{getAll:async()=>[0,1,2]}
};
assert.equal((await reader(fake,null)).body,Buffer.from(data).toString('base64'));
await assert.rejects(reader(fake,'another'),/PROJECT_MISMATCH/);
await assert.rejects(reader({...fake,sys_FileManager:{getProjectFile:async()=>{uuid='new';return new Blob([data])}}},null),/EDITOR_CHANGED/);
await assert.rejects(reader({...fake,dmt_SelectControl:{getCurrentDocumentInfo:async()=>({documentType:1})}},null),/NO_ACTIVE_PCB/);
function client(port,windowId){
 const c=new WebSocket('ws://127.0.0.1:'+port+'/eda');
 c.on('message',async raw=>{
  const m=JSON.parse(raw.toString());
  if(m.type==='handshake')c.send(JSON.stringify({type:'register',windowId}));
  if(m.type==='execute'){
   assert.equal(m.code,'return await ('+reader.toString()+')(eda,"mock");');
   c.send(JSON.stringify({id:m.id,type:'result',result:await reader(fake,'mock')}));
  }
 });
}
const out=await once('mock',3000,[0],p=>client(p,'tab'));
assert.equal(out.counts.LINE,3);
await assert.rejects(once('mock',3000,[0],p=>{client(p,'a');client(p,'b')}),/MULTIPLE_WINDOWS/);
await assert.rejects(once('mock',80,[0]),/GATEWAY_TIMEOUT/);
console.log("Mock editor, handshake, export, identity, active-document changes, multiple windows and timeout OK");
