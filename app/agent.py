"""A constrained tool-calling agent. The model can plan discovery; code owns side effects."""
import asyncio
import json
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from functools import lru_cache
from collections import Counter
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from app.auth import read_profile
from app.db import Session, ChatState
from app.schemas import normalize_allergens
from app.conversation import normalize_message, MEMORY_REQUEST, LAST_ORDER_REQUEST, REFINEMENT
from app.memory import past_choices

YES=re.compile(r"^(yes|yes please|confirm|confirm order|place order|place it|go ahead|sure|haan|ha|ok|okay|proceed)[.! ]*$",re.I)
NO=re.compile(r"^(no|no thanks|stop|don't order|do not order|not now)[.! ]*$",re.I)
NUMBERS={"one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"seven":7,"eight":8,"nine":9,"ten":10}
CUISINES={"chinese":"Chinese","biryani":"Biryani","dessert":"Desserts","sweet":"Desserts","seafood":"Seafood",
          "south indian":"South Indian","north indian":"North Indian","street food":"Street Food","healthy":"Healthy"}
DISH_TERMS=["hyderabadi chicken biryani","chicken biryani","mutton biryani","paneer biryani","veg dum biryani","egg fried rice",
 "prawn curry","crab masala","fish fry","egg biryani","paneer tikka","chilli paneer","kadai paneer","dal makhani",
 "mysore masala dosa","masala dosa","idli sambar","rava upma","lemon rice","jeera rice","millet khichdi",
 "gulab jamun","rasmalai","brownie","peanut chikki","vada pav","pani puri","bhel puri","veg manchurian",
 "hakka noodles","fried rice","chicken","paneer","dosa","idli","biryani","salad","sandwich","roll","khichdi"]
ALLERGEN_PATTERNS={"peanut":r"peanuts?|groundnuts?","tree_nut":r"tree[ _-]?nuts?|almonds?|cashews?",
    "dairy":r"dairy|milk|lactose","gluten":r"gluten|wheat","soy":r"soy|soya","shellfish":r"shellfish","egg":r"eggs?"}
USER_LOCKS={}
CATALOGUE_PAGE_SIZE = 12
BROWSE_REQUEST = re.compile(r"\b(?:show|list|browse|display|all|every|catalogue|catalog|menu)\b", re.I)
OTHER_REQUEST = re.compile(r"\b(?:other|different|alternatives?)\b", re.I)
NEXT_PAGE = re.compile(r"^(?:show more(?: dishes| results| options)?|more(?: dishes| results| options)?|next(?: page)?)\s*[.!]?$",re.I)
PREVIOUS_PAGE = re.compile(r"^(?:previous(?: page)?|back|prev(?: page)?)\s*[.!]?$",re.I)
OPTION_CHOICE = re.compile(r"^(?:(?:add|choose|select)\s+)?options?\s+(.+?)[.! ]*$",re.I)
# A vague adjective alone is not a food choice. Ask before the model can
# invent a cuisine, rating threshold or other restriction. Explicit delegation
# ("surprise me") and concrete food/preferences still use normal discovery.
VAGUE_FOOD_REQUEST = re.compile(
    r"^(?:(?:please\s+)?(?:i\s+(?:want|need|would like|feel like)|(?:get|give|find)(?:\s+me)?|order)\s+)?"
    r"(?:(?:something|anything)(?:\s+(?:nice|good|tasty|delicious|yummy|different))?"
    r"|(?:some\s+)?food|what should i eat)(?:\s+(?:to eat|please))?[.!? ]*$",
    re.I,
)

def parse_option_selection(text):
    """Parse an exact numbered list; no partial acceptance of invalid input."""
    match = OPTION_CHOICE.fullmatch(text)
    if not match: return None
    parts = re.split(r"\s*(?:,|;|\band\b|\+)\s*",match.group(1))
    if not 1 <= len(parts) <= 25: return []
    result = []
    for part in parts:
        item = re.fullmatch(r"(?:option\s+)?(\d{1,4})(?:\s*[x×]\s*(\d{1,3}))?",part)
        if not item: return []
        index, qty = int(item.group(1)), int(item.group(2)) if item.group(2) else None
        if index < 1 or (qty is not None and not 1 <= qty <= 100): return []
        if any(i == index for i,_ in result): return []
        result.append((index,qty))
    return result
ALTERNATIVE_REQUEST = re.compile(
    r"\b(?:other|different|alternatives?|options|show|suggest)\b|\banother\s+(?:[a-z]+\s+){0,3}dish\b",
    re.I,
)

def base_dish_name(name):
    """Treat size and special variants as the same underlying dish."""
    return re.sub(r"(?:\s*\([^)]*\)\s*)+$", "", name.casefold()).strip()

def normalize_food_text(text):
    """Normalize spelling without changing the requested ingredient or dish."""
    text = text.casefold().replace("’", "'")
    return re.sub(r"\b(?:biriyani|briyani|birianis)\b", "biryani", text)

@lru_cache(maxsize=1)
def catalogue_terms():
    """Use catalogue dish names only as vocabulary, never restaurant descriptions."""
    path = Path(__file__).resolve().parents[1] / "data" / "twiggy_genie_v1" / "dishes.json"
    names = {base_dish_name(row["name"]) for row in json.loads(path.read_text(encoding="utf-8"))}
    generic = set(DISH_TERMS) | {
        "mutton", "beef", "pork", "lamb", "goat", "duck", "turkey",
        "fish", "prawn", "shrimp", "crab", "egg", "tofu", "noodles", "rice",
        "biryani", "curry", "roll", "sandwich", "soup", "pizza", "burger"
    }
    return sorted(names | generic, key=lambda name: (-len(name.split()), -len(name), name))

def term_in_text(term, text):
    return re.search(r"(?<!\w)" + re.escape(term) + r"s?(?!\w)", text) is not None

def dish_name_matches(name, query):
    """Validate matches using only the dish name, not restaurant text."""
    if not query:
        return True
    tokens = set(re.findall(r"[a-z0-9]+", normalize_food_text(name)))
    wanted = re.findall(r"[a-z0-9]+", normalize_food_text(query))
    return all(token in tokens or token.rstrip("s") in tokens for token in wanted)

def requested_dish(text):
    """Prefer the longest catalogue phrase. Do not drop named proteins or modifiers."""
    t = normalize_food_text(text)
    # Search for actual requested food before instructions about budget, timing or exclusions.
    phrase = re.split(
        r"[,;.!?]|\b(?:under|within|below|at most|without|no|avoid|allergic to|for|from)\b|\bin\s+\d+",
        t, maxsplit=1
    )[0]
    match = next((term for term in catalogue_terms() if term_in_text(term, phrase)), "")
    if not match:
        return ""
    # Preserve unknown but explicit proteins when a generic dish/category was matched.
    proteins = re.findall(r"\b(?:mutton|chicken|beef|pork|lamb|goat|fish|prawn|shrimp|crab|egg|paneer|tofu|duck|turkey)\b", phrase)
    for protein in dict.fromkeys(proteins):
        if not term_in_text(protein, match):
            match = protein + " " + match
    # For a single generic food word, keep a meaningful preparation name. This avoids
    # treating "tandoori chicken" or "mutton keema" as any chicken/mutton item.
    if len(match.split()) == 1:
        cleaned = re.sub(
            r"\b(?:i|me|my|am|want|would|like|love|please|can|you|could|order|add|get|find|give|show|suggest|recommend|list|browse|display|all|every|available|catalogue|catalog|menu|types?|results?|swap|replace|remove|make|set|change|quantity|to|instead|with|of|chinese|south|north|indian|something|some|another|other|different|options?|dish(?:es)?|food|a|an|the|and|spicy|mild|light|less|more|hot|sweet|healthy|vegetarian|veg|nonveg|jain|dinner|lunch|breakfast|snack|portions?|servings?|one|two|three|four|five|six|seven|eight|nine|ten|x)\b|\d+",
            " ", phrase
        )
        cleaned = " ".join(re.findall(r"[a-z]+", cleaned))
        if cleaned and term_in_text(match, cleaned) and len(cleaned.split()) <= 5:
            match = cleaned
    return match

def matching_dish_results(restaurants, requested_name):
    """Keep actual matching dishes before recommending or mutating the cart."""
    filtered = []
    for restaurant in restaurants:
        dishes = [d for d in restaurant["matching_dishes"]
                  if dish_name_matches(d["name"], requested_name)]
        if dishes:
            filtered.append({**restaurant, "matching_dishes": dishes})
    return filtered

def alternative_choices(restaurants, cart_items, quantity):
    """Return up to five distinct options; never select one automatically."""
    seen = {base_dish_name(item["name"]) for item in cart_items}
    options = []
    for restaurant in restaurants:
        for dish in restaurant["matching_dishes"]:
            name = base_dish_name(dish["name"])
            if name in seen:
                continue
            seen.add(name)
            options.append(dict(dish, restaurant_name=restaurant["name"],
                                requested_quantity=quantity))
            if len(options) == 5:
                return options
    return options

def browse_catalogue(restaurants, quantity):
    """Keep every eligible dish ID, even across restaurants and size variants."""
    options = {}
    for restaurant in restaurants:
        for dish in restaurant["matching_dishes"]:
            options[dish["dish_id"]] = {
                "dish_id": dish["dish_id"],
                "restaurant_id": dish["restaurant_id"],
                "name": dish["name"],
                "restaurant_name": restaurant["name"],
                "price": dish["price"],
                "eta_minutes": dish["eta_minutes"],
                "rating": dish["rating"],
                "veg_type": dish["veg_type"],
                "requested_quantity": quantity,
            }
    return sorted(options.values(), key=lambda d: (
        base_dish_name(d["name"]),d["price"],d["eta_minutes"],-d["rating"],d["restaurant_name"],d["dish_id"]
    ))

def catalogue_profile_key(profile):
    # Avoid displaying or selecting suggestions made under old dietary/address constraints.
    return json.dumps({key:profile.get(key) for key in
        ("city","diet","allergens","budget","lat","lng","address")},sort_keys=True)

def clear_suggestions(state):
    for key in ("suggestions","suggestions_mode","suggestions_page",
                "suggestions_profile","suggestions_cart_revision","catalogue_id"):
        state.pop(key,None)

def catalogue_page(options, page_number, catalogue_id=None, remaining_budget=None):
    total = len(options)
    page_count = max(1,(total + CATALOGUE_PAGE_SIZE - 1) // CATALOGUE_PAGE_SIZE)
    page_number = max(1,min(page_number,page_count))
    start = (page_number - 1) * CATALOGUE_PAGE_SIZE
    end = min(start+CATALOGUE_PAGE_SIZE,total)
    # All menu listings are retained. The page limits display only, never search.
    types = Counter(base_dish_name(d["name"]) for d in options)
    types_display = [{"name":name.title(),"count":count} for name,count in sorted(types.items())]
    restaurant_count = len({d["restaurant_id"] for d in options})
    summary = (
        f"Found {total} matching menu listings across {restaurant_count} open restaurants "
        f"({len(types)} dish types). Showing {start+1}–{end} of {total}."
    )
    items = [dict(d, number=start+i+1) for i,d in enumerate(options[start:end])]
    return {"summary":summary,"items":items,"types":types_display,
            "catalogue_id":catalogue_id,"remaining_budget":remaining_budget,
            "total":total,"page":page_number,"page_count":page_count,
            "start":start+1,"end":end,"has_next":page_number<page_count,
            "has_previous":page_number>1}

def catalogue_text(page):
    lines = [page["summary"], "Your cart is unchanged.", ""]
    # A quick inventory avoids confusing 3 distinct chicken recipes with 65 vendor/size listings.
    types = page["types"]
    if types:
        lines.append("Dish types: "+", ".join(f"{t['name']} ({t['count']})" for t in types))
        lines.append("")
    for d in page["items"]:
        qty = d["requested_quantity"]
        amount = f"₹{d['price']}" if qty==1 else f"{qty} × ₹{d['price']} = ₹{qty*d['price']}"
        lines.append(f"{d['number']}. {d['name']} — {amount} — {d['eta_minutes']} min — {d['restaurant_name']}")
    lines.append("")
    lines.append(f"Page {page['page']} of {page['page_count']}. Select multiple dishes, or say 'add options 1, 2 x 3'.")
    if page["has_next"]:
        lines.append("Say 'show more' for the next page.")
    if page["has_previous"]:
        lines.append("Say 'previous page' to go back.")
    return "\n".join(lines)

def option_text(options):
    lines = ["Here are some different dishes that fit your preferences and remaining budget:", ""]
    for index, dish in enumerate(options, 1):
        qty = dish["requested_quantity"]
        amount = f"₹{dish['price']}" if qty == 1 else f"{qty} × ₹{dish['price']} = ₹{qty * dish['price']}"
        lines.append(f"{index}. {dish['name']} — {amount} — {dish['eta_minutes']} min ({dish['restaurant_name']})")
    lines.extend(["", "Your cart is unchanged. Reply 'add option 1' or choose another listed number."])
    return "\n".join(lines)


def load_state(uid):
    with Session() as db:
        s=db.get(ChatState,uid); return dict(s.state) if s else {}

def save_state(uid,state):
    with Session.begin() as db:
        s=db.get(ChatState,uid)
        if s: s.state=dict(state)
        else: db.add(ChatState(user_id=uid,state=dict(state)))

@asynccontextmanager
async def connect(token):
    # In-process HTTP transport still uses the official MCP client and the exact authenticated /mcp route.
    # Set MCP_REMOTE_URL to exercise a deployed separate server over a real network.
    remote=os.getenv("MCP_REMOTE_URL")
    from app.main import app
    options={} if remote else {"transport":httpx.ASGITransport(app=app)}
    url=remote or "http://twiggy.internal/mcp"
    async with httpx.AsyncClient(headers={"Authorization":"Bearer "+token},trust_env=False,timeout=40,**options) as client:
        async with streamable_http_client(url,http_client=client) as (r,w,_):
            async with ClientSession(r,w) as session:
                await session.initialize()
                yield session

class ToolFailure(Exception): pass

def number(x): return int(x) if x.isdigit() else NUMBERS.get(x,1)

def parse_constraints(text,profile,previous=None):
    t=text.casefold().replace("’","'")
    f=dict(previous or {})
    budget=re.search(r"(?:under|within|below|at most|budget(?: of)?|less than|up to|max(?:imum)?|not more than)\s*(?:₹|rs\.?|inr)?\s*([\d,]+)(?![\d,]|\s*(?:minutes?|mins?))",t)
    if not budget: budget=re.search(r"(?:₹|rs\.?|inr)\s*([\d,]+)\s*(?:budget|or less|maximum|max)?",t)
    if budget:
        b=int(budget.group(1).replace(",",""))
        if b>0: f["max_total"]=min(profile["budget"],f.get("max_total",profile["budget"]),b)
    deadline=re.search(r"(?:within|in|under|less than|at most|arrives in)\s*(\d+)\s*(?:minutes?|mins?)",t)
    if deadline: f["max_eta_minutes"]=int(deadline.group(1))
    if "jain" in t: f["diet"]="jain"
    elif "eggetarian" in t: f["diet"]="eggetarian"
    elif re.search(r"\b(?:vegetarian|veg)\b",t) and not re.search(r"non[- ]?veg",t): f["diet"]="veg"
    extra=set(f.get("exclude_allergens",[]))
    for a,p in ALLERGEN_PATTERNS.items():
        if re.search(rf"(?:\bno\b|without|avoid|allergic to|don't contain|free from)\s+(?:any\s+)?(?:{p})\b|(?:{p})[- ]free\b",t): extra.add(a)
    # Apply every recognized label in a coordinated exclusion list ("no peanuts or dairy").
    exclusion=re.findall(r"\b(?:no|without|avoid|allergic to|free from)\s+([^,;.!?]+)",t)
    for phrase in exclusion:
        phrase=re.split(r"\b(?:under|within|below|for|in|but|and i|and order|and add)\b",phrase,maxsplit=1)[0]
        for a,p in ALLERGEN_PATTERNS.items():
            if re.search(r"\b(?:"+p+r")\b",phrase): extra.add(a)
        if re.search(r"\bnuts?\b",phrase): extra.update(("peanut","tree_nut"))
    if extra: f["exclude_allergens"]=sorted(extra)
    return f

def intent(text):
    t=normalize_food_text(text)
    dish_query=requested_dish(t)
    query=dish_query
    # A numbered restaurant may be selected, but it cannot replace an explicit dish name.
    named=re.search(r"from\s+([a-z][a-z ]{1,25}?\s+\d{1,3})\b",t)
    if named:
        query=" ".join(part for part in (dish_query,named.group(1)) if part)
    cuisine=next((v for k,v in CUISINES.items() if k in t),None)
    if dish_query and cuisine=="Biryani":
        cuisine=None
    qty=1
    values=r"\d+|one|two|three|four|five|six|seven|eight|nine|ten"
    match=re.search(r"\b(?:for|make it|quantity(?: to)?|make that)\s+("+values+r")\b",t)
    if not match and dish_query:
        match=re.search(r"\b("+values+r")\s*(?:[x×]\s*)?"+re.escape(dish_query)+r"s?\b",t)
    if not match:
        match=re.search(r"\b("+values+r")\s+(?:portions?|servings?|orders?|paneer|chicken|mutton|lamb|beef|pork|fish|prawn|egg|veg|dosa|biryanis?|idli|bowls?)\b",t)
    named_edit=re.search(r"\b(?:make|set|change)\s+(.+?)\s+(?:to\s+)?("+values+r")\s*[.!]?$",t)
    if named_edit and dish_query: match=named_edit; qty=number(named_edit.group(2))
    elif match: qty=number(match.group(1))
    spicy_low=bool(re.search(r"less spicy|not spicy|mild|low spice|light",t))
    spicy_high=bool(re.search(r"\bspicy\b|high spice|extra hot",t)) and not spicy_low
    broad=bool(re.search(r"\b(?:jain|vegetarian|veg|eggetarian|dinner|lunch|breakfast|snack|spicy|gluten[- ]free|dairy[- ]free)\b",t))
    return {"query":query,"dish_query":dish_query,"cuisine":cuisine,"quantity":qty,
            "min_spice":3 if spicy_high else None,"max_spice":2 if spicy_low else None,
            "broad":broad,"edit":bool(re.search(r"\bmake (?:it|that)|\bquantity\b|\badd another",t) or named_edit),
            "spice_edit":bool(re.search(r"\bmake (?:it|that) (?:less|more) spicy\b",t)),
            "swap":bool(re.search(r"\bswap\b|\breplace\b|\binstead\b",t))}

def named_batch_plans(text):
    """Recognize explicit multi-food requests without combining unrelated proteins."""
    t=normalize_food_text(text)
    if not re.search(r"\b(?:add|order|get|buy|want)\b",t) or re.search(r"\b(?:swap|replace|remove|instead|make it)\b",t):
        return None
    # Shared constraints are parsed separately on the original text.
    t=re.split(r"[,;]?\s*(?:\band\s+)?\b(?:under|within|below|at most|less than|without|no|avoid|allergic to|budget|arrives in)\b",t,maxsplit=1)[0]
    parts=re.split(r"\s*(?:,|\band\b|\+)\s*",t.strip(" ,"))
    if len(parts)<2: return None
    plans=[intent(part.strip()) for part in parts]
    if not any(p["dish_query"] for p in plans): return None
    return plans

async def model_search_plan(text,profile,session,emit,stats):
    """Optional OpenAI-compatible function calling. Read-only discovery only; no order capability."""
    key=os.getenv("LLM_API_KEY")
    model=os.getenv("LLM_MODEL")
    if not key or not model: return None
    tools=await session.list_tools()
    search=next(t for t in tools.tools if t.name=="search_restaurants")
    schema=search.inputSchema
    payload={"model":model,"messages":[{"role":"system","content":"You are a food search planner. Return a search_restaurants tool call with useful filters if the request specifies a dish, cuisine or meaningful preference. If unclear, return one short clarification question. Never place orders or change profile. User profile: "+json.dumps({k:profile[k] for k in ("diet","allergens","city","budget")})},{"role":"user","content":text}],
       "tools":[{"type":"function","function":{"name":search.name,"description":search.description,"parameters":schema}}],"tool_choice":"auto","temperature":0}
    try:
        async with httpx.AsyncClient(timeout=25) as client:
            resp=await client.post(os.getenv("LLM_BASE_URL","https://api.groq.com/openai/v1").rstrip("/")+"/chat/completions",
                                   headers={"Authorization":"Bearer "+key},json=payload)
            resp.raise_for_status(); data=resp.json()
        usage=data.get("usage") or {}; stats["input_tokens"]+=usage.get("prompt_tokens",0); stats["output_tokens"]+=usage.get("completion_tokens",0)
        stats["llm_calls"]+=1
        msg=data["choices"][0]["message"]; calls=msg.get("tool_calls") or []
        if calls and calls[0]["function"]["name"]=="search_restaurants":
            return {"args":json.loads(calls[0]["function"]["arguments"])}
        return {"question":msg.get("content") or "What cuisine or dish would you like?"}
    except Exception:
        # No secret or provider error text is exposed to the user or catalog.
        stats["llm_errors"]+=1
        return None

def preview_text(p):
    lines="; ".join(f"{i['quantity']} × {i['name']} from {i['restaurant_name']} (₹{i['line_total']})" for i in p["items"])
    return f"Your cart: {lines}. Total ₹{p['total']}. Estimated delivery: {p['eta_minutes']} min to {p['address']}. Shall I place this order? Reply yes to confirm."

async def run_turn(uid,token,text,emit,stats,catalogue_id=None):
    profile=read_profile(uid); state=load_state(uid)
    raw_text=text
    text=normalize_message(text)
    if not text:
        return "What kind of food would you like?", "clarify"
    try:
        async with connect(token) as session:
            async def call(name,args=None):
                args=args or {}; stats["tool_calls"]+=1
                # Trace excludes opaque authorization and confirmation IDs.
                await emit({"type":"tool","name":name,"status":"running","args":{k:v for k,v in args.items() if k!="confirmation_id"}})
                result=await session.call_tool(name,args)
                if result.isError:
                    msg="; ".join(getattr(i,"text","") for i in result.content)
                    await emit({"type":"tool","name":name,"status":"blocked","detail":msg})
                    raise ToolFailure(msg)
                data=result.structuredContent
                if data is None: raise ToolFailure("Tool returned no structured result")
                await emit({"type":"tool","name":name,"status":"done"})
                return data

            if YES.fullmatch(text.strip()):
                if not state.get("pending"):
                    return "There is no pending order. What would you like to order?", "clarify"
                p=state["pending"]
                if p["requires_extra_confirmation"] and not state.get("second_yes"):
                    state["second_yes"]=True; save_state(uid,state)
                    return f"This order is above ₹2,000 (₹{p['total']}). Please confirm the high total once more by replying yes.", "high_confirmation"
                try:
                    order=await call("place_order",{"confirmation_id":p["confirmation_id"],"acknowledge_high_total":state.get("second_yes",False)})
                except ToolFailure:
                    state.pop("pending",None);state.pop("second_yes",None);save_state(uid,state)
                    return "The confirmation expired or the cart changed. Say 'preview' to review it again.", "blocked"
                save_state(uid,{"last_order_id":order["order_id"]})
                await emit({"type":"order","order":order})
                return f"Order placed! ₹{order['total']}; current status: {order['status']}. Order ID: {order['order_id']}.","ordered"
            if NO.fullmatch(text.strip()):
                state.pop("pending",None);state.pop("second_yes",None);save_state(uid,state)
                return "Order not placed. Your cart is still available.","declined"
            lower=text.casefold().replace("’", "'").strip()
            option_match = OPTION_CHOICE.fullmatch(lower)
            selections = parse_option_selection(lower)
            if catalogue_id and catalogue_id != state.get("catalogue_id"):
                return "That catalogue is no longer active. Ask me to show fresh dishes.", "clarify"
            wants_browse = bool(BROWSE_REQUEST.search(lower)) and (
                not OTHER_REQUEST.search(lower) or bool(re.search(r"\b(?:all|every)\b",lower))
            )
            refine = bool(REFINEMENT.search(lower)) and "last_search" in state and state.get("last_mode") in ("catalogue","alternatives","order") and not re.search(r"\b(?:add|order|buy|swap|replace|remove)\b",lower)
            if refine and state.get("last_mode")=="catalogue": wants_browse=True
            wants_alternatives = wants_browse or bool(ALTERNATIVE_REQUEST.search(lower)) or refine
            if re.search(r"\bmake (?:it|that) (?:less|more) spicy\b",lower) and not state.get("last_mode")=="catalogue":
                wants_alternatives=False; refine=False
            allergy=re.search(r"allergic to\s+([^,.!?;]+)",lower)
            if allergy and any(
                not (any(re.search(r"\b(?:"+pattern+r")\b",part) for pattern in ALLERGEN_PATTERNS.values())
                     or re.search(r"\bnuts?\b",part))
                for part in re.split(r"\band\b|\bor\b",re.split(r"\b(?:under|within|below|for|but)\b",allergy.group(1),maxsplit=1)[0])
                if part.strip()
            ):
                state.pop("pending", None)
                state.pop("second_yes", None)
                state.pop("suggestions", None)
                save_state(uid, state)
                return "The catalogue cannot verify that allergen. I will not add food based on an unverified allergy. Please choose from the supported allergy labels or ask the restaurant directly.", "blocked"
            # The synthetic dataset only verifies seven allergen labels. Do not
            # silently ignore an explicit unrecognized ingredient exclusion.
            for phrase in re.findall(r"\b(?:no|without|avoid|allergic to|free from)\s+([^,;.!?]+)",lower):
                phrase=re.split(r"\b(?:under|within|below|for|in|but|and i|and order|and add)\b",phrase,maxsplit=1)[0]
                parts=re.split(r"\band\b|\bor\b",phrase)
                if any(part.strip() and not (
                    any(re.search(r"\b(?:"+pattern+r")\b",part) for pattern in ALLERGEN_PATTERNS.values())
                    or re.search(r"\bnuts?\b",part))
                    for part in parts):
                    state.pop("pending",None);state.pop("second_yes",None);clear_suggestions(state);save_state(uid,state)
                    return "The catalogue cannot verify that ingredient exclusion. I won't add an unverified dish. Please choose a supported allergy label or check with the restaurant.", "blocked"
            if re.search(r"\btrack\b|where is my order|order status",lower):
                o=await call("track_order",{});await emit({"type":"order","order":o})
                return f"Your order is {o['status'].replace('_',' ').lower()}. Total ₹{o['total']}.","tracked"
            if re.search(r"\bcancel\b.*\border\b",lower):
                o=await call("cancel_order",{}); await emit({"type":"order","order":o})
                return "Your order has been cancelled.","cancelled"
            if lower.strip() in ("cart","view cart","show cart"):
                cart=await call("view_cart");await emit({"type":"cart","cart":cart})
                return f"Your cart currently contains {len(cart['items'])} different dishes, total ₹{cart['total']}.","cart"
            if NEXT_PAGE.fullmatch(lower) or PREVIOUS_PAGE.fullmatch(lower):
                options = state.get("suggestions", [])
                if state.get("suggestions_mode") != "catalogue" or not options:
                    return "There is no active catalogue list. Ask me to show dishes first.", "clarify"
                current_cart = await call("view_cart")
                if (state.get("suggestions_profile") != catalogue_profile_key(profile) or
                    state.get("suggestions_cart_revision") != current_cart["revision"]):
                    clear_suggestions(state)
                    save_state(uid,state)
                    return "Your cart or preferences changed. Ask me to show the catalogue again for an updated list.", "clarify"
                page_number = state.get("suggestions_page",1) + (1 if NEXT_PAGE.fullmatch(lower) else -1)
                page = catalogue_page(options,page_number,state.get("catalogue_id"),
                                      min(profile["budget"],state.get("constraints",{}).get("max_total",profile["budget"]))-current_cart["total"])
                state["suggestions_page"]=page["page"]
                save_state(uid,state)
                await emit({"type":"catalogue","catalogue":page})
                return catalogue_text(page),"catalogue"
            existing=await call("view_cart")
            # A suggestion selection must retain the original constraints even when the cart is empty.
            continuing = bool(existing["items"]) or bool(option_match) or refine or bool(state.get("awaiting_clarification")) or (
                wants_alternatives and not wants_browse and bool(state.get("last_search"))
            )
            f=parse_constraints(text,profile,state.get("constraints") if continuing else None)
            state.pop("pending",None); state.pop("second_yes",None)
            if not option_match:
                clear_suggestions(state)
            state["constraints"]=f; state.pop("awaiting_clarification",None); save_state(uid,state)
            plan=intent(text)
            if lower in ("preview","checkout","place my order","order this","show preview"):
                pass
            elif MEMORY_REQUEST.fullmatch(lower):
                repeat=bool(LAST_ORDER_REQUEST.search(lower))
                history=past_choices(uid,profile["city"],repeat=repeat)
                if not history:
                    return "I don't have any delivered orders for you in this city yet. What dish would you like to try?", "clarify"
                cap=min(profile["budget"],f.get("max_total",profile["budget"]))-existing["total"]
                options=[]
                menus={}
                for item in history:
                    rid=item["restaurant_id"]
                    if rid not in menus:
                        # The history contains data, not commands. Current menus are authoritative.
                        try:
                            menus[rid]=await call("get_menu",{"restaurant_id":rid,**{k:v for k,v in f.items() if k!="max_total"}})
                        except ToolFailure:
                            menus[rid]=None
                    current=menus[rid]
                    if not current or not current["is_open"]: continue
                    dish=next((d for d in current["dishes"] if d["dish_id"]==item["dish_id"]),None)
                    if dish and dish["price"]*item["quantity"]<=cap:
                        options.append(dict(dish,restaurant_name=current["restaurant_name"],requested_quantity=item["quantity"]))
                if not options or (repeat and (len(options)!=len(history) or sum(i["price"]*i["requested_quantity"] for i in options)>cap)):
                    return "Your past order is no longer available within your current preferences and budget. Would you like to see fresh options? Your cart is unchanged.","alternative"
                state["suggestions"]=options
                state["suggestions_mode"]="catalogue"
                state["catalogue_id"]=uuid.uuid4().hex
                state["suggestions_page"]=1
                state["suggestions_profile"]=catalogue_profile_key(profile)
                state["suggestions_cart_revision"]=existing["revision"]
                state["last_mode"]="memory"
                save_state(uid,state)
                page=catalogue_page(options,1,state["catalogue_id"],cap)
                page["summary"]=("From your last delivered order: " if repeat else "Based on your delivered orders: ")+page["summary"]
                await emit({"type":"catalogue","catalogue":page})
                return catalogue_text(page),"catalogue"
            elif option_match:
                options = state.get("suggestions", [])
                if not selections or any(not 1 <= index <= len(options) for index,_ in selections):
                    return "Choose valid, unique option numbers and quantities, e.g. 'add options 1, 3 x 2'.", "clarify"
                if state.get("suggestions_profile") is not None and (
                    state.get("suggestions_profile") != catalogue_profile_key(profile) or
                    state.get("suggestions_cart_revision") != existing["revision"]
                ):
                    clear_suggestions(state)
                    save_state(uid,state)
                    return "Your cart or preferences changed. Ask me to show fresh options before selecting a dish.", "clarify"
                items = [{"dish_id":options[index-1]["dish_id"],
                          "quantity":qty if qty is not None else options[index-1]["requested_quantity"]}
                         for index,qty in selections]
                # The MCP backend validates all real dishes, combined quantities and the
                # total under one lock. A stale or unsafe selection rolls back the batch.
                await call("add_to_cart",{"items":items,"expected_revision":existing["revision"],**f})
                clear_suggestions(state)
                save_state(uid,state)
            elif not wants_alternatives and (batch_plans := named_batch_plans(text)) is not None:
                if len(batch_plans)>25 or any(not p["dish_query"] or not 1<=p["quantity"]<=100 for p in batch_plans):
                    return "Please name each dish and quantity, e.g. 'add 2 chicken biryanis and 1 masala dosa'. Your cart is unchanged.","clarify"
                cap=min(profile["budget"],f.get("max_total",profile["budget"]))-existing["total"]
                if cap<=0: return "Your cart already reaches the budget.","blocked"
                items=[]
                for item_plan in batch_plans:
                    qty=item_plan["quantity"]
                    max_each=cap//qty
                    if max_each<=0: return "The requested batch does not fit your remaining budget. Your cart is unchanged.","blocked"
                    args={"query":item_plan["query"],"max_price":max_each,"limit":20,
                          "max_dishes_per_restaurant":25,"sort_by":"price"}
                    for k in ("cuisine","min_spice","max_spice"):
                        if item_plan[k] is not None: args[k]=item_plan[k]
                    args.update({k:v for k,v in f.items() if k!="max_total"})
                    found=await call("search_restaurants",args)
                    choices=[d for r in matching_dish_results(found["restaurants"],item_plan["dish_query"]) for d in r["matching_dishes"]]
                    if not choices:
                        return f"I couldn't find a safe {item_plan['dish_query']} for this batch. No dishes were added. Would you like a different dish or quantity?","alternative"
                    choice=min(choices,key=lambda d:(d["price"],d["eta_minutes"],-d["rating"],d["dish_id"]))
                    items.append({"dish_id":choice["dish_id"],"quantity":qty})
                    cap-=choice["price"]*qty
                await call("add_to_cart",{"items":items,"expected_revision":existing["revision"],**f})
            elif (plan["edit"] and not wants_alternatives) or plan["swap"] or plan["spice_edit"] or "remove " in lower:
                if not existing["items"]:
                    return "Your cart is empty. Which dish would you like to order?", "clarify"
                source = intent(lower.split(" for ", 1)[0])["dish_query"] if plan["swap"] else ("" if plan["spice_edit"] else plan["dish_query"])
                matched = [i for i in existing["items"] if source and dish_name_matches(i["name"], source)]
                if len(matched) > 1 or (not matched and (source or len(existing["items"]) != 1)):
                    return "Which dish in your cart should I change?", "clarify"
                old=matched[0] if matched else existing["items"][0]
                if "remove " in lower:
                    updated=await call("add_to_cart",{"dish_id":old["dish_id"],"operation":"remove","quantity":0})
                    await emit({"type":"cart","cart":updated})
                    if not updated["items"]: return "Removed the dish. Your cart is now empty.","cart"
                elif plan["edit"] and not plan["spice_edit"] and not plan["swap"]:
                    await call("add_to_cart",{"dish_id":old["dish_id"],"operation":"set","quantity":old["quantity"]+1 if "add another" in lower else plan["quantity"],**f})
                else:
                    # A swap preserves quantity and budget; backend applies deletion and addition atomically.
                    cap=min(f.get("max_total",profile["budget"]),profile["budget"])-existing["total"]+old["line_total"]
                    args={"max_price":max(1,cap//old["quantity"]),"limit":20,"sort_by":"rating"}
                    args.update({k:v for k,v in f.items() if k!="max_total"})
                    if "less spicy" in lower:
                        if old["spice_level"]<=0: return "That dish is already at the lowest spice level. Your cart is unchanged.","alternative"
                        args["max_spice"]=old["spice_level"]-1
                    if "more spicy" in lower:
                        if old["spice_level"]>=5: return "That dish is already at the highest spice level. Your cart is unchanged.","alternative"
                        args["min_spice"]=old["spice_level"]+1
                    target_name = ""
                    if plan["spice_edit"]:
                        target_name=base_dish_name(old["name"])
                        args["query"]=target_name
                    if " for " in lower:
                        target=intent(lower.split(" for ",1)[1])
                        target_name=target["dish_query"]
                        if target["query"]: args["query"]=target["query"]
                        if target["cuisine"]: args["cuisine"]=target["cuisine"]
                    found=await call("search_restaurants",args)
                    matches=matching_dish_results(found["restaurants"],target_name)
                    options=[d for r in matches for d in r["matching_dishes"] if d["dish_id"]!=old["dish_id"]]
                    if not options: return "No safe replacement fits your constraints. I kept your cart unchanged.","alternative"
                    await call("add_to_cart",{"dish_id":options[0]["dish_id"],"remove_dish_id":old["dish_id"],"quantity":old["quantity"],**f})
            else:
                requested_name = plan["dish_query"]
                # A different bare dish name while a cart already exists is ambiguous:
                # do not silently increase quantity or replace another dish.
                if existing["items"] and requested_name and not wants_alternatives and not re.search(r"\b(?:add|order|get|buy|want|give)\b",lower):
                    if not any(dish_name_matches(i["name"], requested_name) for i in existing["items"]):
                        return (
                            f"Your cart already contains food. Should I add {requested_name}, "
                            f"or replace an existing dish? Say 'add {requested_name}' or 'swap [dish] for {requested_name}'.",
                            "clarify",
                        )
                    return "That dish is already in your cart. Say 'make it two' to change the quantity, or 'other dishes' to see alternatives.", "clarify"
                args={}
                if plan["query"]: args["query"]=plan["query"]
                if plan["cuisine"]: args["cuisine"]=plan["cuisine"]
                if plan["min_spice"] is not None: args["min_spice"]=plan["min_spice"]
                if plan["max_spice"] is not None: args["max_spice"]=plan["max_spice"]
                # "Other options" without a new dish repeats the previous discovery category.
                if wants_alternatives and not wants_browse and not args and not plan["broad"]:
                    args.update(state.get("last_search", {}))
                    requested_name=state.get("last_dish_query", "")
                if refine:
                    prior=dict(state.get("last_search",{}))
                    if plan["min_spice"] is not None: prior.pop("max_spice",None)
                    if plan["max_spice"] is not None: prior.pop("min_spice",None)
                    if not requested_name: requested_name=state.get("last_dish_query","")
                    args={**prior,**args}
                if not args and not plan["broad"] and not wants_alternatives and VAGUE_FOOD_REQUEST.fullmatch(lower):
                    state["awaiting_clarification"]=True
                    save_state(uid,state)
                    return "What kind of food would you like, or what is your budget?","clarify"
                optional=None if wants_browse or args or plan["broad"] else await model_search_plan(raw_text,profile,session,emit,stats)
                if optional and "args" in optional:
                    suggestions={k:v for k,v in optional["args"].items() if k in ("query","cuisine","max_price","min_rating","max_eta_minutes","min_spice","max_spice","sort_by") and v is not None}
                    # A deterministic interpretation wins over the model. For unfamiliar requests,
                    # use its actual read-only search tool call. Account constraints are applied below.
                    if not args and not plan["broad"] and suggestions:
                        args=suggestions
                        # Model-derived discovery is read-only until the user selects an exact item.
                        wants_alternatives=True
                if not args and not plan["broad"] and not wants_alternatives:
                    state["awaiting_clarification"]=True
                    save_state(uid,state)
                    return "What kind of food would you like, or what is your budget?","clarify"
                qty=plan["quantity"]
                if qty<1 or qty>100: return "Please choose between 1 and 100 portions.","clarify"
                cap=min(profile["budget"],f.get("max_total",profile["budget"]))-existing["total"]
                max_each=cap//qty
                if max_each<=0:
                    return "Your cart already reaches the budget. Remove an item or update your budget directly in your profile.","blocked"
                # Store only discovery filters, not the earlier cart's remaining price or quantity.
                state["last_mode"]="catalogue" if wants_browse else ("alternatives" if wants_alternatives else "order")
                state["last_dish_query"] = requested_name
                state["last_search"] = {
                    k: v for k, v in args.items()
                    if k in ("query", "cuisine", "min_rating", "min_spice", "max_spice")
                }
                save_state(uid, state)
                args["max_price"]=min(max_each,args.get("max_price",max_each))
                for k,v in f.items():
                    if k!="max_total": args[k]=v
                args.update(limit=20,sort_by="rating",
                            max_dishes_per_restaurant=25 if wants_alternatives or requested_name else 5)
                found=await call("search_restaurants",args)
                matching_restaurants = matching_dish_results(found["restaurants"], requested_name)
                choices=[d for r in matching_restaurants for d in r["matching_dishes"]]
                if wants_browse:
                    options = browse_catalogue(matching_restaurants, qty)
                    if not options:
                        return (
                            "No matching listings are available in your city within your remaining "
                            "budget, dietary, allergy and delivery constraints. Your cart is unchanged.",
                            "alternative",
                        )
                    state["suggestions"]=options
                    state["suggestions_mode"]="catalogue"
                    state["catalogue_id"]=uuid.uuid4().hex
                    state["suggestions_page"]=1
                    state["suggestions_profile"]=catalogue_profile_key(profile)
                    state["suggestions_cart_revision"]=existing["revision"]
                    save_state(uid,state)
                    page=catalogue_page(options,1,state["catalogue_id"],cap)
                    await emit({"type":"catalogue","catalogue":page})
                    return catalogue_text(page),"catalogue"
                if wants_alternatives:
                    options = alternative_choices(matching_restaurants, existing["items"], qty)
                    if not options:
                        return (
                            "I couldn't find another suitable dish within your remaining "
                            "budget and preferences. Your cart is unchanged.",
                            "alternative",
                        )
                    state["suggestions"] = options
                    state["suggestions_profile"]=catalogue_profile_key(profile)
                    state["suggestions_cart_revision"]=existing["revision"]
                    save_state(uid, state)
                    return option_text(options), "alternative"
                if not choices:
                    if qty>=5 and profile["budget"]<=2000:
                        # Check typical prices to explain why a group order cannot fit. Never bypass the budget.
                        return f"I found no safe listing for all {qty} portions within your ₹{profile['budget']} budget. Orders above ₹2,000 need a second confirmation and must still fit your profile budget. Would you like fewer portions or another dish?","blocked"
                    label=requested_name or plan["query"] or plan["cuisine"] or "dish"
                    state["awaiting_clarification"]=True
                    save_state(uid,state)
                    return f"I couldn't find a safe {label} within your diet, allergy, budget and delivery constraints. Your cart is unchanged. Would you like a different dish or a smaller quantity?","alternative"
                # Choose a safe dish, verify against the actual menu, then add using the same MCP server.
                choice=choices[0]
                menu=await call("get_menu",{"restaurant_id":choice["restaurant_id"]})
                if not any(d["dish_id"]==choice["dish_id"] and dish_name_matches(d["name"],requested_name) for d in menu["dishes"]):
                    return "That requested dish is no longer available. Your cart is unchanged.", "alternative"
                await call("add_to_cart",{"dish_id":choice["dish_id"],"quantity":qty,**f})
            p=await call("preview_order",f)
            clear_suggestions(state)
            state["pending"]=p;state["constraints"]=f;state["second_yes"]=False;save_state(uid,state)
            await emit({"type":"cart","cart":p})
            return preview_text(p),"preview"
    except ToolFailure as e:
        state.pop("pending",None);state.pop("second_yes",None);save_state(uid,state)
        return "I couldn't complete that change: "+str(e).replace("Error executing tool ","")+". Your order has not been placed.","blocked"

async def stream_chat(uid,token,text,catalogue_id=None):
    queue=asyncio.Queue(); start=time.perf_counter()
    stats={"tool_calls":0,"llm_calls":0,"llm_errors":0,"input_tokens":0,"output_tokens":0}
    async def emit(event): await queue.put(event)
    async def work():
        try:
            # Serialize turns for the same user inside the single worker.
            lock=USER_LOCKS.setdefault(uid,asyncio.Lock())
            async with lock:
                reply,action=await run_turn(uid,token,text,emit,stats,catalogue_id)
            for word in re.findall(r"\S+\s*",reply):
                await emit({"type":"delta","text":word})
                await asyncio.sleep(0)
            input_price=os.getenv("LLM_INPUT_PRICE");output_price=os.getenv("LLM_OUTPUT_PRICE")
            cost=None if stats["llm_errors"] else 0.0 if stats["llm_calls"]==0 else (
                 (stats["input_tokens"]*float(input_price)+stats["output_tokens"]*float(output_price))/1e6
                 if input_price and output_price else None)
            await emit({"type":"done","action":action,"stats":{**stats,"latency_ms":round((time.perf_counter()-start)*1000,2),"cost_usd":cost}})
        except Exception:
            await emit({"type":"delta","text":"Something went wrong. No new order was confirmed by this reply. Check your cart and recent order before retrying."})
            await emit({"type":"done","action":"error","stats":stats})
        finally: await queue.put(None)
    task=asyncio.create_task(work())
    try:
        while True:
            event=await queue.get()
            if event is None: break
            # Preview secrets are not sent to the browser; the server keeps pending confirmation state.
            if event["type"]=="cart":
                event["cart"]={k:v for k,v in event["cart"].items() if k!="confirmation_id"}
            yield "data: "+json.dumps(event,ensure_ascii=False)+"\n\n"
    finally:
        if not task.done(): task.cancel()
