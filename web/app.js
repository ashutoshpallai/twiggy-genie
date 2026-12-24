"use strict";
const $=id=>document.getElementById(id);
let token=sessionStorage.getItem("twiggy-token"), profile=null, mode="demo", busy=false, activeOrder=null, tracker=null;
let toolCounter=0, activeTool=null;
let catalogueSelection=new Map(), activeCatalogue=null;
const allergens=["peanut","tree_nut","dairy","gluten","soy","egg","shellfish"];
const dietNames={veg:"Vegetarian",jain:"Jain",eggetarian:"Eggetarian",nonveg:"Non-vegetarian"};
const rupee=n=>"₹"+Number(n||0).toLocaleString("en-IN");
function el(tag,cls,text){let e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e}
for(const a of allergens){let l=el("label"),i=el("input");i.type="checkbox";i.value=a;l.append(i,document.createTextNode(a.replace("_"," ")));$("allergen-grid").append(l)}
async function api(path,method="GET",data){
 const resp=await fetch(path,{method,headers:{"Content-Type":"application/json",...(token?{Authorization:"Bearer "+token}:{})},...(data!==undefined?{body:JSON.stringify(data)}:{})});
 const json=await resp.json();if(!resp.ok)throw Error(typeof json.detail==="string"?json.detail:JSON.stringify(json.detail||json.error||"Request failed"));return json;
}
function switchMode(m){mode=m;$("credentials").hidden=!["signup","login"].includes(m);$("profile-fields").hidden=m==="login";$("account-modes").hidden=m==="edit";
 $("dialog-heading").textContent=m==="edit"?"Edit preferences":m==="login"?"Welcome back":m==="signup"?"Create account":"Get started";
 $("dialog-description").textContent=m==="edit"?"These rules apply to all orders.":"Set your preferences to try food ordering.";
 $("account-submit").textContent=m==="edit"?"Save preferences":m==="login"?"Log in":m==="signup"?"Create account":"Start ordering";
 for(const b of document.querySelectorAll("[data-mode]"))b.classList.toggle("active",b.dataset.mode===m);
 $("email").required=["signup","login"].includes(m);$("password").required=["signup","login"].includes(m);$("budget").required=m!=="login";$("form-error").textContent="";
}
function openAccount(edit=false){switchMode(edit?"edit":"demo");if(edit&&profile){for(const k of ["city","diet","budget","address","lat","lng"])$(k).value=profile[k]??"";for(const c of $("allergen-grid").querySelectorAll("input"))c.checked=profile.allergens.includes(c.value)}
 if(!$("account").open)$("account").showModal();$("close-dialog").hidden=!token;
}
function formProfile(){let p={city:$("city").value,diet:$("diet").value,budget:Number($("budget").value),address:$("address").value,allergens:[...$("allergen-grid").querySelectorAll("input:checked")].map(x=>x.value)};
 if($("lat").value!==""||$("lng").value!==""){if($("lat").value===""||$("lng").value==="")throw Error("Enter both coordinates.");p.lat=Number($("lat").value);p.lng=Number($("lng").value)}return p;
}
$("account-form").addEventListener("submit",async ev=>{ev.preventDefault();$("account-submit").disabled=true;$("form-error").textContent="";
 try{if(mode==="edit"){await api("/api/profile","PUT",formProfile());resetCatalogueSelection()}
 else{let body=mode==="login"?{}:formProfile();if(mode!=="demo"){body.email=$("email").value;body.password=$("password").value}
 let res=await api(mode==="demo"?"/api/eval/token":"/api/auth/"+mode,"POST",body);token=res.token;sessionStorage.setItem("twiggy-token",token)}
 await loadProfile();await loadCart();$("account").close();
 if(mode!=="edit")restoreTracking();}
 catch(e){$("form-error").textContent=e.message}finally{$("account-submit").disabled=false}
});
async function loadProfile(){profile=await api("/api/profile");$("city-label").textContent=profile.city;$("logout").hidden=false;$("budget-display").textContent=rupee(profile.budget);
 $("preferences").replaceChildren(el("span","tag",dietNames[profile.diet]||profile.diet),...((profile.allergens.length?profile.allergens.map(a=> "No "+a.replace("_"," ")) : ["No allergies selected"]).map(a=>el("span","tag",a))));$("address-label").textContent=profile.address;
}
async function loadCart(){const cart=await api("/api/cart");paintCart(cart)}
function paintCart(cart){$("cart-items").replaceChildren();$("empty-cart").hidden=cart.items.length>0;$("cart-count").textContent=cart.items.reduce((a,i)=>a+i.quantity,0)+" items";$("cart-eta").textContent=cart.eta_minutes?cart.eta_minutes+" min":"— min";$("subtotal").textContent=rupee(cart.total);$("total").textContent=rupee(cart.total);$("budget-display").textContent=rupee(cart.budget);$("preview").disabled=!cart.items.length||busy;
 for(const item of cart.items){let row=el("div","cart-line"),body=el("div");body.append(el("strong","",item.name),el("small","",item.restaurant_name));let qty=el("div","qty");
 for(const delta of [-1,1]){let b=el("button","",delta<0?"−":"+");b.type="button";b.disabled=busy;b.addEventListener("click",async()=>{if(busy)return;try{paintCart(await api("/api/cart","POST",{dish_id:item.dish_id,operation:"set",quantity:Math.max(0,item.quantity+delta)}));resetCatalogueSelection();$("quick-actions").hidden=true}catch(e){bubble("assistant",e.message)}});if(delta===1)qty.append(el("span","",item.quantity));qty.append(b)}
 body.append(qty);row.append(body,el("div","price",rupee(item.line_total)));$("cart-items").append(row)}
}
function bubble(role,text=""){let row=el("div","message "+role);if(role==="assistant")row.append(el("div","avatar","✳"));let b=el("div","bubble",text);row.append(b);$("feed").append(row);scroll();return b}
function scroll(){$("feed").scrollTop=$("feed").scrollHeight}
function trace(e){if(e.status==="running"){toolCounter++;$("trace-count").textContent=toolCounter;if(toolCounter===1)$("trace").replaceChildren();
 activeTool=el("div","tool");activeTool.append(el("span","",e.name.replaceAll("_"," ")),el("span","","Running…"));$("trace").prepend(activeTool)}
 else if(activeTool){activeTool.lastChild.textContent=e.status==="done"?"✓ Done":"Blocked";if(e.status==="blocked"){activeTool.classList.add("blocked");activeTool.title=e.detail||""}}}
