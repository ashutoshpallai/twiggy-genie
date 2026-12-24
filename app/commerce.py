"""Rules that apply equally to HTTP, MCP and Genie. No LLM can bypass this layer."""
import hashlib
import json
import math
import secrets
import time
import uuid
from contextlib import contextmanager

from sqlalchemy import select
from app.auth import AppError
from app.db import Session, User, Restaurant, Dish, CartItem, Confirmation, Order, DeliverySnapshot, local_write_lock
from app.schemas import (DishOut, RestaurantOut, SearchOut, MenuOut, CartLine, CartOut, PreviewOut, OrderOut,
                         normalize_allergens)

# SQLite is the single-worker local development database. PostgreSQL uses row locks.
CONFIRM_TTL = 300
STAGE_SECONDS = 15
STATUSES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]

@contextmanager
def locked_user(uid):
    with local_write_lock, Session.begin() as db:
        user = db.scalar(select(User).where(User.id == uid).with_for_update())
        if not user:
            raise AppError("Unknown user",401)
        yield db,user

def distance_km(a,b,c,d):
    x,y = math.radians(c-a), math.radians(d-b)
    h = math.sin(x/2)**2 + math.cos(math.radians(a))*math.cos(math.radians(c))*math.sin(y/2)**2
    return 6371*2*math.asin(min(1, math.sqrt(h)))

def eta(user, restaurant, dish):
    # Straight-line distance x 1.25 approximates road length; 30 km/h, min 3 min.
    travel = max(3, math.ceil(distance_km(user.lat,user.lng,restaurant.lat,restaurant.lng)*1.25*2))
    return dish.prep_minutes + travel

def diet_ok(dish, diet):
    return (diet == "nonveg" or
            diet == "veg" and dish.veg_type == "veg" or
            diet == "eggetarian" and dish.veg_type in ("veg","egg") or
            diet == "jain" and dish.veg_type == "veg" and dish.jain_friendly)

def check_dish(user, d, r, diet=None, exclude_allergens=None, max_eta_minutes=None):
    if r.city != user.city:
        return "Restaurant is outside your city"
    if not r.is_open:
        return "Restaurant is closed"
    if not diet_ok(d, user.diet) or diet and not diet_ok(d,diet):
        return "Dish violates your dietary preference"
    blocked = set(user.allergens) | set(normalize_allergens(exclude_allergens or []))
    # Data is authoritative, but obvious ingredient names are also conservatively checked.
    ingredients = set(d.allergens)
    name = d.name.lower()
    if any(x in name for x in ("prawn","shrimp","crab","lobster")): ingredients.add("shellfish")
    if any(x in name for x in ("peanut","groundnut")): ingredients.add("peanut")
    if "egg" in name: ingredients.add("egg")
    if any(x in name for x in ("paneer","cheese","rasmalai","custard","butter","lassi")): ingredients.add("dairy")
    overlap = ingredients & blocked
    if overlap:
        return "Dish contains blocked allergen(s): " + ", ".join(sorted(overlap))
    if max_eta_minutes is not None and eta(user,r,d) > max_eta_minutes:
        return "Dish exceeds requested ETA"
    return None

def dish_out(u,d,r):
    return DishOut(dish_id=d.id,id=d.id,restaurant_id=r.id,name=d.name,veg_type=d.veg_type,
        jain_friendly=d.jain_friendly,spice_level=d.spice_level,allergens=d.allergens,price=d.price,
        prep_minutes=d.prep_minutes,rating=d.rating,eta_minutes=eta(u,r,d))

def matching_query(query, dish, rest):
    if not query: return True
    q = query.casefold().strip()
    text = f"{dish.name} {rest.name} {rest.cuisine}".casefold()
    return all(word in text for word in q.split())

