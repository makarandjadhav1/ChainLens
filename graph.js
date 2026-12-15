"use strict";

// Native SVG keeps the same graph editable, printable and downloadable offline.
class SpendGraph {
  constructor(container, trace, open) {
    this.host = container;
    this.trace = trace;
    this.open = open;
    this.hidden = new Set();
    this.positions = new Map();
    this.links = trace.edges;
    this.focus = trace.target;
    container.innerHTML = '<div class="panel-title inline"><h2>Transaction flow</h2>' +
      '<span class="up">● Upstream</span><span class="teal">● Focus</span><span class="down">● Downstream</span>' +
      '<input aria-label="Find transaction" placeholder="Find TXID or address"><button class="quiet" title="Zoom out">−</button>' +
      '<button class="quiet" title="Zoom in">+</button><button class="quiet">Fit</button><button class="quiet">Full screen</button></div>' +
      '<div class="canvas"><svg class="scene" xmlns="http://www.w3.org/2000/svg" aria-label="Transaction spending graph"></svg>' +
      '<svg class="mini" aria-label="Graph minimap"></svg></div>';
    this.svg = container.querySelector(".scene");
    this.mini = container.querySelector(".mini");
    const [out, plus, fit, full] = container.querySelectorAll("button");
    out.onclick = () => this.zoom(1.25);
    plus.onclick = () => this.zoom(.8);
    fit.onclick = () => this.fit();
    full.onclick = async () => {
      if (document.fullscreenElement) await document.exitFullscreen();
      else if (container.requestFullscreen) await container.requestFullscreen();
      else container.classList.toggle("maximized");
    };
    container.onfullscreenchange = () => {
      full.textContent = document.fullscreenElement ? "Exit full screen" : "Full screen";
      this.fit();
    };
    container.querySelector("input").oninput = e => {
      const term = e.target.value.trim().toLowerCase();
      const matches = trace.transactions.filter(t => term && [t.id, t.label, ...t.outputs.map(o=>o.address)]
        .some(v => v?.toLowerCase().includes(term)));
      this.match = new Set(matches.map(t=>t.id));
      this.draw();
    };
    this.bind();
    this.layout();
  }
  layout() {
    const ranks = new Map([[this.focus, 0]]);
    const adjacency = new Map(this.trace.transactions.map(t => [t.id, []]));
    for (const e of this.links) {
      adjacency.get(e.source)?.push([e.destination, 1]);
      adjacency.get(e.destination)?.push([e.source, -1]);
    }
    for (const [id, rank] of ranks) {
      if (this.hidden.has(id)) continue;
      for (const [neighbor, delta] of adjacency.get(id) || []) {
        if (!ranks.has(neighbor)) ranks.set(neighbor, rank+delta);
      }
    }
    const groups = new Map();
    for (const t of this.trace.transactions) {
      if (!ranks.has(t.id)) continue;
      const rank = ranks.get(t.id);
      if (!groups.has(rank)) groups.set(rank, []);
      groups.get(rank).push(t);
    }
    this.positions.clear();
    for (const [rank, group] of groups) {
      group.forEach((t,i)=>this.positions.set(t.id, {t, rank, x:rank*233, y:(i-(group.length-1)/2)*128}));
    }
    this.draw();
    this.fit();
  }
  toggle(id) {
    if (this.hidden.has(id)) this.hidden.delete(id);
    else this.hidden.add(id);
    this.layout();
  }
  element(parent, kind, attrs, content) {
    const el = document.createElementNS("http://www.w3.org/2000/svg", kind);
    for (const [k,v] of Object.entries(attrs)) el.setAttribute(k,v);
    if (content != null) el.textContent = content;
    parent.append(el);
    return el;
  }
  draw() {
    this.svg.replaceChildren();
    this.mini.replaceChildren();
    const add = this.element.bind(this);
    const related = new Set([this.selected]);
    for (const e of this.links) {
      const a = this.positions.get(e.source), b = this.positions.get(e.destination);
      if (!a || !b) continue;
      const active = [e.source,e.destination].includes(this.selected);
      if (active) {related.add(e.source); related.add(e.destination);}
      const color = active ? "#50e4bf" : b.rank>0 ? "#a78bfa" : "#60a5fa";
      const x = a.x+91, y = a.y, u = b.x-91, v = b.y;
      const d = x < u ? 'M'+x+' '+y+' C'+(x+32)+' '+y+' '+(u-32)+' '+v+' '+u+' '+v :
        'M'+x+' '+y+' C'+(x+70)+' '+(y+100)+' '+(u-70)+' '+(v-100)+' '+u+' '+v;
      const edge = add(this.svg,"path",{d,fill:"none",stroke:color,"stroke-width":active?4:2});
      add(edge,"title",{},e.source+" #"+e.output+" → "+e.destination+" · "+e.units+" sat");
      add(this.svg,"path",{d:"M"+u+" "+v+"l-12 -6v12z",fill:color});
    }
    for (const [id,{x,y,t,rank}] of this.positions) {
      const color = id===this.focus ? "#50e4bf" : t.confirmed===false ? "#f59e0b" :
        t.confirmed==null ? "#64748b" : rank<0 ? "#60a5fa" : "#a78bfa";
      const label = t.label || id.slice(0,10)+"…"+id.slice(-6);
      const group = add(this.svg,"g",{transform:"translate("+x+","+y+")","data-id":id,tabindex:0,
        role:"button","aria-label":label,opacity:this.match?.size && !this.match.has(id) ? .25 : 1});
      group.onkeydown = e=>{if (e.key==="Enter") this.inspect(id);};
      add(group,"title",{},id+"\n"+(t.block==null?"Unconfirmed":"Block "+t.block)+" · "+t.outputs.length+" outputs");
      add(group,"rect",{x:-91,y:-42,width:182,height:84,rx:11,fill:id===this.focus?"#103632":"#142033",
        stroke:color,"stroke-width":related.has(id)||this.match?.has(id)?3:1.2});
      const attrs = {"font-family":"monospace","font-size":13,"text-anchor":"middle"};
      add(group,"text",{...attrs,y:-14,fill:"#f3f6fc"},label);
      const sats = t.outputs.reduce((a,o)=>a+BigInt(o.units),0n);
      add(group,"text",{...attrs,y:7,fill:color},(sats/100000000n)+"."+(sats%100000000n).toString().padStart(8,"0")+" BTC");
      add(group,"text",{...attrs,y:28,fill:"#b2c2d9","font-size":11},
        this.hidden.has(id)?"Branch collapsed":t.block!=null?"Block "+t.block:t.confirmed===false?"Pending":"Block unknown");
      if (id===this.focus) add(group,"text",{...attrs,y:-51,fill:color}, "FOCUS");
      if (id===this.focus && this.trace.focus_outputs?.some(o=>o.spend_status==="unspent"))
        add(group,"circle",{cx:80,cy:-31,r:4,fill:"#22c55e"});
      add(this.mini,"rect",{x:x-90,y:y-42,width:180,height:84,fill:color,rx:8});
    }
    this.mapBox = add(this.mini,"rect",{stroke:"#fff","stroke-width":7,fill:"none"});
    this.mini.setAttribute("viewBox",this.bounds().join(" "));
    this.update();
  }
  inspect(id) {
    this.selected = id;
    this.draw();
    this.open(id,this);
  }
  bounds() {
    const all = [...this.positions.values()];
    const xs = all.map(p=>p.x), ys = all.map(p=>p.y);
    const x = Math.min(...xs)-120, y = Math.min(...ys)-90;
    return [x,y,Math.max(...xs)+120-x,Math.max(...ys)+90-y];
  }
  fit() {
    this.view = this.bounds();
    this.update();
  }
  update() {
    if (!this.view) return;
    this.svg.setAttribute("viewBox",this.view.join(" "));
    ["x","y","width","height"].forEach((v,i)=>this.mapBox.setAttribute(v,this.view[i]));
  }
  zoom(factor) {
    const [x,y,w,h] = this.view;
    if (w*factor<155 || w*factor>100000) return;
    this.view = [x+w*(1-factor)/2,y+h*(1-factor)/2,w*factor,h*factor];
    this.update();
  }
  bind() {
    let drag;
    this.svg.onwheel = e=>{
      e.preventDefault();
      this.zoom(Math.exp(Math.sign(e.deltaY)*.1));
    };
    this.svg.onpointerdown = e=>{
      const id = e.target.closest("[data-id]")?.dataset.id;
      drag = {id,x:e.clientX,y:e.clientY,moved:false};
      this.svg.setPointerCapture(e.pointerId);
    };
    this.svg.onpointermove = e=>{
      if (!drag) return;
      const scale = this.svg.getScreenCTM().a;
      const dx = (e.clientX-drag.x)/scale, dy = (e.clientY-drag.y)/scale;
      if (!drag.moved && Math.hypot(dx,dy)*scale<3) return;
      drag.moved = true;
      drag.x=e.clientX; drag.y=e.clientY;
      if (drag.id) {
        const point = this.positions.get(drag.id);
        point.x+=dx; point.y+=dy;
        this.draw();
      } else {
        this.view[0]-=dx; this.view[1]-=dy;
        this.update();
      }
    };
    this.svg.onpointerup = () => {
      if (drag?.id && !drag.moved) this.inspect(drag.id);
      drag = null;
    };
    this.svg.onpointercancel = ()=>{drag=null;};
    this.mini.onpointerdown = e=>{
      const p = new DOMPoint(e.clientX,e.clientY).matrixTransform(this.mini.getScreenCTM().inverse());
      this.view[0]=p.x-this.view[2]/2;
      this.view[1]=p.y-this.view[3]/2;
      this.update();
    };
  }
  exportSvg() {
    const copy = this.svg.cloneNode(true);
    const bounds = this.bounds();
    copy.setAttribute("viewBox",bounds.join(" "));
    copy.setAttribute("width",bounds[2]);
    copy.setAttribute("height",bounds[3]);
    copy.setAttribute("style","background:#0b1220");
    return new XMLSerializer().serializeToString(copy);
  }
  async raster() {
    const image = new Image();
    image.src = URL.createObjectURL(new Blob([this.exportSvg()],{type:"image/svg+xml"}));
    try { await image.decode(); } finally { URL.revokeObjectURL(image.src); }
    const canvas = document.createElement("canvas");
    const scale = Math.min(2,4096/Math.max(image.width,image.height));
    canvas.width = Math.max(1,image.width*scale);
    canvas.height = Math.max(1,image.height*scale);
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#0b1220";
    ctx.fillRect(0,0,canvas.width,canvas.height);
    ctx.drawImage(image,0,0,canvas.width,canvas.height);
    return canvas;
  }
}