function deactivateCatalogueControls(){
 document.querySelectorAll(".catalogue-control").forEach(control=>control.disabled=true);
}
function resetCatalogueSelection(){
 deactivateCatalogueControls();catalogueSelection.clear();activeCatalogue=null;
}
function renderCatalogue(reply,page){
 if(activeCatalogue?.page.catalogue_id!==page.catalogue_id)catalogueSelection.clear();
 activeCatalogue={reply,page};
 reply.classList.add("catalogue-bubble");
 reply.replaceChildren(el("strong","catalogue-title",page.summary),el("p","catalogue-note","Select several dishes and quantities, even across pages, then add them together."));
 const typeList=el("div","catalogue-types");
 for(const type of page.types||[]){typeList.append(el("span","catalogue-type",type.name+" · "+type.count))}
 if(typeList.childNodes.length)reply.append(typeList);
 const list=el("div","catalogue-list"), rowControls=[];
 const selectionPanel=el("div","batch-panel"), selectedList=el("div","batch-selected-list");
 const selectionTitle=el("strong","batch-title"), selectionPrice=el("small","batch-price"), warning=el("p","batch-warning");
 warning.setAttribute("role","status");
 const addAll=el("button","catalogue-control primary-btn batch-add","Add selected to cart");
 const clear=el("button","catalogue-control text-btn","Clear selection");
 const isCurrent=()=>activeCatalogue?.reply===reply&&!busy;
 function update(){
  const chosen=[...catalogueSelection.values()].sort((a,b)=>a.number-b.number);
  const count=chosen.reduce((n,i)=>n+i.quantity,0), total=chosen.reduce((n,i)=>n+i.price*i.quantity,0);
  selectionTitle.textContent=count?count+" portions · "+chosen.length+" dishes":"No dishes selected";
  selectionPrice.textContent="Selected "+rupee(total)+(page.remaining_budget!=null?" · Remaining budget "+rupee(page.remaining_budget):"");
  const overBudget=page.remaining_budget!=null&&total>page.remaining_budget;
  warning.textContent=overBudget?"Selected dishes exceed your remaining budget. Reduce the quantity.":"";
  clear.disabled=count===0;addAll.disabled=count===0||overBudget;
  addAll.textContent=count?"Add "+count+" items · "+rupee(total):"Add selected to cart";
  selectedList.replaceChildren();
  for(const item of chosen){
   const entry=el("div","batch-selected-item");
   const label=el("span","",item.number+". "+item.name+" × "+item.quantity);
   const remove=el("button","catalogue-control text-btn","Remove");
   remove.type="button";remove.setAttribute("aria-label","Remove "+item.name+" from selection");
   remove.onclick=()=>{if(isCurrent()){catalogueSelection.delete(item.number);update()}};
   entry.append(label,remove);selectedList.append(entry);
  }
  for(const {item,row,minus,plus,amount,choose} of rowControls){
   const qty=catalogueSelection.get(item.number)?.quantity||0;
   row.classList.toggle("catalogue-selected",qty>0);amount.textContent=qty;
   choose.textContent=qty?"Selected":"Select";choose.setAttribute("aria-pressed",String(qty>0));
   minus.disabled=qty===0;plus.disabled=qty>=100||(!qty&&chosen.length>=25);
   choose.disabled=!qty&&chosen.length>=25;
  }
 }
 function setQty(item,quantity){
  if(!isCurrent())return;
  if(quantity<=0)catalogueSelection.delete(item.number);
  else if(quantity<=100&&(catalogueSelection.has(item.number)||catalogueSelection.size<25))
   catalogueSelection.set(item.number,{...item,quantity});
  update();
 }
 for(const item of page.items){
  const row=el("div","catalogue-item"), info=el("div","catalogue-item-info"), meta=el("div","catalogue-meta");
  info.append(el("strong","",item.number+". "+item.name),el("small","",item.restaurant_name));
  meta.append(el("strong","",rupee(item.price)+" each"),el("small","",item.eta_minutes+" min · ★ "+item.rating));
  const controls=el("div","batch-item-controls");
  const choose=el("button","catalogue-control catalogue-add","Select");
  const qty=el("div","qty batch-qty"), minus=el("button","catalogue-control","−"), plus=el("button","catalogue-control","+"), amount=el("span","","0");
  for(const button of [choose,minus,plus])button.type="button";
  choose.setAttribute("aria-label","Select "+item.name+" from "+item.restaurant_name);
  minus.setAttribute("aria-label","Decrease quantity for option "+item.number);
  plus.setAttribute("aria-label","Increase quantity for option "+item.number);
  choose.onclick=()=>setQty(item,catalogueSelection.has(item.number)?0:item.requested_quantity||1);
  minus.onclick=()=>setQty(item,(catalogueSelection.get(item.number)?.quantity||0)-1);
  plus.onclick=()=>setQty(item,(catalogueSelection.get(item.number)?.quantity||0)+1);
  qty.append(minus,amount,plus);controls.append(choose,qty);row.append(info,meta,controls);list.append(row);
  rowControls.push({item,row,minus,plus,amount,choose});
 }
 reply.append(list);
 const nav=el("div","catalogue-nav");
 const previous=el("button","catalogue-control soft-btn","Previous");previous.type="button";previous.disabled=!page.has_previous;
 previous.onclick=()=>send("previous page",{navigation:true});
 const next=el("button","catalogue-control soft-btn","Next results");next.type="button";next.disabled=!page.has_next;
 next.onclick=()=>send("show more",{navigation:true});
 nav.append(previous,el("span","catalogue-page","Page "+page.page+" of "+page.page_count),next);reply.append(nav);
 const heading=el("div","batch-header");heading.append(selectionTitle,clear);
 selectionPanel.append(heading,selectionPrice,selectedList,warning,addAll);reply.append(selectionPanel);
 clear.type="button";clear.onclick=()=>{if(isCurrent()){catalogueSelection.clear();update()}};
 addAll.type="button";addAll.onclick=()=>{
  if(!isCurrent()||!catalogueSelection.size)return;
  const selections=[...catalogueSelection.values()].sort((a,b)=>a.number-b.number);
  send("add options "+selections.map(item=>item.number+" x "+item.quantity).join(", "),{batch:true});
 };
 update();scroll();
}
async function readSse(response,onEvent){if(!response.ok)throw Error("Request failed: "+response.status);const reader=response.body.getReader(),decoder=new TextDecoder();let buffer="";
 while(true){const {value,done}=await reader.read();if(done)break;buffer+=decoder.decode(value,{stream:true});let parts=buffer.split("\n\n");buffer=parts.pop();for(const part of parts)for(const line of part.split("\n"))if(line.startsWith("data: "))onEvent(JSON.parse(line.slice(6)))}
}
async function send(text,options={}){
 if(!text.trim()||busy)return;if(!token){openAccount();return}
 const prior=activeCatalogue;
 const navigation=options.navigation||/^(show more(?: dishes| results| options)?|more(?: dishes| results| options)?|next(?: page)?|previous(?: page)?|back|prev(?: page)?)[.! ]*$/i.test(text.trim());
 const selection=options.batch||/^(?:(?:add|choose|select)\s+)?options?\s+\d/i.test(text.trim());
 const catalogueId=prior&&(navigation||selection)?prior.page.catalogue_id:null;
 deactivateCatalogueControls();
 if(!navigation&&!selection)resetCatalogueSelection();
 busy=true;$("send").disabled=true;$("message").disabled=true;$("preview").disabled=true;$("quick-actions").hidden=true;$("welcome").hidden=true;
 bubble("user",text);const reply=bubble("assistant","");let action="",catalogue=null;
 try{
  const response=await fetch("/api/chat",{method:"POST",headers:{"Content-Type":"application/json",Authorization:"Bearer "+token},body:JSON.stringify({text,...(catalogueId?{catalogue_id:catalogueId}:{})})});
  await readSse(response,e=>{if(e.type==="tool")trace(e);if(e.type==="delta"){reply.textContent+=e.text;scroll()}if(e.type==="cart")paintCart(e.cart);if(e.type==="order")startTracking(e.order);if(e.type==="catalogue")catalogue=e.catalogue;
   if(e.type==="done"){action=e.action;$("quick-actions").hidden=!(action==="preview"||action==="high_confirmation")}});
 }catch(e){reply.textContent+="Connection interrupted. "+e.message}
 finally{
  busy=false;$("send").disabled=false;$("message").disabled=false;
  try{await loadCart()}catch{}
  if(action==="catalogue"&&catalogue)renderCatalogue(reply,catalogue);
  else if(options.batch&&action==="blocked"&&prior&&activeCatalogue===prior){
   // A failed transaction leaves the cart unchanged; let the user refine the selection.
   renderCatalogue(prior.reply,prior.page);
  }else resetCatalogueSelection();
  $("message").focus();
 }
}
const orderStages=["PLACED","ACCEPTED","PREPARING","OUT_FOR_DELIVERY","DELIVERED"];
const chatOrderCards=new Map();
const deliveryLabels={PLACED:"Order placed",ACCEPTED:"Restaurant accepted",PREPARING:"Preparing your food",OUT_FOR_DELIVERY:"On the way",DELIVERED:"Delivered",CANCELLED:"Order cancelled"};
const terminal=s=>["DELIVERED","CANCELLED"].includes(s);
function demoClock(seconds){
 return seconds==null?"—":String(Math.floor(seconds/60)).padStart(2,"0")+":"+String(seconds%60).padStart(2,"0");
}
function orderCard(order){
 let card=chatOrderCards.get(order.order_id);
 if(card?.row.isConnected)return card;
 const feed=$("feed"),nearBottom=feed.scrollHeight-feed.scrollTop-feed.clientHeight<180;
 const row=el("div","message assistant order-tracker-message");row.append(el("div","avatar","✳"));
 const box=el("section","chat-order-card");box.setAttribute("aria-label","Live order tracking");box.setAttribute("aria-live","off");box.dataset.orderId=order.order_id;
 const top=el("div","chat-order-top"),heading=el("div","chat-order-heading");
 heading.append(el("span","chat-order-id","ORDER #"+order.order_id.slice(0,8).toUpperCase()),el("h3","","Delivery progress"));
 const live=el("span","chat-order-live","Connecting");top.append(heading,live);
 const status=el("div","chat-order-status");status.setAttribute("role","status");status.setAttribute("aria-live","polite");
 const metrics=el("div","chat-order-metrics"), etaBox=el("div","chat-order-metric"),clockBox=el("div","chat-order-metric");
 const eta=el("strong","","—"),clock=el("strong","","—");
 etaBox.append(el("small","","Estimated remaining"),eta);clockBox.append(el("small","","Demo countdown"),clock);metrics.append(etaBox,clockBox);
 const timeline=el("ol","chat-order-steps");timeline.setAttribute("aria-label","Order stages");
 const progress=el("div","chat-order-progress");progress.setAttribute("aria-hidden","true");
 const bar=el("div","chat-order-progress-bar");progress.append(bar);
 const connection=el("p","chat-order-connection","Connecting to live updates…");
 const view=el("button","soft-btn chat-order-view","View delivery details");view.type="button";
 view.onclick=async()=>{
  try{
   if(activeOrder?.order_id!==order.order_id){
    if(busy)return;
    view.disabled=true;
    const updated=await api("/api/orders/"+encodeURIComponent(order.order_id)+"/delivery");
    startTracking(updated);
   }else if(!$("retry-tracking").hidden){
    startTracking(activeOrder);
   }
   $("track-panel").scrollIntoView({behavior:"smooth",block:"nearest"});
  }catch(error){connection.textContent=error.message;}
  finally{view.disabled=false;}
 };
 box.append(top,status,metrics,progress,timeline,connection,view);
 row.append(box);$("welcome").hidden=true;feed.append(row);
 card={row,box,live,status,eta,clock,timeline,bar,connection,view,lastStatus:null,lastOrder:null};
 chatOrderCards.set(order.order_id,card);
 if(nearBottom)scroll();
 return card;
}
function pauseChatOrder(order){
 const card=chatOrderCards.get(order?.order_id);
 if(!card||terminal(order.status))return;
 card.live.textContent="Paused";card.live.className="chat-order-live paused";
 card.connection.textContent="Tracking another order. Select Resume tracking to switch back.";
 card.view.textContent="Resume tracking";
}
function renderChatOrder(order){
 const card=orderCard(order),changed=card.lastStatus!==order.status;
 const old=card.lastOrder;
 if(changed){
  card.status.textContent=deliveryLabels[order.status]||order.status.replaceAll("_"," ");
  card.status.dataset.status=order.status;
  const stages=order.status==="CANCELLED"?["PLACED","CANCELLED"]:orderStages;
  card.timeline.replaceChildren();
  for(const stage of stages){
   const complete=order.timeline.includes(stage);
   const item=el("li","chat-order-stage"+(complete?" complete":"")+(order.status===stage?" current":""));
   item.append(el("span","chat-stage-dot",complete?"✓":""),el("span","",deliveryLabels[stage]));
   if(order.status===stage)item.setAttribute("aria-current","step");
   card.timeline.append(item);
  }
  card.bar.style.width=(order.status==="CANCELLED"?100:Math.max(0,orderStages.indexOf(order.status))/4*100)+"%";
  card.bar.classList.toggle("cancelled",order.status==="CANCELLED");
  card.lastStatus=order.status;
 }
 const d=order.delivery || (!changed&&old?.delivery);
 card.eta.textContent=order.status==="CANCELLED"?"—":order.status==="DELIVERED"?"0 min":d?.estimated_minutes_remaining!=null?d.estimated_minutes_remaining+" min":order.eta_minutes+" min";
 card.clock.textContent=order.status==="DELIVERED"?"00:00":order.status==="CANCELLED"?"—":demoClock(d?.demo_remaining_seconds);
 card.view.textContent="View delivery details";
 if(terminal(order.status)){
  card.live.className="chat-order-live terminal"+(order.status==="CANCELLED"?" cancelled":"");
  card.live.textContent=order.status==="DELIVERED"?"Delivered":"Cancelled";
  card.connection.textContent=order.status==="DELIVERED"?"Your demo delivery is complete.":"Tracking ended.";
 }else if(card.live.classList.contains("paused")||card.live.classList.contains("terminal")){
  card.live.className="chat-order-live";card.live.textContent="Connecting";
  card.connection.textContent="Connecting to live updates…";
 }
 card.lastOrder=order;
}
function setChatTrackingConnection(order,message,state){
 const card=chatOrderCards.get(order?.order_id);
 if(!card||!card.row.isConnected||terminal(order.status))return;
 card.connection.textContent=message;
 card.live.className="chat-order-live"+(state==="live"?" connected":state==="paused"?" paused":"");
 card.live.textContent=state==="live"?"Live":state==="paused"?"Disconnected":"Connecting";
 card.view.textContent=state==="paused"?"Reconnect tracking":"View delivery details";
}

