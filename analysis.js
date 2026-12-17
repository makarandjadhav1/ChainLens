"use strict";

const exportManifest = new Map();
function registerExport(parent,name,hash,query,request){
  const at=new Date().toISOString();
  exportManifest.set(name,{name,sha256:hash,exported_at:at});
  const button=document.createElement("button");
  button.className="quiet";
  button.textContent="Save manifest";
  button.onclick=()=>download(JSON.stringify({algorithm:"SHA-256",files:[...exportManifest.values()]},null,2),
    "application/json","ChainLens-manifest.json");
  parent.append(button);
  request("export",{q:query,digest:hash}).catch(()=>parent.append(" Audit entry unavailable."));
}

class InvestigationGraph extends SpendGraph {
  constructor(host,model,open){
    super(host,model,open);
    const title=host.querySelector("h2");
    title.textContent=model.title;
    host.querySelectorAll(".panel-title span").forEach(el=>el.remove());
    const input=host.querySelector("input");
    input.placeholder="Find address or hash";
    input.oninput=()=>{
      const q=input.value.trim().toLowerCase();
      this.match=new Set(model.nodes.filter(n=>q&&[n.id,n.value,n.title,n.text,...(n.search||[])].some(x=>x?.toLowerCase().includes(q))).map(n=>n.id));
      this.draw();
    };
    this.svg.setAttribute("aria-label",model.title);
  }
  layout(){
    this.positions.clear();
    for(const t of this.trace.nodes)this.positions.set(t.id,{x:t.x,y:t.y,t});
    this.draw();
    this.fit();
  }
  inspect(id){
    if(this.last===id && performance.now()-this.clicked<420 && this.trace.expand){
      this.trace.expand(id);
      this.last=null;
      return;
    }
    this.clicked=performance.now();
    this.last=id;
    super.inspect(id);
  }
  bounds(){
    if(!this.positions.size)return [0,0,400,140];
    const [x,y,w,h]=super.bounds();
    return [x-10,y-15,Math.max(w+20,330),Math.max(h+30,240)];
  }
  draw(){
    this.svg.replaceChildren();
    this.mini.replaceChildren();
    const add=this.element.bind(this);
    const nearby=new Set([this.selected]);
    const routes=new Map();
    for(const e of this.links){
      const a=this.positions.get(e.source),b=this.positions.get(e.destination);
      if(!a||!b)continue;
      const selected=[e.source,e.destination].includes(this.selected);
      if(selected){nearby.add(e.source);nearby.add(e.destination);}
      const color=selected?"#50e4bf":e.color||"#60a5fa";
      const key=e.source+e.destination;
      const index=routes.get(key)||0;
      routes.set(key,index+1);
      const offset=index*35;
      let x=a.x,y=a.y,u=b.x,v=b.y,d,midX=(x+u)/2,midY=(y+v)/2;
      let arrow;
      if(this.trace.tree){
        y-=35;v+=35;
        d="M"+x+" "+y+" C"+x+" "+midY+" "+u+" "+midY+" "+u+" "+v;
        arrow="M"+u+" "+v+"l-5 10h10z";
      }else if(Math.abs(u-x)>210){
        const sign=Math.sign(u-x);
        x+=sign*99;u-=sign*99;
        d="M"+x+" "+y+" Q"+midX+" "+(midY-offset)+" "+u+" "+v;
        midY-=offset/2;
        arrow="M"+u+" "+v+"l"+(-sign*10)+" -5v10z";
      }else{
        x+=99;u+=99;
        const reach=80+offset;
        d="M"+x+" "+(y-13)+" C"+(x+reach)+" "+(y-75)+" "+(u+reach)+" "+(v+75)+" "+u+" "+(v+13);
        midX+=100+reach*.7;
        arrow="M"+u+" "+(v+13)+"l10 -5v10z";
      }
      const line=add(this.svg,"path",{d,stroke:color,"stroke-width":selected?3:1.8,fill:"none","stroke-dasharray":e.dash||"none"});
      add(line,"title",{},e.hint||e.label||"Double SHA-256");
      add(this.svg,"path",{d:arrow,fill:color});
      if(e.label){
        const text=add(this.svg,"text",{x:midX,y:midY-7,"text-anchor":"middle","font-size":11,"font-family":"monospace",
          fill:color,stroke:"#0b1220","stroke-width":4,"paint-order":"stroke"},e.label.slice(0,25));
        add(text,"title",{},e.hint||e.label);
      }
    }
    for(const [id,{x,y,t}] of this.positions){
      const color=t.color||"#64748b";
      const g=add(this.svg,"g",{transform:"translate("+x+" "+y+")","data-id":id,tabindex:0,role:"button",
        "aria-label":t.title,opacity:this.match?.size&&!this.match.has(id)?.25:1});
      g.onkeydown=e=>{if(e.key==="Enter")this.inspect(id);};
      add(g,"title",{},t.value||t.title);
      add(g,"rect",{x:-99,y:-35,width:198,height:70,rx:11,fill:"#121f31",stroke:color,
        "stroke-width":nearby.has(id)||this.match?.has(id)?3:1.4});
      const style={fill:color,"font-family":"monospace","text-anchor":"middle","font-size":13};
      add(g,"text",{...style,y:-7},t.title.slice(0,23));
      add(g,"text",{...style,fill:"#e7effc",y:16},t.text);
      add(this.mini,"rect",{x:x-99,y:y-35,width:198,height:70,rx:8,fill:color});
    }
    this.mapBox=add(this.mini,"rect",{stroke:"#fff","stroke-width":5,fill:"none"});
    this.mini.setAttribute("viewBox",this.bounds().join(" "));
    this.update();
  }
}