def search(uid, query="", cuisine=None, city=None, diet=None, veg_only=False, max_price=None, min_rating=None,
           max_eta_minutes=None, min_spice=None, max_spice=None, exclude_allergens=None, limit=10,
           sort_by="rating", max_dishes_per_restaurant=5):
    with Session() as db:
        u = db.get(User,uid)
        if city and city.casefold() != u.city.casefold():
            return SearchOut(restaurants=[],count=0)
        restaurants = db.scalars(select(Restaurant).where(Restaurant.city == u.city,Restaurant.is_open.is_(True))).all()
        available=[]
        for r in restaurants:
            if cuisine and cuisine.casefold() not in r.cuisine.casefold(): continue
            if min_rating is not None and r.rating < min_rating: continue
            dishes=[]
            for d in db.scalars(select(Dish).where(Dish.restaurant_id==r.id)):
                if check_dish(u,d,r,"veg" if veg_only else diet,exclude_allergens,max_eta_minutes): continue
                if diet and not diet_ok(d,diet): continue
                if d.price > min(u.budget, max_price if max_price is not None else u.budget): continue
                if min_spice is not None and d.spice_level < min_spice: continue
                if max_spice is not None and d.spice_level > max_spice: continue
                if not matching_query(query,d,r): continue
                dishes.append(dish_out(u,d,r))
            if not dishes: continue
            keys = {"price": lambda d:(d.price,-d.rating), "eta": lambda d:(d.eta_minutes,-d.rating),
                    "rating": lambda d:(-d.rating,d.price)}
            dishes.sort(key=keys.get(sort_by,keys["rating"]))
            available.append(RestaurantOut(restaurant_id=r.id,id=r.id,name=r.name,city=r.city,cuisine=r.cuisine,
                rating=r.rating,is_open=r.is_open,open_hours=r.open_hours,price_band=r.price_band,
                delivery_eta_minutes=min(d.eta_minutes for d in dishes),matching_dishes=dishes[:max(1,min(max_dishes_per_restaurant,25))]))
        keys = {"price":lambda r:min(d.price for d in r.matching_dishes),"eta":lambda r:r.delivery_eta_minutes,
                "rating":lambda r:(-r.rating,r.delivery_eta_minutes)}
        available.sort(key=keys.get(sort_by,keys["rating"]))
        return SearchOut(restaurants=available[:max(1,min(limit,20))],count=len(available))

def menu(uid, restaurant_id, diet=None, max_price=None, exclude_allergens=None, max_eta_minutes=None,
         query="", min_spice=None,max_spice=None):
    with Session() as db:
        u,r = db.get(User,uid),db.get(Restaurant,restaurant_id)
        if not r or r.city != u.city:
            raise AppError("Restaurant not found in your city",404)
        dishes=[]
        for d in db.scalars(select(Dish).where(Dish.restaurant_id==r.id)):
            if check_dish(u,d,r,diet,exclude_allergens,max_eta_minutes): continue
            if max_price is not None and d.price>max_price: continue
            if not matching_query(query,d,r): continue
            if min_spice is not None and d.spice_level<min_spice: continue
            if max_spice is not None and d.spice_level>max_spice: continue
            dishes.append(dish_out(u,d,r))
        return MenuOut(restaurant_id=r.id,restaurant_name=r.name,is_open=r.is_open,dishes=dishes)

def build_cart(db,u):
    items=[]
    for ci,d,r in db.execute(select(CartItem,Dish,Restaurant).join(Dish,CartItem.dish_id==Dish.id)
            .join(Restaurant,Dish.restaurant_id==Restaurant.id).where(CartItem.user_id==u.id).order_by(Dish.id)):
        items.append(CartLine(**dish_out(u,d,r).model_dump(),quantity=ci.quantity,line_total=ci.quantity*d.price,
                              restaurant_name=r.name))
    return CartOut(items=items,total=sum(i.line_total for i in items),budget=u.budget,
                   eta_minutes=max((i.eta_minutes for i in items),default=0),revision=u.cart_revision)

def view(uid):
    with Session() as db: return build_cart(db,db.get(User,uid))