function showOrder(order){
 const newOrder=activeOrder?.order_id!==order.order_id;
 if(newOrder&&activeOrder)pauseChatOrder(activeOrder);
 activeOrder=order;$("track-panel").hidden=false;$("order-status").textContent=order.status.replaceAll("_"," ");
 if(newOrder){DeliveryMap.clear();$("delivery-timing").hidden=true;}
 $("steps").replaceChildren();let stages=order.status==="CANCELLED"?["PLACED","CANCELLED"]:orderStages;
 for(const s of stages)$("steps").append(el("div","step "+(order.timeline.includes(s)?"complete":""),s.replaceAll("_"," ")));
 $("cancel").disabled=! ["PLACED","ACCEPTED"].includes(order.status);
 const d=order.delivery;
 if(d){
  $("delivery-timing").hidden=order.status==="CANCELLED";
  $("delivery-eta").textContent=d.estimated_minutes_remaining===null?"—":d.estimated_minutes_remaining+" min";
  const secs=d.demo_remaining_seconds;
  $("delivery-clock").textContent=demoClock(secs);
 }
 DeliveryMap.update(order);
 renderChatOrder(order);
}
const finished=order=>["DELIVERED","CANCELLED"].includes(order.status);
function startTracking(order){
 if(tracker)tracker.abort();
 showOrder(order);$("retry-tracking").hidden=true;
 tracker=new AbortController();const signal=tracker.signal;
 function setState(message,state="connecting"){if(!signal.aborted){$("delivery-stream-state").textContent=message;setChatTrackingConnection(activeOrder,message,state);}}
 async function connect(){
  for(let attempt=0;attempt<4&&!signal.aborted;attempt++){
   try{
    if(finished(activeOrder)){
     if(!activeOrder.delivery){const res=await api("/api/orders/"+encodeURIComponent(order.order_id)+"/delivery");if(signal.aborted)return;showOrder(res)}
     setState(activeOrder.status==="DELIVERED"?"Demo order delivered.":"Order cancelled.");return;
    }
    setState(attempt?"Reconnecting to delivery updates…":"Connecting to live delivery updates…");
    const resp=await fetch("/api/orders/"+encodeURIComponent(order.order_id)+"/events",{headers:{Authorization:"Bearer "+token},signal});
    await readSse(resp,update=>{
     if(signal.aborted)return;
     showOrder(update);
     setState(finished(update)?(update.status==="DELIVERED"?"Demo order delivered.":"Order cancelled."):"Live demo updates · every second","live");
    });
    if(signal.aborted||finished(activeOrder))return;
   }catch(e){if(signal.aborted)return;}
   if(attempt<3)await new Promise(resolve=>setTimeout(resolve,1500));
  }
  if(!signal.aborted){setState("Tracking interrupted. Reconnect to continue.","paused");$("retry-tracking").hidden=false;}
 }
 connect();
}
async function restoreTracking(){
 try{const order=await api("/api/orders/latest/delivery");if(!activeOrder&&!finished(order))startTracking(order)}
 catch{} // A fresh user has no past orders.
}
$("retry-tracking").onclick=()=>{if(activeOrder)startTracking(activeOrder)};
$("composer").addEventListener("submit",e=>{e.preventDefault();let text=$("message").value;$("message").value="";send(text)});
$("preview").addEventListener("click",()=>send("preview"));$("cancel").addEventListener("click",()=>send("cancel order"));
document.querySelectorAll("[data-prompt]").forEach(b=>b.addEventListener("click",()=>send(b.dataset.prompt)));
document.querySelectorAll("[data-quick]").forEach(b=>b.addEventListener("click",()=>send(b.dataset.quick)));
document.querySelectorAll("[data-mode]").forEach(b=>b.addEventListener("click",()=>switchMode(b.dataset.mode)));
$("open-profile").onclick=()=>openAccount(!!token);$("edit-profile").onclick=()=>openAccount(!!token);$("close-dialog").onclick=()=> $("account").close();
$("logout").onclick=async()=>{if(tracker)tracker.abort();try{await api("/api/auth/logout","POST")}catch{}sessionStorage.removeItem("twiggy-token");location.reload()};
$("new-chat").onclick=async()=>{if(busy)return;try{if(token)await api("/api/chat/reset","POST");resetCatalogueSelection();document.querySelectorAll("#feed .message").forEach(e=>e.remove());chatOrderCards.clear();$("welcome").hidden=false;$("quick-actions").hidden=true;if(activeOrder&&!finished(activeOrder)){renderChatOrder(activeOrder);setChatTrackingConnection(activeOrder,$("delivery-stream-state").textContent,$("retry-tracking").hidden?"live":"paused");}}catch(e){bubble("assistant",e.message)}};
(async()=>{if(token){try{await loadProfile();await loadCart();restoreTracking();return}catch{sessionStorage.removeItem("twiggy-token");token=null}}openAccount()})();
