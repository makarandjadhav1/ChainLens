"use strict";
(() => {
const $ = id=>document.getElementById(id);
if (!$("work")) return;
const {path,mode} = $("work").dataset;
if(path==="/attribution") return;
const params = new URLSearchParams(location.search);
document.querySelector(".brand").href="/overview?mode="+mode;
const escape = value=>String(value??"Unavailable").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const short = id=>id ? escape(id.slice(0,10)+"…"+id.slice(-7)) : "—";
const date = t=>t==null?"—":new Date(t*1000).toISOString().replace("T"," ").replace(".000Z"," UTC");
const age = t=>{
  if (t==null) return "—";
  const s = Math.floor(Date.now()/1000)-t;
  return s<0?"Future header time":s>=86400?Math.floor(s/86400)+" days":s>=3600?Math.floor(s/3600)+" h":Math.floor(s/60)+" min";
};
const coins = value=>value==null?"—":(value<0?"−":"")+BigInt(Math.abs(value))/100000000n+"."+
  (BigInt(Math.abs(value))%100000000n).toString().padStart(8,"0")+" BTC";
const url = (route,q,extra={})=>route+"?"+new URLSearchParams({mode,q,...extra});
const link = (route,q,text,extra={})=>q==null?"—":'<a href="'+escape(url(route,q,extra))+'" title="'+escape(q)+'">'+(text??short(q))+'</a>';
const txlink = id=>link("/transactions",id);
const blocklink = (id,n)=>link("/blocks",id,n==null?undefined:"#"+escape(n));
const address = a=>a?(mode==="core"?escape(a):link("/address",a,escape(a))):"—";
const copy = id=>id?'<code>'+escape(id)+'</code> <button class="copy" data-value="'+escape(id)+'">Copy</button>':"—";
const panel = (title,html)=>'<section class="panel pad"><h2>'+escape(title)+'</h2>'+html+'</section>';
const facts = obj=>'<dl class="facts">'+Object.entries(obj).map(([k,v])=>'<div><dt>'+escape(k)+'</dt><dd>'+(v??"—")+'</dd></div>').join("")+'</dl>';
const table = (head,rows)=>'<div class="scroller"><table><thead><tr>'+head.map(x=>'<th>'+escape(x)+'</th>').join("")+
  '</tr></thead><tbody>'+rows.map(row=>'<tr>'+row.map(x=>'<td>'+(x??"—")+'</td>').join("")+'</tr>').join("")+'</tbody></table></div>';
const fold = (title,obj)=>'<details class="fold"><summary>'+escape(title)+'</summary><pre>'+escape(typeof obj==="string"?obj:JSON.stringify(obj,null,2))+'</pre></details>';
const storage = {
  get(k,d=""){try{return JSON.parse(sessionStorage.getItem("cl-"+k))??d;}catch{return d;}},
  put(k,v){try{sessionStorage.setItem("cl-"+k,JSON.stringify(v));}catch{}}
};
const warn = text=>{$("notice").textContent=text;};
const message = e=>warn(e.name==="AbortError"?"Operation cancelled.":e.message);
const results=$("results");
const tracing=["/flow","/reports"].includes(path);
let active, latest, polling=true, lastSuccess, networkTip, pollBusy=false;
$("provider").onchange = e=>location.href=e.target.value==="demo"?"/?mode=demo":"/overview?mode="+e.target.value;
if ($("forget")) {
  $("forget").onclick=()=>{for(const k of ["live","core","case","name"])storage.put(k,null);warn("Session fields cleared.");};
  return;
}
document.addEventListener("click",async e=>{
  const el=e.target.closest("[data-value]");
  if (!el) return;
  try {await navigator.clipboard.writeText(el.dataset.value);el.textContent="Copied";}
  catch {window.getSelection().selectAllChildren(el.previousElementSibling);el.textContent="Selected";}
});
async function request(route,query={},signal) {
  const response=await fetch("/api/"+route+"?"+new URLSearchParams({mode,...query}),
    {signal,cache:"no-store",headers:{"X-ChainLens":"local"}});
  const data=await response.json();
  if (!response.ok) throw Error(data.error||"Lookup failed.");
  return data;
}
async function job(run) {
  if (active) throw Error("Finish or cancel the active lookup first.");
  const handle={job:crypto.randomUUID().replaceAll("-",""),controller:new AbortController(),paused:false};
  active=handle;
  $("progress").hidden=false;
  $("lookup").setAttribute("aria-busy","true");
  $("operation").textContent="Retrieving provider records…";
  $("pause").textContent="Pause";
  warn("");
  try {
    return await run((route,query)=>request(route,{...query,job:handle.job},handle.controller.signal));
  } finally {
    active=null;
    $("progress").hidden=true;
    $("lookup").removeAttribute("aria-busy");
  }
}
$("pause").onclick=async()=>{
  const a=active;
  if(!a)return;
  try {
    await request("control",{job:a.job,action:a.paused?"resume":"pause"});
    a.paused=!a.paused;
    $("pause").textContent=a.paused?"Resume":"Pause";
    $("operation").textContent=a.paused?"Paused after the current request":"Retrieving provider records…";
  } catch(e){message(e);}
};
$("cancel").onclick=()=>{
  if(!active)return;
  request("control",{job:active.job,action:"cancel"}).catch(()=>{});
  active.controller.abort();
};
function recent(q) {
  const list=storage.get(mode,[]);
  if(q)storage.put(mode,[q,...list.filter(v=>v!==q)].slice(0,8));
  $("recent").innerHTML=storage.get(mode,[]).map(v=>'<option value="'+escape(v)+'"></option>').join("");
}
recent();
function provenance(data) {
  return '<p class="meta">'+escape(data.provider)+" · "+escape(data.retrieved)+" · "+
    (data.evidence_enabled?"Evidence saving enabled":"Evidence saving off")+'</p>'+
    data.warnings.map(w=>'<p class="warning">'+escape(w)+'</p>').join("");
}
function strip(blocks,selected) {
  return '<div class="strip">'+blocks.map(b=>'<a class="'+(selected===b.hash?"selected":"")+'" href="'+escape(url("/blocks",b.hash))+
    '"><strong>#'+escape(b.height)+'</strong>'+date(b.time)+'<span>'+escape(b.transaction_count)+' transactions</span><code>'+short(b.hash)+'</code></a>').join("")+'</div>';
}
function blockView(b) {
  const next=b.page*25<b.transaction_count;
  return panel("Connected blocks",strip(b.neighborhood,b.hash))+
    panel("Block "+b.height+' · '+(b.in_best_chain?"Active chain":"Stale branch"),
    copy(b.hash)+facts({"Previous block":blocklink(b.previous_hash),"Next active block":blocklink(b.next_hash),
      "Confirmations":'<span id="blockconfirm">'+escape(b.confirmations)+'</span>',"Transactions":escape(b.transaction_count),
      "Block time":date(b.time),"Median time":date(b.median_time),"Header timestamp":escape(b.time),"Version":escape(b.version),
      "Size (bytes)":escape(b.size),"Weight (WU)":escape(b.weight),"Nonce":escape(b.nonce),"Difficulty":escape(b.difficulty),
      "Bits":escape(b.bits),"Chainwork":escape(b.chainwork),"Merkle root":copy(b.merkle_root),
      "Coinbase":txlink(b.coinbase),"Subsidy":coins(b.subsidy),"Total fees":coins(b.fees),
      "Claimed miner reward":coins(b.miner_reward),"Mining pool":escape(b.mining_pool)})+fold("Raw block header",b.header))+
    panel("Transactions · page "+b.page,table(["Index","Transaction ID","Investigation"],
      b.transactions.map((id,i)=>[i+(b.page-1)*25,link("/transactions",id,escape(id)),link("/flow",id,"Trace")]))+
      '<div class="inline">'+(b.page>1?link("/blocks",b.hash,"← Previous",{page:b.page-1}):"")+
      (next?link("/blocks",b.hash,"Next 25 →",{page:b.page+1}):"")+'</div>');
}
function txView(t,compact=false) {
  return panel(t.confirmed?"Confirmed transaction":"Unconfirmed transaction",copy(t.id)+
    '<div class="inline">'+link("/flow",t.id,"Trace from here")+" "+link("/reports",t.id,"Investigation report")+
    link("/merkle",t.id,"Verify Merkle proof")+(compact?link("/transactions",t.id,"Open explorer"):"")+'</div>'+
    facts({"Output value":coins(t.total_output),"Input value":coins(t.total_input),"Fee":coins(t.fee),
      "Fee rate (sat/vB)":escape(t.fee_rate),"Block":blocklink(t.block_hash,t.block),"Block hash":copy(t.block_hash),
      "Confirmations":'<span class="txconfirm">'+escape(t.confirmations)+'</span>',"Inclusion age":age(t.block_time),
      "Block timestamp":escape(t.block_time),"UTC":escape(t.utc),"IST":escape(t.ist),"Node first seen":date(t.first_seen),
      "Version":escape(t.version),"Size (bytes)":escape(t.size),"Virtual size (vB)":escape(t.vsize),"Weight (WU)":escape(t.weight),
      "Locktime":escape(t.locktime),"Coinbase":escape(t.coinbase),"Witness present":escape(t.segwit),"Signals RBF":escape(t.rbf)})+
    '<p>Header time records block inclusion. Transaction creation time is unknown.</p>')+
    panel("Inputs · "+t.input_details.length,table(["Previous TXID","Output","Address","Amount","Script","Sequence","Block","Inclusion time"],
      t.input_details.map(i=>[i.coinbase?"Coinbase":txlink(i.txid),escape(i.vout),address(i.address),coins(i.units),
        escape(i.script_type),escape(i.sequence),blocklink(i.previous?.block_hash,i.previous?.block_height),date(i.previous?.block_time)])))+
    panel("Outputs · "+t.output_details.length,table(["Output","Destination","Amount","Script","Status","Spent by","Block","Inclusion time","Follow"],
      t.output_details.map(o=>[o.vout,address(o.address),coins(o.units),escape(o.script_type),'<span class="'+(o.status==="unspent"?"green":"")+'">'+escape(o.status)+'</span>',
        txlink(o.spender),blocklink(o.spending?.block_hash,o.spending?.block_height),date(o.spending?.block_time),
        link("/flow",t.id,"Trace #"+o.vout,{direction:"forward",output:o.vout})])))+
    panel("Transaction records",fold("Raw hexadecimal",t.hex)+fold("Decoded transaction JSON",t.decoded)+fold("Provider Merkle proof",t.proof));
}
async function inspect(id,graph) {
  const dialog=document.createElement("dialog");
  dialog.className="inspect";
  dialog.innerHTML='<div class="inline"><button class="quiet">Close</button><button class="quiet">Expand one hop</button>'+
    '<button class="quiet">Collapse / restore branch</button></div><div class="inspection">Reading transaction…</div>';
  graph.host.append(dialog);
  const [close,expand,collapse]=dialog.querySelectorAll("button");
  close.onclick=()=>dialog.close();
  dialog.onclose=()=>dialog.remove();
  expand.onclick=()=>{dialog.close();expandTrace(id).catch(message);};
  collapse.onclick=()=>{graph.toggle(id);dialog.close();};
  dialog.showModal();
  const body=dialog.querySelector(".inspection");
  try {
    const d=await request("search",{q:id,kind:"tx"});
    body.innerHTML=provenance(d)+txView(d.result,true);
    if (tracing) {
      const select=document.createElement("select");
      select.setAttribute("aria-label","Output to expand");
      for(const o of d.result.outputs.keys()) select.add(new Option("Output #"+o,o));
      const button=document.createElement("button");
      button.className="quiet";button.textContent="Expand output";
      button.onclick=()=>{dialog.close();expandTrace(id,select.value).catch(message);};
      close.parentNode.append(select,button);
    }
  } catch(e){body.textContent=e.message;}
}
function addressView(d) {
  const a=d.result;
  const rows=a.history;
  const confirmed=rows.filter(t=>t.confirmed);
  let balance=BigInt(a.confirmed);
  const series=[balance];
  for (const row of confirmed) {
    if (row.spent==null) break;
    balance+=BigInt(row.spent)-BigInt(row.received);
    series.unshift(balance);
  }
  const max=series.reduce((a,b)=>a>b?a:b,1n);
  const points=series.map((b,i)=>[i*1000/Math.max(1,series.length-1),102-Number(b*100n/max)].join(",")).join(" ");
  results.innerHTML=provenance(d)+panel(a.type+" · Bitcoin address",copy(a.address)+
    '<p>An address alone cannot establish wallet ownership or identity.</p>'+
    link("/practical/1","", "Review suspicious patterns",{wallet:a.address})+
    facts({"Confirmed balance":coins(a.confirmed),"Pending net":coins(a.pending),"Confirmed received":coins(a.received),
      "Confirmed spent":coins(a.spent),"Confirmed transactions":a.count,"Pending":a.pending_count,"Unspent outputs":a.utxo_count,
      "Earliest confirmed":confirmed.length===a.count?txlink(confirmed.at(-1)?.id):"Load older history",
      "Most recent confirmed":txlink(confirmed[0]?.id)})+
    '<p>Confirmed balance by observed transaction · oldest to newest</p><svg class="balance" viewBox="0 0 1000 106" preserveAspectRatio="none"><polyline fill="none" stroke="#50e4bf" stroke-width="3" points="'+points+'"/></svg>')+
    panel("History · "+rows.length+" loaded",table(["Transaction","Block","Time","Incoming","Outgoing","Connections"],
      rows.map(t=>[txlink(t.id),escape(t.block),date(t.time),coins(t.received),coins(t.spent),link("/flow",t.id,"Trace")]))+
      (a.cursor&&confirmed.length<a.count?'<button class="quiet" id="older">Load older history</button>':""))+
    (rows.length?'<div class="panel" id="plot"></div><p>Showing one connected component. Select Trace on any other record to explore its connections.</p>':"");
  if ($("older")) $("older").onclick=()=>job(async fetcher=>{
    const page=await fetcher("search",{kind:"address",q:a.address,cursor:a.cursor});
    if(page.result.count!==a.count||page.result.confirmed!==a.confirmed)throw Error("Address activity changed. Refresh before continuing.");
    const seen=new Set(rows.map(t=>t.id));
    rows.push(...page.result.history.filter(t=>!seen.has(t.id)));
    a.cursor=page.result.cursor;
    d.sources.push(...page.sources);
    d.warnings.push(...page.warnings);
    addressView(d);
  }).catch(message);
  if(rows.length) {
    const nodes=new Map(rows.map(t=>[t.id,t])), edges=[];
    for(const t of rows)for(const [input,[id,n]] of t.inputs.entries()){
      const out=nodes.get(id)?.outputs[n];
      if(out)edges.push({source:id,output:n,destination:t.id,input,units:out.units});
    }
    const data={target:edges[0]?.source||rows[0].id,transactions:rows,edges};
    new SpendGraph($("plot"),data,(id,graph)=>inspect(id,graph));
    latest.addressGraph=data;
  }
}
function metrics(entries) {
  return '<div class="metrics">'+entries.map(([key,value,tone])=>'<div class="panel metric '+tone+'"><div>'+escape(key)+'<strong>'+escape(value)+'</strong></div></div>').join("")+'</div>';
}
let graph;
async function expandTrace(id,output) {
  const current=latest.kind==="trace"?latest.result:latest.addressGraph;
  const extra=output!=null?{output,direction:"forward"}:{direction:"both"};
  const part=await job(fetcher=>fetcher("trace",{q:id,depth:1,limit:100,...extra}));
  const nodes=new Map(current.transactions.map(t=>[t.id,t]));
  const edges=new Map(current.edges.map(e=>[e.source+":"+e.output,e]));
  for(const node of part.result.transactions) {
    const previous=nodes.get(node.id);
    if(previous && (previous.block_hash||node.block_hash) && previous.block_hash!==node.block_hash)
      throw Error("Transaction inclusion changed. Refresh the original trace.");
    if(!previous)nodes.set(node.id,node);
  }
  if(nodes.size>500)throw Error("Expansion exceeds 500 nodes. Trace from the selected transaction instead.");
  for(const e of part.result.edges) {
    const key=e.source+":"+e.output;
    const old=edges.get(key);
    if(old && (old.destination!==e.destination||old.input!==e.input||old.units!==e.units))throw Error("Spending data changed. Refresh the trace.");
    edges.set(key,e);
  }
  current.transactions=[...nodes.values()];
  current.edges=[...edges.values()];
  if(latest.kind==="address"){
    new SpendGraph($("plot"),current,inspect);
    return;
  }
  // Rebuild the block projection from the merged outpoints. Never retain stale
  // aggregate links after the graph has expanded beyond its original scope.
  const records=new Map([...current.block_trace.records,...part.result.block_trace.records].map(b=>[b.hash,b]));
  const groups=new Map(), pairs=new Map(), pending=[];
  for(const n of nodes.values()){
    if(!n.block_hash){pending.push(n.id);continue;}
    if(!groups.has(n.block_hash))groups.set(n.block_hash,{...records.get(n.block_hash),traced_transactions:[]});
    groups.get(n.block_hash).traced_transactions.push(n.id);
  }
  for(const edge of edges.values()){
    const a=nodes.get(edge.source).block_hash,b=nodes.get(edge.destination).block_hash;
    if(!a||!b)continue;
    const key=a+b;
    if(!pairs.has(key))pairs.set(key,{source:a,destination:b,count:0});
    pairs.get(key).count++;
  }
  current.block_trace={records:[...groups.values()].sort((a,b)=>a.height-b.height),spend_links:[...pairs.values()],
    transactions_without_block:pending};
  if(current.connections){
    current.initial_connections=current.connections;
    delete current.connections;
  }
  current.truncated=true;
  current.coverage=[...new Set([...current.coverage,...part.result.coverage,"manual_expansion"])];
  (latest.expansions??=[]).push(part);
  renderTrace(latest);
}
function renderTrace(data) {
  const t=data.result;
  const txs=t.transactions;
  const byId=new Map(txs.map(t=>[t.id,t]));
  const timeline=[...txs].sort((a,b)=>(a.block??Infinity)-(b.block??Infinity));
  const upstream=new Set([t.target]),downstream=new Set([t.target]);
  for(const id of upstream)for(const e of t.edges)if(e.destination===id)upstream.add(e.source);
  for(const id of downstream)for(const e of t.edges)if(e.source===id)downstream.add(e.destination);
  results.innerHTML=provenance(data)+metrics([["Upstream",upstream.size-1,"upstream"],
    ["Downstream",downstream.size-1,"downstream"],["Output links",t.edges.length,"links"],
    ["Trace coverage",t.truncated?"Partial":"Complete",t.truncated?"partial":"complete"]])+
    '<div id="plot" class="panel"></div><p>'+escape(t.interpretation)+'</p>'+
    (t.coverage.length?'<p class="warning">Limits · '+escape(t.coverage.join(", "))+'</p>':"")+
    panel("Investigation report",'<form><label>Case ID<input id="case" maxlength="64"></label><label>Investigator<input id="name" maxlength="80"></label></form>'+
      '<div class="inline"><button class="quiet" id="verifyFocus">Verify focus inclusion</button><span id="proofState"></span></div>'+
      '<div id="exports" class="inline">'+["PDF","CSV","JSON","PNG","SVG","Graph JSON"].map(k=>'<button class="quiet">'+k+'</button>').join("")+
      '</div><p id="digest"></p><p>Provider observations have not been independently verified. Images reflect visible branches.</p>')+
    panel("Transaction details",table(["From","Output","To","Input","Block","Amount","Satoshis"],t.edges.map(e=>[
      txlink(e.source),e.output,txlink(e.destination),e.input,blocklink(byId.get(e.destination)?.block_hash,e.block),coins(e.units),e.units])))+
    panel("Timeline · block inclusion",table(["Transaction","Block","UTC time","Outputs"],
      timeline.map(n=>[txlink(n.id),blocklink(n.block_hash,n.block),date(n.block_time),n.outputs.length])))+
    fold("Block records and spend links",t.block_trace)+fold("Provider sources",data.sources);
  graph=new SpendGraph($("plot"),t,inspect);
  if($("verifyFocus")){
    if(data.merkle)$("proofState").textContent=data.merkle.result.state;
    $("verifyFocus").onclick=async()=>{
      try {
        const proof=await job(fetcher=>fetcher("merkle",{q:t.target}));
        if(proof.result.block_hash && txs[0].block_hash!==proof.result.block_hash){
          throw Error("The focus block changed. Refresh the trace before attaching evidence.");
        }
        data.merkle=proof;
        $("proofState").innerHTML=escape(proof.result.state)+" · "+link("/merkle",t.target,"Inspect calculation");
      }catch(e){message(e);}
    };
  }
  for(const key of ["case","name"]){
    $(key).value=storage.get(key);
    $(key).oninput=()=>storage.put(key,$(key).value);
  }
  for(const button of $("exports").children) button.onclick=()=>save(button.textContent,timeline).catch(message);
}
async function load(q,kind="auto",page=1) {
  if (active) return;
  results.replaceChildren();
  latest=null;
  await job(async fetcher=>{
    const query={q,kind,page};
    if(tracing){
      for(const k of ["depth","direction","limit","budget"])query[k]=$(k).value;
      if(params.has("output") && q===params.get("q") && query.direction!=="backward")query.output=params.get("output");
    }
    const data=await fetcher(tracing?"trace":"search",query);
    latest=data;
    recent(q);
    $("network").replaceChildren();
    if (data.kind==="block" && path!=="/blocks") {
      if(location.protocol!=="file:") history.replaceState(null,"",url("/blocks",data.result.hash));
      document.querySelector(".intro h1").textContent="Block Explorer";
      document.querySelector(".worknav [aria-current]")?.removeAttribute("aria-current");
      document.querySelector('.worknav a[href^="/blocks"]').setAttribute("aria-current","page");
      document.title="ChainLens · Block Explorer";
    }
    if(data.kind==="trace") renderTrace(data);
    else if(data.kind==="block") results.innerHTML=provenance(data)+blockView(data.result);
    else if(data.kind==="address") addressView(data);
    else {
      const tx=data.result;
      results.innerHTML=provenance(data)+txView(tx)+'<div id="containing"></div>';
      if(tx.confirmed&&tx.block_hash) {
        $("operation").textContent="Loading the containing block…";
        try {
          const b=await fetcher("search",{q:tx.block_hash,kind:"block"});
          $("containing").innerHTML=provenance(b)+blockView(b.result);
        }catch(e){$("containing").textContent="Block details unavailable. "+e.message;}
      }
    }
    const selected=results.querySelector(".strip a.selected");
    if (selected) {
      const strip=selected.parentElement;
      strip.scrollLeft=selected.getBoundingClientRect().left-strip.getBoundingClientRect().left-(strip.clientWidth-selected.clientWidth)/2;
    }
  });
}
function networkState() {
  if(!$("connection"))return;
  const stale=Date.now()-lastSuccess>95000;
  const state=!lastSuccess||Date.now()-lastSuccess>240000?"DISCONNECTED":stale||!polling||$("network").dataset.failed?"STALE":"LIVE";
  $("connection").textContent=state;
  $("connection").className=state==="LIVE"?"teal":"warning";
}
async function poll() {
  if(!polling||pollBusy||active||document.hidden)return;
  pollBusy=true;
  try {
    if(latest?.kind==="tx"||latest?.kind==="block"){
      const t=latest.result;
      if(latest.kind==="tx") {
        const update=(await request("confirmations",{q:t.id})).result;
        if(update.block_hash!==t.block_hash && (update.block_hash||t.block_hash)){
          warn("Transaction inclusion changed. Refresh to reload records.");
          return;
        }
        document.querySelector(".txconfirm").textContent=update.confirmations;
        if($("blockconfirm"))$("blockconfirm").textContent=update.confirmations;
      } else {
        const b=(await request("blockstatus",{q:t.hash})).result;
        $("blockconfirm").textContent=b.confirmations;
        if(b.in_best_chain!==t.in_best_chain)warn("Active chain changed. Reload the block.");
      }
      return;
    }
    if(latest||!["/overview","/network"].includes(path))return;
    const data=await request("network");
    if(active||latest)return;
    const n=data.result,b=n.tip;
    const changed=networkTip && networkTip!==b.hash;
    networkTip=b.hash;
    lastSuccess=Date.now();
    delete $("network").dataset.failed;
    $("snapshot").innerHTML=provenance(data)+(changed?'<p class="teal">Chain tip changed</p>':"")+
      metrics([["Block height",b.height,"complete"],["Pending transactions",n.pending,"links"],["Mempool (vB)",n.vsize,"upstream"],["Refresh latency",n.latency_ms+" ms","downstream"]])+
      panel("Latest block",copy(b.hash)+facts({"Block time":date(b.time),"Time since block":age(b.time),
        Difficulty:escape(b.difficulty),"Last success":escape(data.retrieved)})+strip(n.recent,b.hash))+
      panel("Estimated fees · sat/vB",facts(Object.fromEntries(Object.entries(n.fees).slice(0,8).map(([k,v])=>[k+" blocks",escape(v)]))))+
      (n.node?panel("Local node",facts(Object.fromEntries(Object.entries(n.node).map(([k,v])=>[k.replaceAll("_"," "),escape(v)])))):"");
    warn("");
  }catch(e){
    $("network").dataset.failed="1";
    if(!active)warn("Refresh failed. "+e.message);
  }finally{pollBusy=false;networkState();}
}
if(tracing)for(const k of ["direction","depth","limit","budget"])if(params.has(k))$(k).value=params.get(k);
$("lookup").onsubmit=e=>{
  e.preventDefault();
  const q=$("query").value.trim();
  if(/^0x[0-9a-f]{40}(?:[0-9a-f]{24})?$/i.test(q)){location.href=url("/contract",q);return;}
  if (tracing) {
    const extra=Object.fromEntries(["direction","depth","limit","budget"].map(k=>[k,$(k).value]));
    location.href=url(path,q,extra);
  } else {
    const route=/^([a-f0-9]{64}|[0-9]{1,10})$/i.test(q)
      ? (/^[0-9]{1,10}$/.test(q)?"/blocks":"/transactions") : "/address";
    location.href=url(route,q);
  }
};
function start() {
  const q=$("query").value.trim();
  if(["/overview","/network","/transactions","/blocks"].includes(path)){
    const bar=document.createElement("div");
    bar.className="inline polling";
    bar.innerHTML='<strong id="connection">Checking…</strong><span>Auto-refresh · 60 s</span><button class="quiet">Pause refresh</button>';
    if(q||path==="/blocks")bar.firstChild.remove();
    $("network").before(bar);
    const btn=bar.querySelector("button");
    btn.onclick=()=>{polling=!polling;btn.textContent=polling?"Pause refresh":"Resume refresh";networkState();if(polling)poll();};
    setInterval(poll,60000);
    setInterval(networkState,5000);
    if(!q&&["/overview","/network"].includes(path)){
      $("network").innerHTML='<div id="snapshot"></div>';
      poll();
    }else if(!q&&path!=="/blocks")bar.hidden=true;
  }
  if(q)load(q,path==="/blocks"?"block":path==="/address"?"address":"auto",params.get("page")||1).catch(message);
  else if(path==="/blocks")job(async f=>{
    const d=await f("network",{});
    $("query").value=d.result.tip.hash;
  }).then(()=>load($("query").value,"block")).catch(message);
}
if(["/merkle","/contract","/funds","/vault"].includes(path)){
  startAnalysis({$,escape,short,date,url,link,copy,panel,facts,fold,table,storage,warn,message,request,job,provenance,
    results,params,mode,path,pdf});
} else if(path!=="/attribution") start();

// Produce an offline, paginated PDF with the same graph and UTF-8 case labels as the UI.
async function pdf(report,visual=graph) {
  const image=visual?await visual.raster():null;
  const pages=[], canvas=document.createElement("canvas");
  canvas.width=1240;canvas.height=1754;
  const ctx=canvas.getContext("2d");
  let y;
  function begin() {
    ctx.fillStyle="#ffffff";ctx.fillRect(0,0,1240,1754);
    ctx.fillStyle="#101824";ctx.fillRect(0,0,1240,132);
    ctx.fillStyle="#50e4bf";ctx.font="bold 40px sans-serif";ctx.fillText("ChainLens",60,82);
    ctx.fillStyle="#ffffff";ctx.font="26px sans-serif";ctx.fillText("Bitcoin investigation    /    "+(pages.length+1),795,80);
    y=190;
  }
  function finish() {
    const binary=atob(canvas.toDataURL("image/jpeg",.91).split(",")[1]);
    pages.push(Uint8Array.from(binary,c=>c.charCodeAt(0)));
  }
  function line(text,title=false) {
    for(const part of String(text).match(/.{1,85}/gu)||[""]){
      if(y>1660){finish();begin();}
      ctx.fillStyle=title?"#08735e":"#142033";ctx.font=title?"bold 26px sans-serif":"21px monospace";
      ctx.fillText(part,60,y,1120);y+=title?44:32;
    }
  }
  begin();
  line("Case "+report.case+"    /    "+report.investigator,true);
  line(report.network+"   ·   "+report.provider);
  line("Report "+report.generated_at+"   /   Retrieved "+report.retrieved);
  line("Search "+report.search);
  line(report.findings);
  if(report.sections){
    if(image){
      const ratio=Math.min(1120/image.width,550/image.height);
      ctx.drawImage(image,60,y,image.width*ratio,image.height*ratio);
      y+=image.height*ratio+44;
    }
    for(const [heading,lines] of report.sections){
      line(heading,true);
      for(const item of lines)line(item);
    }
  }else{
  const focus=report.result.transactions[0];
  line("Focus · "+report.result.direction+"   /   depth "+report.result.depth+"   /   "+report.result.asset,true);
  line((focus.coinbase?"Coinbase":focus.inputs.length+" inputs")+"   /   "+focus.outputs.length+" outputs");
  for(const [n,out] of focus.outputs.entries()){
    line("#"+n+"  "+out.units+" sat   "+(out.address||out.script_type||"No address"));
  }
  if(report.merkle){
    const proof=report.merkle.result;
    line(proof.state,true);
    line(proof.header_trust+" · "+proof.method);
    line("Calculated root "+(proof.calculated_root||"unavailable"));
    line("Evidence checksum "+proof.evidence_sha256);
  }
  line("Scope and limitations",true);
  for (const item of report.limitations)line(item);
  line("Transaction spending relationships",true);
  const scale=Math.min(1120/image.width,480/image.height);
  if(y+image.height*scale>1650){finish();begin();}
  ctx.drawImage(image,60,y,image.width*scale,image.height*scale);
  y+=image.height*scale+46;
  line("Timeline · header time UTC",true);
  for(const tx of report.timeline){
    line(date(tx.block_time)+"    Block "+(tx.block??"unconfirmed")+"    Fee "+(tx.fee??"unknown")+" sat");
    line(tx.id);
  }
  line("Spent outputs and corresponding inputs",true);
  for(const e of report.result.edges){
    line(e.source+" #"+e.output+"    "+e.units+" sat");
    line("  → "+e.destination+" input "+e.input);
  }
  line("Block references",true);
  for(const b of report.result.block_trace.records)line("#"+b.height+" "+b.hash);
  }
  line("Source references",true);
  for(const s of report.sources){line(s.source);line(s.retrieved+"   "+(s.cached?"cached":"retrieved"));if(s.sha256)line(s.sha256);}
  finish();
  const pieces=[],offsets=[0];
  let size=0;
  function push(v){const b=typeof v==="string"?new TextEncoder().encode(v):v;pieces.push(b);size+=b.length;}
  function object(n,body,bytes){
    offsets[n]=size;
    push(n+" 0 obj\n"+body);
    if(bytes){push("\nstream\n");push(bytes);push("\nendstream");}
    push("\nendobj\n");
  }
  push("%PDF-1.4\n");
  object(1,"<< /Type /Catalog /Pages 2 0 R >>");
  object(2,"<< /Type /Pages /Count "+pages.length+" /Kids ["+pages.map((_,i)=>(3+i*3)+" 0 R").join(" ")+"] >>");
  pages.forEach((b,i)=>{
    const id=3+i*3;
    object(id,"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /XObject << /Im "+(id+1)+" 0 R >> >> /Contents "+(id+2)+" 0 R >>");
    object(id+1,"<< /Type /XObject /Subtype /Image /Width 1240 /Height 1754 /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length "+b.length+" >>",b);
    const stream="q 595 0 0 842 0 0 cm /Im Do Q";
    object(id+2,"<< /Length "+stream.length+" >>",stream);
  });
  const start=size;
  push("xref\n0 "+offsets.length+"\n0000000000 65535 f \n");
  for(const n of offsets.slice(1))push(String(n).padStart(10,"0")+" 00000 n \n");
  push("trailer\n<< /Size "+offsets.length+" /Root 1 0 R >>\nstartxref\n"+start+"\n%%EOF\n");
  return new Blob(pieces,{type:"application/pdf"});
}
async function save(kind,timeline) {
  const t=latest.result;
  const parts=latest.expansions||[];
  const report={...latest,case:$("case").value.trim()||"Unassigned",investigator:$("name").value.trim()||"Unspecified",
    generated_at:new Date().toISOString(),search:t.target,timeline,
    findings:t.transactions.length+" transactions, "+t.edges.length+" matched spent-output references.",
    sources:[...latest.sources,...(latest.merkle?.sources||[]),...parts.flatMap(p=>p.sources)],
    limitations:["Provider-reported data. No independent verification.",t.interpretation,...latest.warnings,
      ...t.coverage,...parts.flatMap(p=>p.warnings),"Visible graph excludes collapsed branches."]};
  const name="ChainLens-"+t.target.slice(0,12)+"."+kind.toLowerCase().replace("graph ","graph.");
  let blob;
  if(kind==="PNG"){
    const canvas=await graph.raster();
    blob=await new Promise(resolve=>canvas.toBlob(resolve));
  }else if(kind==="SVG")blob=new Blob([graph.exportSvg()],{type:"image/svg+xml"});
  else if(kind==="PDF")blob=await pdf(report);
  else if(kind==="CSV"){
    const fields=["source","output","destination","input","satoshis","btc","block","timestamp","address"];
    const rows=[["case","investigator","provider","retrieved",...fields],...t.edges.map(e=>
      [report.case,report.investigator,report.provider,report.retrieved,...fields.map(k=>e[k])])];
    const body=rows.map(row=>row.map(v=>{
      let value=String(v??"");
      if(/^\s*[=+@\-]/.test(value))value="'"+value;
      return '"'+value.replaceAll('"','""')+'"';
    }).join(",")).join("\r\n");
    blob=new Blob([body],{type:"text/csv"});
  }else blob=new Blob([JSON.stringify(kind==="Graph JSON"?{target:t.target,nodes:t.transactions,edges:t.edges}:report,null,2)],{type:"application/json"});
  const hash=Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",await blob.arrayBuffer())),
    n=>n.toString(16).padStart(2,"0")).join("");
  $("digest").textContent=name+" · SHA-256 "+hash+" ";
  const sidecar=document.createElement("button");
  sidecar.className="copy";sidecar.textContent="Save checksum";
  sidecar.onclick=()=>download(hash+"  "+name+"\n","text/plain",name+".sha256");
  $("digest").append(sidecar);
  registerExport($("digest"),name,hash,report.search,request);
  download(blob,blob.type,name);
}
})();