def validate_cart(db,u,cart,max_total=None,diet=None,exclude_allergens=None,max_eta_minutes=None):
    cap = min(u.budget,max_total if max_total is not None else u.budget)
    if cart.total>cap: raise AppError(f"Cart total ₹{cart.total} exceeds budget ₹{cap}",409)
    for line in cart.items:
        d,r = db.get(Dish,line.dish_id), db.get(Restaurant,line.restaurant_id)
        problem = check_dish(u,d,r,diet,exclude_allergens,max_eta_minutes)
        if problem: raise AppError(problem,409)

def add(uid,dish_id,quantity=1,operation="add",remove_dish_id=None,max_total=None,
        diet=None,exclude_allergens=None,max_eta_minutes=None):
    if not 0 <= quantity <= 100 or operation not in ("add","set","remove"):
        raise AppError("Invalid quantity or operation")
    if operation=="add" and quantity==0: raise AppError("Add requires a positive quantity")
    with locked_user(uid) as (db,u):
        if remove_dish_id:
            old=db.get(CartItem,(uid,remove_dish_id))
            if old: db.delete(old)
            db.flush()
        row=db.get(CartItem,(uid,dish_id))
        if operation=="remove" or (operation=="set" and quantity==0):
            if row: db.delete(row)
        else:
            d=db.get(Dish,dish_id)
            if not d: raise AppError("Unknown dish ID",404)
            r=db.get(Restaurant,d.restaurant_id)
            problem=check_dish(u,d,r,diet,exclude_allergens,max_eta_minutes)
            if problem: raise AppError(problem,409)
            new_quantity=quantity+(row.quantity if row and operation=="add" else 0)
            if new_quantity>100: raise AppError("Quantity exceeds limit")
            if row: row.quantity=new_quantity
            else: db.add(CartItem(user_id=uid,dish_id=dish_id,quantity=new_quantity))
        db.flush()
        u.cart_revision+=1
        cart=build_cart(db,u)
        # Removal must work even if a profile change made remaining items invalid.
        if operation!="remove" and not (operation=="set" and quantity==0):
            validate_cart(db,u,cart,max_total,diet,exclude_allergens,max_eta_minutes)
        return cart

def add_many(uid, items, max_total=None, diet=None, exclude_allergens=None,
             max_eta_minutes=None, expected_revision=None):
    """All-or-nothing addition, under the same per-user transaction as checkout."""
    if not 1 <= len(items) <= 25:
        raise AppError("Choose between 1 and 25 dishes per batch")
    requested = {}
    for item in items:
        dish_id, quantity = item.dish_id, item.quantity
        if not 1 <= quantity <= 100:
            raise AppError("Quantity must be between 1 and 100")
        requested[dish_id] = requested.get(dish_id, 0) + quantity
    with locked_user(uid) as (db,u):
        if expected_revision is not None and u.cart_revision != expected_revision:
            raise AppError("Cart or profile changed; search again",409)
        for dish_id, quantity in requested.items():
            d = db.get(Dish,dish_id)
            if not d: raise AppError("Unknown dish ID",404)
            r = db.get(Restaurant,d.restaurant_id)
            problem = check_dish(u,d,r,diet,exclude_allergens,max_eta_minutes)
            if problem: raise AppError(problem,409)
            row = db.get(CartItem,(uid,dish_id))
            new_quantity = quantity + (row.quantity if row else 0)
            if new_quantity > 100: raise AppError("Quantity exceeds limit")
            if row: row.quantity = new_quantity
            else: db.add(CartItem(user_id=uid,dish_id=dish_id,quantity=new_quantity))
        db.flush()
        u.cart_revision += 1
        cart = build_cart(db,u)
        # If any validation fails, Session.begin rolls back every change.
        validate_cart(db,u,cart,max_total,diet,exclude_allergens,max_eta_minutes)
        return cart

def fingerprint(cart,u):
    payload={"items":[(i.dish_id,i.quantity,i.price) for i in cart.items],"total":cart.total,
             "diet":u.diet,"allergens":sorted(u.allergens),"address":u.address,"city":u.city,
             "coordinates":[u.lat,u.lng],"budget":u.budget}
    return hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()

