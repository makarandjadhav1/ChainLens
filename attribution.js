"use strict";
(() => {
const form=document.getElementById("identity-search");
if(!form)return;
const $=id=>document.getElementById(id);
const query=new URLSearchParams(location.search);
if(query.get("network")==="ethereum"||(!query.has("network")&&/^0x[0-9a-f]{64}$/i.test($("identity-query").value)))
  $("identity-network").value="ethereum";
try{$("identity-external").checked=localStorage.getItem("chainlens-external-consent")==="1";}catch{}
$("identity-external").onchange=()=>{try{localStorage.setItem("chainlens-external-consent",$("identity-external").checked?"1":"0");}catch{}};
const h=v=>String(v??"—").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
let current=null,controller=null;
const unique=rows=>[...rows.reduce((map,row)=>{const id=row.address||"script-without-address";
  if(!map.has(id))map.set(id,{...row,amounts:[]});
  map.get(id).amounts.push((row.normalized??row.amount??"Unknown")+" "+(row.symbol||row.asset||""));
  return map;},new Map()).values()];
const card=(title,rows,all,color,caseRecords=[])=>`<section class="panel pad identity-card ${color}"><h2>${title}</h2>${rows.length?rows.map(row=>{
  const a=row.address&&all[row.address];
  const caseRecord=caseRecords.find(r=>r.address===row.address);
  const evidence=a?.evidence?.find(e=>e.category===a.category)||a?.evidence?.[0];
  return `<div class="identity-person"><strong>${h(caseRecord?.validity_status==="Within recorded validity period"&&caseRecord?.authorized_account_holder_name||a?.display_name||"Identity unavailable from current evidence")}</strong>
    <code>${h(row.address||"No standard address")}</code><span class="identity-badge">${h(caseRecord?"AUTHORIZED DOCUMENTARY IDENTITY":a?.category||"UNKNOWN")}</span>
    <small>Legal name: ${h(caseRecord?.authorized_account_holder_name||"Unknown")}</small>
    <small>Case record validity: ${h(caseRecord?.validity_status||"Not available")}</small>
    <small>Public name: ${h(a?.display_name||"None")}</small>
    <small>ENS: ${h(a?.ens?.name||"None")} · ${h(a?.ens?.status||"Not applicable")}</small>
    <small>Organization / exchange: ${h(caseRecord?.organization_name||caseRecord?.exchange_name||"Not established")}</small>
    <small>Amount: ${h(row.amounts.join("; "))}</small>
    <small>Type: ${h(evidence?.entity_type||"Unknown address")}</small>
    <small>Source: ${h(caseRecord?.evidence_source||evidence?.source||"None")}</small>
    <small>Verification: ${h(caseRecord?.verification_status||evidence?.status||"Unknown")}</small>
    <small>Evidence reference: ${h(caseRecord?.evidence_reference_number||evidence?.reference||"None")}</small>
    <small>Last lookup: ${h(a?.ens?.checked_at||evidence?.retrieved||"Not queried")}</small>
    <small>Transaction count: ${h(a?.wallet_stats?.transaction_count??"Unavailable from standard Ethereum RPC")}</small>
    ${a?.wallet_stats?`<small>${h(a.wallet_stats.address_type)} · balance ${h(a.wallet_stats.balance)} sat</small>`:""}</div>`;
}).join(""):"<p>Coinbase or participant unavailable</p>"}<p>${rows.length} participant record(s)</p></section>`;
function render(data){
  current=data;
  const p=data.participants,a=data.attributions,caseRecords=data.authorized_case_records||[];
  const sender=unique(p.network==="bitcoin"?p.inputs:p.transfers.length?p.transfers.map(t=>({...t,address:t.address})): [{address:p.initiator,amount:p.native_value_wei,asset:"ETH"}]);
  const receiver=unique(p.network==="bitcoin"?p.outputs:p.transfers.length?p.transfers.map(t=>({...t,address:t.counterparty})): [{address:p.interaction||p.created_contract,amount:p.native_value_wei,asset:"ETH"}]);
  const when=p.timestamp?new Date(p.timestamp*1000):null;
  const center=`<section class="panel pad identity-transfer"><h2>Transfer</h2><div class="identity-arrow">Sender → Receiver</div>
    <dl class="facts"><div><dt>Transaction ID</dt><dd><code>${h(p.txid)}</code></dd></div>
    ${p.network==="ethereum"?`<div><dt>Transaction initiator / fee payer</dt><dd><code>${h(p.initiator)}</code></dd></div>
    <div><dt>Transaction destination</dt><dd><code>${h(p.transaction_destination)}</code></dd></div>
    <div><dt>Interacting contract</dt><dd><code>${h(p.interaction)}</code></dd></div>
    <div><dt>Contract attribution</dt><dd>${h(a[p.interaction]?.display_name||"Identity unavailable from current evidence")}</dd></div>
    <div><dt>Created contract</dt><dd><code>${h(p.created_contract)}</code></dd></div>`:""}
    <div><dt>Status</dt><dd>${h(p.status)}</dd></div><div><dt>Block</dt><dd>${h(p.block)}</dd></div>
    <div><dt>Confirmations</dt><dd>${h(p.confirmations)}</dd></div><div><dt>Network fee</dt><dd>${h(p.fee??p.fee_wei)} ${p.network==="bitcoin"?"sat":"wei"}</dd></div>
    <div><dt>UTC</dt><dd>${h(when?.toISOString())}</dd></div>
    <div><dt>IST</dt><dd>${h(when?.toLocaleString("en-IN",{timeZone:"Asia/Kolkata",timeZoneName:"short"}))}</dd></div></dl></section>`;
  const rows=[...new Set([...sender,...receiver].map(x=>x.address).filter(Boolean))];
  $("results").innerHTML=`<section class="identity-grid">${card("Sender",sender,a,"sender",caseRecords)}${center}${card("Receiver",receiver,a,"receiver",caseRecords)}</section>
  <section class="panel pad"><h2>Individual transfers and outputs</h2><div class="scroller"><table><thead><tr><th>Role</th><th>Source / address</th><th>Destination</th><th>Amount</th><th>Asset</th><th>Contract / evidence</th></tr></thead><tbody>
  ${(p.network==="bitcoin"?[...p.inputs,...p.outputs]:p.transfers).map(x=>`<tr><td>${h(x.role)}</td><td><code>${h(x.address||"Script without address")}</code></td>
    <td><code>${h(x.counterparty)}</code></td><td>${h(x.normalized??x.amount)}</td><td>${h(x.symbol||x.asset)}</td>
    <td>${h(x.contract||x.previous_txid||x.spend_status||"")} · ${h(x.evidence||"")}</td></tr>`).join("")}</tbody></table></div></section>
  <section class="panel pad" id="identity-evidence"><h2>Attribution evidence</h2>${rows.map(address=>{
    const item=a[address];return `<details class="fold"><summary>${h(item.display_name)} · ${h(address)} ${item.conflict?"· conflicting labels":""}</summary>
    <p>ENS: ${h(item.ens?.status||"Not queried")} · reverse ${h(item.ens?.reverse)} · forward ${h(item.ens?.forward)} · checked ${h(item.ens?.checked_at)}</p>
    ${item.contract_metadata?`<p>Verified contract: ${h(item.contract_metadata.contract_name)} · ${h(item.contract_metadata.match)} · ${h(item.contract_metadata.verified_at)}</p>`:""}
    <p><a href="${p.network==="bitcoin"?"/address?mode=live&q=":"/contract?q="}${encodeURIComponent(address)}">View Wallet / Contract</a> · <a href="/flow?mode=live&q=${encodeURIComponent(p.txid)}">View connected addresses</a></p>
    ${item.evidence.length?item.evidence.map(e=>`<p><strong>${h(e.category)}</strong> · ${h(e.display_name)}<br>${h(e.method)} · ${h(e.status)}<br>
    ${/^https:\/\//.test(e.reference)?`<a href="${h(e.reference)}" target="_blank" rel="noopener noreferrer">${h(e.source)}</a>`:h(e.source+" · "+e.reference)} · ${h(e.retrieved)}<br>${h(e.limitations)}</p>`).join(""):"<p>Identity unavailable from current evidence</p>"}</details>`}).join("")}</section>
  <section class="panel pad" id="identity-diagnostics"><h2>Identity Lookup Diagnostics</h2><div class="scroller"><table>
    <thead><tr><th>Provider</th><th>Address</th><th>Status</th><th>Attempted</th><th>Found</th><th>Response time</th><th>Error</th><th>Required configuration</th></tr></thead>
    <tbody>${(data.diagnostics||[]).map(d=>`<tr><td>${h(d.provider)}</td><td><code>${h(d.address)}</code></td><td>${h(d.connection_status)}</td>
      <td>${d.lookup_attempted?"Yes":"No"}</td><td>${d.result_found?"Yes":"No"}</td><td>${h(d.response_ms)} ms</td><td>${h(d.error||"—")}</td>
      <td>${h(d.required_configuration)}</td></tr>`).join("")}</tbody></table></div></section>
  <section class="panel pad"><h2>Investigation actions</h2><div class="inline">
    <button class="quiet" id="identity-retry">Retry Lookup</button>
    <button class="quiet" id="identity-json">Export redacted JSON</button><button class="quiet" id="identity-csv">Export redacted CSV</button>
    <button class="quiet" id="identity-pdf">Print / save PDF</button><button class="quiet" id="identity-ens">Verify ENS</button>
    <button class="quiet" id="identity-evidence-button">View Attribution Evidence</button>
    <button class="quiet" id="identity-diagnostics-button">View Provider Diagnostics</button>
    <button class="quiet" id="identity-import">Import Authorized Records</button>
    <button class="quiet" id="identity-label">Add Authorized Label</button>
    <a href="${p.network==="bitcoin"?"/transactions?mode=live&q=":"/contract?q="}${encodeURIComponent(p.txid)}">View Transaction</a>
    <a href="/flow?mode=live&q=${encodeURIComponent(p.txid)}">Trace Backward / Forward</a>
    <a href="/reports?mode=live&q=${encodeURIComponent(p.txid)}">Investigation Report</a></div>
    <p>${h(data.report.limitations.join(" "))}</p><p>Evidence SHA-256: <code>${h(data.report.evidence_sha256)}</code></p></section>`;
  $("identity-json").onclick=async()=>{const report=structuredClone(data.report);report.redacted=true;
    for(const row of report.case_records||[]){delete row.authorized_account_holder_name;delete row.investigator_notes;}
    delete report.evidence_sha256;
    const canonical=value=>Array.isArray(value)?"["+value.map(canonical).join(",")+"]":
      value&&typeof value==="object"?"{"+Object.keys(value).sort().map(k=>JSON.stringify(k)+":"+canonical(value[k])).join(",")+"}":JSON.stringify(value);
    const digest=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(canonical(report)));
    report.evidence_sha256=[...new Uint8Array(digest)].map(x=>x.toString(16).padStart(2,"0")).join("");
    download(JSON.stringify(report,null,2),"application/json","ChainLens-attribution-redacted.json");};
  $("identity-csv").onclick=()=>{const dataRows=[["network","address","display_name","category","source","reference","status"],
    ...Object.entries(a).flatMap(([address,item])=>item.evidence.map(e=>[p.network,address,e.display_name,e.category,e.source,e.reference,e.status]))];
    download(dataRows.map(row=>row.map(v=>'"'+String(v??"").replaceAll('"','""')+'"').join(",")).join("\r\n"),
      "text/csv","ChainLens-attribution-redacted.csv");};
  $("identity-pdf").onclick=()=>{
    const original=current;
    if(original.authorized_case_records?.length){render({...original,authorized_case_records:[]});
      window.addEventListener("afterprint",()=>render(original),{once:true});}
    window.print();
  };
  $("identity-ens").onclick=()=>{$("identity-external").checked=true;$("identity-external").onchange();lookup(true);};
  $("identity-retry").onclick=()=>lookup(true);
  $("identity-evidence-button").onclick=()=>$("identity-evidence").scrollIntoView({behavior:"smooth"});
  $("identity-diagnostics-button").onclick=()=>$("identity-diagnostics").scrollIntoView({behavior:"smooth"});
  $("identity-import").onclick=()=>$("identity-file").click();
  $("identity-label").onclick=()=>addLabel(rows);
}
async function addLabel(addresses){
  const caseId=prompt("Case ID");if(!caseId)return;
  const address=prompt("Wallet address",addresses[0]||"");if(!address)return;
  const name=prompt("Authorized account holder or entity name");if(!name)return;
  const reference=prompt("Evidence reference number");if(!reference)return;
  const source=prompt("Evidence source");if(!source)return;
  const token=prompt("Case admin token (sent only to local ChainLens)");if(!token)return;
  const body=[{case_id:caseId,network:current.participants.network,address,
    authorized_account_holder_name:name,evidence_reference_number:reference,evidence_source:source,
    verification_status:"Analyst provided"}];
  try{const response=await fetch("/api/case-identities",{method:"POST",headers:{"Content-Type":"application/json",
    "X-ChainLens":"local","X-Case-Token":token,"X-Case-Actor":"dashboard investigator"},body:JSON.stringify(body)});
    const result=await response.json();if(!response.ok)throw Error(result.error||"Save failed");
    $("notice").textContent="Encrypted case record saved. Public attribution cards remain redacted.";
  }catch(e){$("notice").textContent=e.message;}
}
function download(text,type,name){const url=URL.createObjectURL(new Blob([text],{type}));const el=document.createElement("a");el.href=url;el.download=name;el.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}
let last;
async function lookup(refresh=false){
  if(controller)controller.abort();controller=new AbortController();
  const network=$("identity-network").value,caseId=$("identity-case").value.trim(),token=$("identity-case-token").value;
  last={q:$("identity-query").value.trim(),network,mode:$("identity-provider").value,
        evm:$("identity-provider").value==="core"?"geth":"rpc",external:$("identity-external").checked?"1":"0",refresh:refresh?"1":"0"};
  if(caseId&&token){last.case_id=caseId;last.redacted="0";}
  $("notice").textContent="Retrieving transaction participants…";
  try{const res=await fetch("/api/attribution?"+new URLSearchParams(last),{signal:controller.signal,
      headers:caseId&&token?{"X-Case-Token":token,"X-Case-Actor":"dashboard investigator"}:{}});
    const data=await res.json();if(!res.ok){
      $("results").innerHTML=`<section class="panel pad" id="identity-diagnostics"><h2>Identity Lookup Diagnostics</h2>
        ${(data.diagnostics||[]).map(d=>`<p><strong>${h(d.provider)}</strong> · ${h(d.connection_status)} · ${h(d.error)}<br>
        Required: ${h(d.required_configuration)}</p>`).join("")}</section>`;
      throw Error(data.error||"Lookup failed");}
    render(data);$("notice").textContent="";
  }catch(e){$("notice").textContent=e.name==="AbortError"?"Lookup cancelled.":e.message;}
}
$("identity-file").onchange=async()=>{
  const file=$("identity-file").files[0],token=$("identity-case-token").value;
  if(!file)return;
  if(!token){$("notice").textContent="Enter the case admin token to import records.";return;}
  const media=file.name.toLowerCase().endsWith(".csv")?"text/csv":"application/json";
  try{const response=await fetch("/api/case-identities",{method:"POST",headers:{"Content-Type":media,
      "X-ChainLens":"local","X-Case-Token":token,"X-Case-Actor":"dashboard investigator"},body:await file.text()});
    const result=await response.json();if(!response.ok)throw Error(result.error||"Import failed");
    $("notice").textContent=`Imported ${result.created.length} encrypted case record(s).`;
  }catch(e){$("notice").textContent=e.message;}
};
form.onsubmit=e=>{e.preventDefault();
  if(/^0x[0-9a-f]{64}$/i.test($("identity-query").value.trim()))$("identity-network").value="ethereum";
  lookup();};
if($("identity-query").value)lookup();
})();
