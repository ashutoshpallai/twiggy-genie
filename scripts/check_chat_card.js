"use strict";
// Dependency-free test of the actual tracking-card functions with a small DOM mock.
// Does not replace visual browser QA.
const fs=require("node:fs"),vm=require("node:vm"),assert=require("node:assert/strict");
const path=require("node:path");
class Elem {
 constructor(tag,cls="",text=""){
  this.tagName=tag;this.className=cls;this.textContent=text;this.children=[];this.dataset={};this.style={};
  this.isConnected=true;this.hidden=false;this.disabled=false;this.attrs={};
  this.classList={contains:c=>this.className.split(" ").includes(c),toggle:(c,on)=>{
   const set=new Set(this.className.split(" ").filter(Boolean));if(on)set.add(c);else set.delete(c);this.className=[...set].join(" ");
  }};
 }
 append(...nodes){this.children.push(...nodes);for(const n of nodes)n.isConnected=true;}
 replaceChildren(...nodes){for(const n of this.children)n.isConnected=false;this.children=[];this.append(...nodes);}
 setAttribute(k,v){this.attrs[k]=v;}
 scrollIntoView(){}
}
const elements=new Map(),$=id=>{if(!elements.has(id))elements.set(id,new Elem("div"));return elements.get(id);};
Object.assign($("feed"),{scrollHeight:100,scrollTop:0,clientHeight:100});
const ctx=vm.createContext({
 $,el:(tag,cls,text)=>new Elem(tag,cls,text),scroll(){},activeOrder:null,tracker:null,busy:false,
 DeliveryMap:{clear(){},update(){}},AbortController,setTimeout,
 fetch:async()=>({ok:true}),
 readSse:async(response,callback)=>{for(const frame of ctx.frames)callback(frame);},
 api:async()=>{throw Error("Unexpected API call");},token:"test"
});
const raw=fs.readFileSync(path.join(__dirname,"../web/app.js"),"utf8");
const start=raw.indexOf("const orderStages="),end=raw.indexOf('$("composer").addEventListener',start);
assert(start>=0&&end>start);
vm.runInContext(raw.slice(start,end),ctx);
const stages=["PLACED","ACCEPTED","PREPARING","OUT_FOR_DELIVERY","DELIVERED"];
function order(id,status,secs,eta){
 const timeline=status==="CANCELLED"?["PLACED","CANCELLED"]:stages.slice(0,stages.indexOf(status)+1);
 return {order_id:id,status,timeline,eta_minutes:20,delivery:{demo_remaining_seconds:secs,estimated_minutes_remaining:eta}};
}
function show(o){ctx.next=o;vm.runInContext("showOrder(next)",ctx);}
function card(id){ctx.id=id;return vm.runInContext("chatOrderCards.get(id)",ctx);}
const id="order-001";
show(order(id,"PLACED",60,20));
const original=card(id);
assert.equal($("feed").children.length,1);
assert.equal(original.clock.textContent,"01:00");
show(order(id,"PREPARING",25,12));
show(order(id,"OUT_FOR_DELIVERY",14,8));
show(order(id,"OUT_FOR_DELIVERY",13,7));
assert.equal(card(id),original);
assert.equal($("feed").children.length,1);
assert.equal(original.clock.textContent,"00:13");
assert.equal(original.eta.textContent,"7 min");
assert.equal(original.status.textContent,"On the way");
assert.equal(original.timeline.children.filter(c=>c.attrs["aria-current"]==="step").length,1);
assert.equal(original.bar.style.width,"75%");
show(order("order-002","PLACED",60,25));
assert.equal(original.live.textContent,"Paused");
assert.equal(original.view.textContent,"Resume tracking");
assert.equal($("feed").children.length,2);
show(order("order-002","CANCELLED",null,null));
assert.equal(card("order-002").live.textContent,"Cancelled");
assert.equal(card("order-002").clock.textContent,"—");
show(order(id,"DELIVERED",0,0));
assert.equal(card(id),original);
assert.equal(original.live.textContent,"Delivered");
assert.equal(original.clock.textContent,"00:00");
assert.equal(original.bar.style.width,"100%");
assert.equal($("feed").children.length,2);
console.log("PASS: one card per order, same element updates, countdown, timeline, switch and terminal states.");
// Simulate actual successive SSE frames going through startTracking.
ctx.frames=[order("order-003","PLACED",60,20),order("order-003","ACCEPTED",44,16),order("order-003","OUT_FOR_DELIVERY",10,5),order("order-003","DELIVERED",0,0)];
ctx.initial=ctx.frames[0];
vm.runInContext("startTracking(initial)",ctx);
setImmediate(()=>{
 const c=card("order-003");
 assert.equal(c.status.textContent,"Delivered");
 assert.equal(c.clock.textContent,"00:00");
 assert.equal($("feed").children.length,3);
 console.log("PASS: SSE frames update one chat card with no duplicate rows.");
});