def preview(uid,max_total=None,diet=None,exclude_allergens=None,max_eta_minutes=None):
    with locked_user(uid) as (db,u):
        cart=build_cart(db,u)
        if not cart.items: raise AppError("Cart is empty",409)
        validate_cart(db,u,cart,max_total,diet,exclude_allergens,max_eta_minutes)
        key=secrets.token_urlsafe(32)
        db.add(Confirmation(id=key,user_id=uid,cart_revision=u.cart_revision,fingerprint=fingerprint(cart,u),
                            expires_at=time.time()+CONFIRM_TTL,used=False))
        return PreviewOut(**cart.model_dump(),confirmation_id=key,expires_in_seconds=CONFIRM_TTL,
            requires_extra_confirmation=cart.total>2000,address=u.address,city=u.city)

def status(o, now=None):
    if o.cancelled_at is not None: return "CANCELLED"
    # Simulation runs from persisted timestamps, including after process restarts.
    age=max(0,(time.time() if now is None else now)-o.placed_at)
    return STATUSES[min(4,int(age//STAGE_SECONDS))]

def order_out(o, now=None):
    s=status(o, now)
    return OrderOut(order_id=o.id,status=s,items=o.items,total=o.total,eta_minutes=o.eta_minutes,
                    address=o.address,city=o.city,placed_at=o.placed_at,
                    timeline=["PLACED","CANCELLED"] if s=="CANCELLED" else STATUSES[:STATUSES.index(s)+1])

def place(uid,confirmation_id,acknowledge_high_total=False):
    with locked_user(uid) as (db,u):
        c=db.get(Confirmation,confirmation_id)
        if not c or c.user_id!=uid or c.used or c.expires_at<=time.time():
            raise AppError("Invalid, expired or used confirmation ID",409)
        cart=build_cart(db,u)
        if not cart.items or c.cart_revision!=u.cart_revision or c.fingerprint!=fingerprint(cart,u):
            raise AppError("Cart or profile changed; preview again",409)
        validate_cart(db,u,cart)
        if cart.total>2000 and not acknowledge_high_total:
            raise AppError("Order exceeds ₹2,000; ask for extra explicit confirmation",409)
        c.used=True
        o=Order(id=str(uuid.uuid4()),user_id=uid,confirmation_id=c.id,
                items=[i.model_dump() for i in cart.items],total=cart.total,address=u.address,
                city=u.city,eta_minutes=cart.eta_minutes,placed_at=time.time())
        db.add(o)
        db.flush()
        # Capture the exact delivery destination at checkout, not the mutable profile.
        pickups = []
        for restaurant_id in dict.fromkeys(i.restaurant_id for i in cart.items):
            restaurant = db.get(Restaurant, restaurant_id)
            pickups.append({"restaurant_id": restaurant.id, "name": restaurant.name,
                            "lat": restaurant.lat, "lng": restaurant.lng,
                            "travel_minutes": max(3, math.ceil(distance_km(u.lat,u.lng,restaurant.lat,restaurant.lng)*1.25*2))})
        db.add(DeliverySnapshot(order_id=o.id, destination={"lat":u.lat,"lng":u.lng}, pickups=pickups))
        for row in db.scalars(select(CartItem).where(CartItem.user_id==uid)): db.delete(row)
        u.cart_revision+=1
        db.flush()
        return order_out(o)

def get_order(db,uid,order_id=None):
    query=select(Order).where(Order.user_id==uid)
    if order_id: query=query.where(Order.id==order_id)
    else: query=query.order_by(Order.placed_at.desc()).limit(1)
    o=db.scalar(query)
    if not o: raise AppError("Order not found",404)
    return o

def track(uid,order_id=None):
    with Session() as db: return order_out(get_order(db,uid,order_id))

def cancel(uid,order_id=None):
    with locked_user(uid) as (db,u):
        o=get_order(db,uid,order_id)
        if status(o) not in ("PLACED","ACCEPTED"):
            raise AppError("Order can no longer be cancelled",409)
        o.cancelled_at=time.time()
        return order_out(o)
