// One request, one selected editor. Only the fixed reader below can be sent.
import {createServer} from 'node:http';
import {randomUUID} from 'node:crypto';
import {pathToFileURL} from 'node:url';
import {WebSocketServer} from 'ws';

export async function reader(eda, expected) {
  const get = async () => {
    const d=await eda.dmt_SelectControl.getCurrentDocumentInfo();
    const p=await eda.dmt_Project.getCurrentProjectInfo();
    if (!p?.name || d?.documentType!==3 || !d.uuid) throw Error("NO_ACTIVE_PCB");
    if (expected && expected!==p.name) throw Error("PROJECT_MISMATCH");
    if (p.uuid && d.parentProjectUuid && p.uuid!==d.parentProjectUuid) throw Error("PROJECT_MISMATCH");
    return {project:p.name, parent:d.parentProjectUuid||p.uuid||null, uuid:d.uuid, tab:d.tabId,
            modified:p.lastModifiedAt??null};
  };
  const before=await get();
  const counts=async()=> {
    const r={};
    for (const [key,api] of [['LINE',eda.pcb_PrimitiveLine],['VIA',eda.pcb_PrimitiveVia],['COMPONENT',eda.pcb_PrimitiveComponent]]) {
      try { const rows=await api.getAll();if(Array.isArray(rows))r[key]=rows.length; } catch {}
    }
    return r;
  };
  const first=await counts();
  const f=await eda.sys_FileManager.getProjectFile('RoutingReview',undefined,'epro2');
  if (!f || !f.size || f.size>64*1024*1024) throw Error("EXPORT_UNAVAILABLE");
  const buf=new Uint8Array(await f.arrayBuffer());
  const second=await counts();
  if(JSON.stringify(before)!==JSON.stringify(await get()) || JSON.stringify(first)!==JSON.stringify(second))
    throw Error("EDITOR_CHANGED");
  const alphabet='ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
  const chunks=[];
  let s='';
  for(let i=0;i<buf.length;i+=3){
    const a=buf[i]<<16|buf[i+1]<<8|buf[i+2];
    s+=alphabet[a>>>18]+alphabet[a>>>12&63]+(i+1<buf.length?alphabet[a>>>6&63]:'=')+(i+2<buf.length?alphabet[a&63]:'=');
    if(s.length>=32768){chunks.push(s);s=''}
  }
  chunks.push(s);
  return {...before,counts:second,size:buf.length,body:chunks.join('')};
}

export function once(expected,waitMs,ports=[49620,49621,49622,49623,49624,49625,49626,49627,49628,49629],ready=null){
  return new Promise((resolve,reject)=>{
    const service='easyeda-bridge', id=randomUUID();
    const server=createServer((req,res)=>{
      if(req.url==='/health' && req.method==='GET'){
        res.writeHead(200,{'Content-Type':'application/json'}).end(JSON.stringify({service,edaWindowCount:peers.size}));
      }else res.writeHead(404).end();
    });
    const ws=new WebSocketServer({server,path:'/eda',maxPayload:92*1024*1024,perMessageDeflate:false});
    const peers=new Map();
    let fired=false,closed=false,settle,deadline=setTimeout(()=>finish('GATEWAY_TIMEOUT'),waitMs);
    function finish(err,data){
      if(closed)return;
      closed=true;
      clearTimeout(deadline);clearTimeout(settle);
      for(const client of ws.clients)client.terminate();
      ws.close();server.close();server.closeAllConnections();
      if(err)reject(Error(err));else resolve(data);
    }
    ws.on('connection',client=>{
      client.on('error',()=>finish('CONNECTION_ERROR'));
      client.send(JSON.stringify({type:'handshake',service,clientType:'eda',timestamp:Date.now()}));
      client.on('close',()=>{if(peers.has(client))finish('EDITOR_CLOSED')});
      client.on('message',raw=>{
        let m;
        try{m=JSON.parse(raw.toString())}catch{return finish('INVALID_MESSAGE')}
        if(m.type==='ping')return client.send(JSON.stringify({type:'pong',id:m.id,timestamp:Date.now()}));
        if(m.type==='register' && m.windowId){
          if(peers.has(client))return;
          peers.set(client,m.windowId);
          if(peers.size!==1)return finish('MULTIPLE_WINDOWS');
          settle=setTimeout(()=>{
            if(closed || client.readyState!==1)return;
            fired=true;
            clearTimeout(deadline);deadline=setTimeout(()=>finish('EXPORT_TIMEOUT'),45000);
            const code='return await ('+reader.toString()+')(eda,'+JSON.stringify(expected)+');';
            client.send(JSON.stringify({type:'execute',id,code,windowId:m.windowId,timestamp:Date.now()}));
          },650);
        }
        if(!fired||!peers.has(client)||m.id!==id)return;
        if(m.type==='result')finish(null,m.result);
        if(m.type==='error')finish(String(m.error||'EXPORT_ERROR').slice(0,240));
      });
    });
    ws.on('error',e=>{if(e.code!=='EADDRINUSE')finish('SOCKET_ERROR')});
    let i=0;
    function bind(){
      if(closed)return;
      if(i===ports.length)return finish('NO_PORT');
      server.listen(ports[i++],'127.0.0.1');
    }
    server.on('error',e=>e.code==='EADDRINUSE'?bind():finish('BIND_ERROR'));
    if(ready)server.once('listening',()=>ready(server.address().port));
    bind();
  });
}

if(process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href){
  try{
    const expected=JSON.parse(process.argv[2]||'null');
    const result=await once(expected,Number(process.argv[3]||20000));
    process.stdout.write(JSON.stringify(result));
  }catch(e){console.error(e.message);process.exitCode=2}
}