function startAnalysis(ui){
  const {$,escape:h,short,date,url,link,copy,panel,facts,fold,table,storage,warn,message,request,job,
    provenance,results,params,mode,path,pdf}=ui;
  const action=path.slice(1),eth=["contract","funds"].includes(action);
  const provider=$("provider");
  const evm=()=>({evm:provider.value});
  const q=$("query").value.trim();
  const tiny=v=>v?v.slice(0,9)+"…"+v.slice(-7):"Unknown";
  const detail=v=>JSON.stringify(v,null,2);
  const renderFacts=obj=>facts(Object.fromEntries(Object.entries(obj).map(([k,v])=>[k,h(v)])));
  const notice="No automated finding establishes ownership, intent or wrongdoing.";
  const asset=e=>e.symbol||e.asset;
  const quantity=e=>(e.normalized??e.raw_amount+" raw")+" "+asset(e)+(e.token_id!=null?" #"+e.token_id:"");
  let data,record,visual,animation,model,reportRows=[],summary="",sections=[];
  let collapsed=new Set(),extras=new Map(),graphLabels=new Map();
  if(eth)provider.onchange=()=>location.href=url(path,q,evm());
  else if(action==="merkle")provider.onchange=()=>location.href=provider.value==="demo"?"/?mode=demo":
    "/merkle?"+new URLSearchParams({mode:provider.value,q});
  for(const field of $("lookup").querySelectorAll("input,select")){
    if(params.has(field.id)&&field.id!=="query")field.value=params.get(field.id);
  }
  $("lookup").onsubmit=e=>{
    e.preventDefault();
    const query=$("query").value.trim();
    const opts=eth?evm():{};
    for(const f of $("lookup").querySelectorAll("input,select"))if(f.id!=="query"&&f.value)opts[f.id]=f.value;
    location.href=url(path,query,opts);
  };
  function choices(){
    const opts=eth?evm():{};
    for(const field of $("lookup").querySelectorAll("input,select")){
      if(field.id==="query"||!field.value)continue;
      opts[field.id]=field.type==="datetime-local"?Math.floor(Date.parse(field.value+"Z")/1000):field.value;
    }
    return opts;
  }
  function graphShell(){
    return '<section class="panel" id="plot"></section><aside id="selection" class="panel pad" hidden></aside>';
  }
  function inspect(html){
    const box=$("selection");
    box.hidden=false;
    box.innerHTML='<button class="quiet" id="closeItem">Close</button>'+html;
    if(document.fullscreenElement)$("plot").append(box);
    $("closeItem").onclick=()=>box.hidden=true;
  }
  function showGraph(newModel,open){
    model=newModel;
    const aside=$("selection");
    if(aside&&$("plot").contains(aside))$("plot").after(aside);
    visual=new InvestigationGraph($("plot"),model,open);
  }
  async function vault(){
    const page=Number(params.get("page")||1);
    const d=await request("vault",{page});
    results.innerHTML=panel("Evidence collection · "+(d.enabled?"Enabled":"Off"),
      '<p>Original responses are stored only when collection is enabled. Download verifies the recorded SHA-256 digest.</p>'+
      table(["Retrieved","Source","Bytes","SHA-256","Original"],d.evidence.map(r=>[h(r.retrieved),h(r.source),h(r.value),copy(r.sha256),
        '<button class="quiet" data-original="'+r.id+'">Download</button>']))+
      (!d.evidence.length?"<p>No saved responses on this page.</p>":""))+
      panel("Audit log · latest 5,000 actions",table(["UTC","Action","Input SHA-256","HTTP status or export SHA-256"],
        d.audit.map(r=>[h(r.retrieved),h(r.source),r.sha256?short(r.sha256):"—",h(r.value)])))+
      '<div class="inline">'+(page>1?link("/vault","","Previous",{page:page-1}):"")+(d.more?link("/vault","","Next",{page:page+1}):"")+'</div>';
    for(const b of document.querySelectorAll("[data-original]"))b.onclick=async()=>{
      const response=await fetch("/api/original?id="+b.dataset.original,{headers:{"X-ChainLens":"local"}});
      if(!response.ok)return warn("Original missing or checksum mismatch.");
      const entry=d.evidence.find(r=>String(r.id)===b.dataset.original);
      download(await response.blob(),"application/octet-stream",entry.sha256+".bin");
    };
  }
  function merkleModel(){
    const nodes=[],edges=[],steps=record.steps||[];
    const pass=record.state==="MERKLE PROOF VERIFIED";
    const finalColor=pass?"#22c55e":record.state==="MERKLE PROOF FAILED"?"#f87171":"#64748b";
    const append=(id,level,index,value,title,color,parent=null,role="path")=>{
      const n={id,level,index,value,title,color,parent,role,text:tiny(value),y:-level*158};
      nodes.push(n);
      if(parent)edges.push({source:id,destination:parent,color});
      return n;
    };
    function children(node){
      if(collapsed.has(node.id))return;
      for(const [i,item] of (extras.get(node.id)||[]).entries()){
        const child=append(node.id+"."+i,item.level,item.index,item.hash,item.duplicate?"Duplicate":item.level?"Subtree":"Leaf "+item.index,
          "#a78bfa",node.id,"sibling");
        children(child);
      }
    }
    for(let i=0;i<=steps.length;i++){
      const top=i===steps.length, parent=top?null:"p"+(i+1);
      const value=i===0?record.txid:steps[i-1].parent;
      append("p"+i,i,Math.floor((record.position||0)/2**i),value,top?(record.calculated_root?"Calculated root":"Transaction ID"):
        i?"Parent "+i:"Selected TXID",top?finalColor:i?"#f59e0b":"#60a5fa",parent);
      if(!top){
        const step=steps[i];
        const sibling=append("s"+i,i,step.duplicate?step.index:step.index^1,step.sibling,
          step.duplicate?"Duplicate":step.sibling_side+" sibling","#a78bfa",parent,"sibling");
        children(sibling);
      }
    }
    for(let i=0;i<=steps.length;i++){
      const row=nodes.filter(n=>n.level===i).sort((a,b)=>a.index-b.index);
      row.forEach((n,j)=>n.x=(j-(row.length-1)/2)*244);
    }
    return {nodes,edges,title:"Merkle inclusion path",tree:true,expand:id=>openHash(id,true)};
  }
  async function openHash(id,expand=false){
    const node=model.nodes.find(n=>n.id===id);
    const expandable=node.level>0&&node.role==="sibling";
    inspect('<h2>'+h(node.title)+'</h2>'+copy(node.value)+
      (expandable?'<button class="quiet" id="subtree">'+(extras.has(id)&&!collapsed.has(id)?"Collapse":"Expand")+" branch</button>":""));
    if(!expandable)return;
    $("subtree").onclick=async()=>{
      try {
        if(extras.has(id)){
          if(collapsed.has(id))collapsed.delete(id);else collapsed.add(id);
        }else{
          const d=await job(f=>f("merkle",{q,level:node.level,index:node.index,full:1}));
          if(d.result.state!=="MERKLE PROOF VERIFIED"||record.block_hash!==d.result.block_hash||
             d.result.recorded_root!==record.recorded_root)throw Error("The subtree no longer matches this header.");
          extras.set(id,d.result.children);
          data.sources.push(...d.sources);
        }
        showGraph(merkleModel(),openHash);
        $("selection").hidden=true;
      }catch(e){message(e);}
    };
    if(expand)$("subtree").click();
  }
  function merkleView(){
    const r=record;
    const tone=r.state==="MERKLE PROOF VERIFIED"?"green":r.state==="MERKLE PROOF FAILED"?"failed":"warning";
    summary=r.state+" · "+r.method;
    reportRows=r.steps||[];
    sections=[["Bitcoin verification",[r.state,r.header_trust,"Block "+(r.height??"unknown")+"  "+(r.block_hash||""),
      "Header root "+(r.recorded_root||"unknown"),"Computed root "+(r.calculated_root||"unknown"),"Evidence SHA-256 "+r.evidence_sha256]],
      ["Branch calculations",reportRows.map(s=>s.level+" · "+s.sibling_side+" sibling "+s.sibling+" → "+s.parent)]];
    return panel("Inclusion evidence",'<div class="inline"><strong class="badge '+tone+'">'+h(r.state)+'</strong>'+
      '<span class="warning">'+h(r.header_trust)+'</span></div><p>'+h(r.reason||r.limitation)+'</p>'+
      renderFacts({"Block height":r.height,"Transactions":r.count,"Position (zero-based)":r.position,"Proof depth":r.depth,
        "Confirmations":r.confirmations,"Header time":r.utc,"Verified at":r.verified_at,"Method":r.method,
        "Header matches block hash":r.header_matches})+facts({"Transaction":copy(r.txid),"Block hash":copy(r.block_hash),
        "Recorded Merkle root":copy(r.recorded_root),"Calculated root":copy(r.calculated_root),"Evidence SHA-256":copy(r.evidence_sha256)})+
      '<div class="inline">'+(r.steps?'<button class="quiet" id="animate">Replay verification</button>':"")+
      (r.header_matches?link("/merkle",q,params.get("full")==="1"?"Use branch proof":"Rebuild from all TXIDs",{full:params.get("full")==="1"?0:1}):"")+
      link("/transactions",q,"Transaction details")+'</div>')+graphShell()+
      panel("Calculation steps",'<p>Reverse each displayed hash into Bitcoin internal byte order. Concatenate left then right, apply SHA-256 twice, then reverse the digest for display.</p>'+
      reportRows.map((s,i)=>'<details class="fold step"><summary>Step '+(i+1)+" · "+h(s.sibling_side)+" sibling"+(s.duplicate?" · duplicated last hash":"")+
        '</summary>'+facts({Left:copy(s.left),Right:copy(s.right),"Internal bytes":copy(s.internal_bytes),Parent:copy(s.parent)})+'</details>').join("")+
      fold("Header and proof",{header:r.header,proof:r.proof}));
  }
  function replay(){
    clearInterval(animation);
    let i=0;
    const tick=()=>{
      visual.match=new Set(["p"+i,"s"+i].filter(Boolean));
      visual.draw();
      document.querySelectorAll(".step").forEach((step,n)=>step.open=n===i);
      if(i++>=reportRows.length){clearInterval(animation);$("animate").textContent="Replay verification";}
    };
    $("animate").textContent="Restart replay";
    animation=setInterval(tick,900);
    tick();
  }
  const pivot=(route,key,label,extra={})=>link(route,key,label,{...evm(),...extra});
  function accountModel(){
    const records=record.records||[record];
    const entries=new Map(),edges=[],types=new Map(),lookup=new Map();
    const filter=$("relation")?.value||"all";
    const add=(id,title="Unknown address",color="#90a1ba")=>{
      if(!id)return;
      id=id.toLowerCase();
      if(!entries.has(id))entries.set(id,{id,value:id,text:tiny(id),title,color,search:[]});
      return entries.get(id);
    };
    function connect(src,dst,label,color,dash,hint,tx){
      if(!src||!dst||entries.size>250||edges.length>=400)return;
      const a=add(src),b=add(dst);
      a.search.push(tx);b.search.push(tx);
      edges.push({source:a.id,destination:b.id,label,color,dash,hint});
    }
    if(q.length===42)add(q);
    const transfers=record.transfers||[];
    const activeIDs=new Set(transfers.map(e=>e.transaction));
    for(const t of records){
      if(record.records&&!activeIDs.has(t.hash))continue;
      if(t.account?.bytecode&&t.account.bytecode!=="0x")types.set(t.account.address,"◇ Contract");
      for(const event of t.events||[]){
        if(event.pool_delta_raw)types.set(event.contract,"◈ Pool candidate");
        if(event.kind.includes("cross-chain")){
          types.set(event.contract,"⇄ Bridge candidate");
          if(filter==="all"||filter==="hypothesis")connect(event.source,event.destination,"Bridge ?","#f59e0b","8 5",event.kind,t.hash);
        }
      }
      if(t.hash){
        lookup.set(t.hash,t);
        if(t.function?.name==="swap"&&t.recipient&&!types.has(t.recipient))types.set(t.recipient,"◇ Swap target");
        if(t.function?.name==="execute"&&(t.events||[]).some(e=>e.pool_delta_raw)&&t.recipient)
          types.set(t.recipient,"⇄ Router candidate");
        if(!record.records)add(t.hash,"▣ Transaction","#50e4bf");
        if(!record.records&&(filter==="all"||filter==="execution")){
          connect(t.sender,t.hash,"submitted","#64748b","2 5","Interaction only",t.hash);
          connect(t.hash,t.contract_address||t.recipient,"target","#64748b","2 5","Transaction target",t.hash);
        }
      }
      if(filter==="all"||filter==="execution")for(const c of t.calls||[]){
        if(c.depth===0)continue;
        connect(c.caller,c.target,c.kind,c.status==="committed"?"#a78bfa":"#f87171","2 5",c.path+" · "+c.status,t.hash);
      }
    }
    for(const e of transfers){
      if(e.contract)types.set(e.contract,"◆ Token contract");
      if(filter!=="all"&&filter!==e.relationship)continue;
      connect(e.source,e.destination,quantity(e),"#50e4bf","",quantity(e)+" · "+e.transaction,e.transaction);
    }
    if(!entries.size)add(q,"Search input","#60a5fa");
    for(const [id,n] of entries){
      if(types.has(id)){n.title=types.get(id);n.color="#a78bfa";}
      const label=graphLabels.get(id);
      if(label?.evidence?.length){n.title=label.display_name;n.color="#50e4bf";n.search.push(label.display_name);}
      if(id===q.toLowerCase())n.color="#50e4bf";
    }
    const focus=entries.has(q.toLowerCase())?q.toLowerCase():entries.keys().next().value;
    const ranks=new Map([[focus,0]]);
    function visit(){
      for(const [id,rank] of ranks){
        if(collapsed.has(id))continue;
        for(const e of edges){
          if(e.source===id&&!ranks.has(e.destination))ranks.set(e.destination,rank+1);
          if(e.destination===id&&!ranks.has(e.source))ranks.set(e.source,rank-1);
        }
      }
    }
    visit();
    if(!collapsed.size)for(const id of entries.keys())if(!ranks.has(id)){ranks.set(id,0);visit();}
    const nodes=[...entries.values()].filter(t=>ranks.has(t.id));
    for(const t of nodes){
      const rank=ranks.get(t.id),group=nodes.filter(n=>ranks.get(n.id)===rank);
      t.x=rank*386;t.y=(group.indexOf(t)-(group.length-1)/2)*144;
      if(collapsed.has(t.id))t.title="Collapsed branch";
    }
    return {title:"Asset and execution flow",nodes,edges,lookup,expand:id=>expandAccount(id,"both")};
  }
  async function expandAccount(id,direction){
    try{
      const part=await job(f=>f("funds",{...choices(),q:id,direction,depth:1}));
      const keys=new Map();
      for(const edge of [...(record.transfers||[]),...part.result.transfers]){
        keys.set(JSON.stringify([edge.transaction,edge.log_index,edge.batch_index,edge.path]),edge);
      }
      const rows=[...keys.values()];
      if(new Set(rows.flatMap(e=>[e.source,e.destination])).size>250)throw Error("Graph limit reached. Start a trace from the selected address.");
      if(!part.result.transfers.length)return warn(part.warnings.join(" ")||"No transfers found.");
      if(!record.records)record.records=[{...record}];
      record.transfers=rows.sort((a,b)=>a.timestamp-b.timestamp);
      record.records=[...new Map([...record.records,...part.result.records].map(t=>[t.hash,t])).values()];
      data.sources.push(...part.sources);
      data.warnings=[...new Set([...data.warnings,...part.warnings,"Manual expansion combines separate retrievals."])];
      collapsed.clear();
      render();
    }catch(e){message(e);}
  }
  function inspectAccount(id){
    const tx=model.lookup.get(id);
    const entries=(record.records||[record]).filter(t=>t.sender===id||t.contract_address===id||t.transfers?.some(e=>e.source===id||e.destination===id));
    const info=tx||record.account?.address===id&&record.account||entries;
    inspect('<h2>'+h(model.nodes.find(n=>n.id===id).title)+'</h2>'+copy(id)+
      '<div class="inline">'+pivot("/contract",id,"Full inspection")+pivot("/funds",id,"Trace from here")+
      '<button class="quiet" id="up">Expand upstream</button><button class="quiet" id="down">Expand downstream</button>'+
      '<button class="quiet" id="collapse">Collapse / restore</button></div>'+
      fold("Available records",info)+fold("Address attribution evidence",graphLabels.get(id)?.evidence||[]));
    $("up").onclick=()=>expandAccount(id,"backward");
    $("down").onclick=()=>expandAccount(id,"forward");
    $("collapse").onclick=()=>{
      if(collapsed.has(id))collapsed.delete(id);else collapsed.add(id);
      showGraph(accountModel(),inspectAccount);
    };
  }
  function ethView(){
    const t=record,a=t.account||{},token=a.token||{},meta=a.metadata||{};
    const calls=(t.records||[t]).flatMap(row=>(row.calls||[]).map(c=>({...c,transaction:row.hash})));
    const events=(t.records||[t]).flatMap(row=>(row.events||[]).map(e=>({...e,transaction:row.hash})));
    const movement=t.transfers||[];
    reportRows=movement.length?movement:calls.length?calls:[{address:a.address,block:t.block_number,status:t.status,balance:a.balance_wei,bytecode_hash:a.bytecode_hash}];
    summary=movement.length+" observed value relationships · "+calls.length+" execution frames";
    const limits=[t.scope,...(t.limits||[]),a.trust,"Receipt logs are provider observations. A familiar event signature can be imitated."].filter(Boolean);
    sections=[["Observations",[summary,"Transaction "+(t.hash||"—")+" · "+(t.status||"Address lookup"),
        "Account "+(a.address||"—")+" · "+(meta.contract_name||"Unknown name"),
        "Function "+(t.function?.name||"Unknown")+" · "+(t.function?.confidence||"No ABI match"),
        "Block "+(t.block?.hash||"—"),"State check "+(a.verification?.state||"Unavailable")]],
      ["Chronological transfers",movement.map(e=>e.utc+" "+quantity(e)+" "+e.source+" → "+e.destination+" · "+e.transaction)],
      ["Execution tree",calls.map(c=>c.path+" "+c.kind+" "+c.status+" "+c.caller+" → "+c.target)],
      ["Hypotheses and protocol signals",events.map(e=>e.kind+" "+e.transaction)],
      ["Limits",limits]];
    const result=panel("Investigation summary",copy(q)+'<div class="inline">'+
      pivot(action==="contract"?"/funds":"/contract",q,action==="contract"?"Trace funds":"Inspect target")+
      (action==="funds"&&t.more_pages?pivot("/funds",q,"Next index page",{...Object.fromEntries(params),page:record.page+1}):"")+'</div>'+
      renderFacts({"Transaction status":t.status||"—","Block number":t.block_number,"UTC":t.utc,"IST":t.ist,
        "Observed transfers":movement.length,"Execution frames":calls.length,"Trace method":t.trace_method,"Revert reason":t.revert_reason})+
      limits.map(text=>'<p>'+h(text)+'</p>').join(""));
    const account=a.address?panel("Account and contract state",copy(a.address)+renderFacts({"Code":a.type,"Contract name":meta.contract_name,
      "Balance (ETH)":a.balance_eth,"Compiler":meta.compiler,"Verified source available":meta.verified_source_available,
      "Token":token.name,"Symbol":token.symbol,"Decimals":token.decimals,"Supply (raw)":token.totalSupply,
      "Standards":token.standards?.join(", ")||"Unknown","Proxy pattern":a.proxy?.pattern,"Deployed at":a.deployment_time?.utc,
      "Deployment block":a.deployment_block,"State proof":a.verification?.state})+
      facts({"Creator":copy(a.creator),"Deployment transaction":copy(a.deployment_transaction),
        "Implementation":copy(a.proxy?.implementation),"Bytecode Keccak-256":copy(a.bytecode_hash)})+
      fold("Runtime bytecode",a.bytecode)+fold("Verified ABI and source metadata",meta)+
      fold("Implementation metadata",a.implementation_metadata)+fold("Account and storage proofs",{result:a.verification,proof:a.proof})):"";
    const transaction=t.transaction?panel("Transaction decoder",facts({Sender:copy(t.sender),Recipient:copy(t.recipient),
      "Target or created address":copy(t.contract_address)})+renderFacts({"Transaction index":t.index,"Native ETH":t.native_eth,"Function":t.function?.name,
        "Selector":t.function?.selector,"Attribution":t.function?.confidence,"Gas limit":t.gas_limit,"Gas used":t.gas_used,
        "Effective price (wei)":t.effective_gas_price,"Fee (wei)":t.fee_wei})+
        fold("Decoded arguments and raw calldata",t.function||t.transaction.input)+fold("Transaction receipt and logs",t.receipt)+fold("Same-provider target log comparison",t.target_log_crosscheck)):"";
    const block=t.block?panel("Ethereum block commitments",facts({Hash:copy(t.block.hash),"Parent hash":copy(t.block.parentHash),
      "Transactions root":copy(t.block.transactionsRoot),"Receipts root":copy(t.block.receiptsRoot),"State root":copy(t.block.stateRoot)})+
      '<p>Provider-supplied roots. Transaction and receipt inclusion have not been independently checked.</p>'):"";
    return result+transaction+account+block+
      '<div class="inline"><label>Graph relationships<select id="relation">'+
      ["all","Native value","Internal value","Token event","execution","hypothesis"].map(k=>'<option>'+k+'</option>').join("")+
      '</select></label><span>Solid · observed value</span><span class="down">Dotted · execution</span><span class="warning">Dashed · hypothesis</span></div>'+
      graphShell()+'<p>Graph displays up to 250 nodes and 400 relationships. The tables and JSON retain the retrieved records.</p>'+
      panel("Transfer timeline",table(["UTC","Source","Destination","Amount","Type","Transaction","Evidence"],
        movement.map(e=>[h(e.utc),pivot("/contract",e.source),pivot("/contract",e.destination),h(quantity(e)),h(e.relationship),pivot("/contract",e.transaction),
          h(e.path!=null?"Call "+e.path:"Log "+e.log_index)])))+
      panel("Execution calls",table(["Path","Depth","Call","Caller","Target","Value (wei)","Outcome"],
        calls.map(c=>[h(c.path),c.depth,h(c.kind),short(c.caller),short(c.target),h(c.value_wei),
          '<span class="'+(c.status==="committed"?"green":"failed")+'">'+h(c.status)+'</span>']))+
        fold("Parent and child paths, contexts, gas, data and errors",calls))+
      panel("Protocol signals and hypotheses",fold("Swap, wrap, approval and bridge events",events)+
        '<p>Approvals grant permissions. Bridge events alone do not establish a corresponding transfer on another chain. Pool deltas are in raw token0 and token1 units.</p>')+
      fold("Provider capabilities",data.capabilities);
  }
  function render(){
    clearInterval(animation);
    results.innerHTML=provenance(data)+(eth?ethView():merkleView())+
      panel("Investigation report",'<form><label>Case ID<input maxlength="64" id="case"></label><label>Investigator<input maxlength="80" id="name"></label></form>'+
      '<div class="inline" id="exports">'+["JSON","CSV","PDF","SVG","PNG"].map(k=>'<button class="quiet">'+k+'</button>').join("")+
      '</div><p id="digest"></p><p>'+notice+'</p>')+fold("Original response references and SHA-256",data.sources);
    if(eth){
      const draw=()=>showGraph(accountModel(),inspectAccount);
      $("relation").onchange=draw;
      draw();
      const addresses=model.nodes.map(n=>n.id).filter(id=>/^0x[0-9a-f]{40}$/.test(id)).slice(0,100);
      if(addresses.length)fetch("/api/address-labels?"+new URLSearchParams({network:"ethereum",addresses:addresses.join(",")}))
        .then(r=>r.ok?r.json():null).then(d=>{if(!d)return;graphLabels=new Map(Object.entries(d.labels));draw();}).catch(()=>{});
    }else{
      showGraph(merkleModel(),openHash);
      if($("animate"))$("animate").onclick=replay;
    }
    for(const k of ["name","case"]){$(k).value=storage.get(k);$(k).oninput=()=>storage.put(k,$(k).value);}
    for(const button of $("exports").children)button.onclick=()=>save(button.textContent).catch(message);
  }
  async function save(kind){
    const name="ChainLens-"+action+"-"+q.slice(0,12)+"."+kind.toLowerCase();
    const report={...data,case:$("case").value||"Unassigned",investigator:$("name").value||"Unspecified",search:q,
      generated_at:new Date().toISOString(),findings:summary,sections:[...sections,["Interpretation limits",[...data.warnings,notice]]],
      graph:{nodes:model.nodes,edges:model.edges},timeline:record.transfers||record.steps||[],limitations:[...data.warnings,notice]};
    let blob;
    if(kind==="JSON")blob=new Blob([detail(report)],{type:"application/json"});
    if(kind==="PDF")blob=await pdf(report,visual);
    if(kind==="SVG")blob=new Blob([visual.exportSvg()],{type:"image/svg+xml"});
    if(kind==="PNG")blob=await new Promise(async(resolve,reject)=>{
      try{(await visual.raster()).toBlob(resolve);}catch(e){reject(e);}
    });
    if(kind==="CSV"){
      const rows=reportRows.length?reportRows:[{state:record.state,txid:record.txid,position:record.position,root:record.recorded_root}];
      const columns=[...new Set(rows.flatMap(r=>Object.keys(r)))];
      const body=[columns,...rows.map(r=>columns.map(k=>r[k]))].map(row=>row.map(v=>{
        let cell=String(v??"");
        if(/^\s*[=+\-@]/.test(cell))cell="'"+cell;
        return '"'+cell.replaceAll('"','""')+'"';
      }).join(",")).join("\r\n");
      blob=new Blob([body],{type:"text/csv"});
    }
    const hash=Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",await blob.arrayBuffer())),
      b=>b.toString(16).padStart(2,"0")).join("");
    $("digest").textContent="SHA-256 "+hash+" ";
    registerExport($("digest"),name,hash,q,request);
    download(blob,blob.type,name);
  }
  async function load(){
    if(action==="vault")return vault();
    if(!q)return;
    try{
      data=await job(f=>f(action,{q,...choices(),full:params.get("full")||0}));
      record=data.result;
      render();
    }catch(e){
      if(action==="merkle"&&e.name!=="AbortError")warn("PROVIDER ERROR · "+e.message);
      else message(e);
    }
  }
  load().catch(message);
}
