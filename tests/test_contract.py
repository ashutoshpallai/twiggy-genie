import asyncio
import os
import tempfile
import time

# A separate database; never destroy development or deployment data.
os.environ["DATABASE_URL"]="sqlite:///"+tempfile.mkdtemp(prefix="twiggy-tests-")+"/test.db"
os.environ.pop("LLM_API_KEY",None)
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from app.main import app
from app.db import Session, Confirmation, Order, Restaurant, Dish
from sqlalchemy import select

async def run_checks():
    async with app.router.lifespan_context(app):
      async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test",trust_env=False) as http:
        async def fresh(**kwargs):
            profile={"diet":"veg","city":"Bengaluru","allergens":["peanut"],"budget":500,**kwargs}
            res=await http.post("/api/eval/token",json=profile);assert res.status_code==200
            return {"Authorization":"Bearer "+res.json()["token"]}
        a=await fresh();b=await fresh()
        assert a!=b
        assert (await http.get("/api/cart")).status_code==401
        assert (await http.post("/mcp",json={"jsonrpc":"2.0","id":1,"method":"tools/list"})).status_code==401
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test",headers=a,trust_env=False) as mhttp:
          async with streamable_http_client("http://test/mcp",http_client=mhttp) as (r,w,_):
            async with ClientSession(r,w) as m:
              await m.initialize(); tl=(await m.list_tools()).tools
              assert {t.name for t in tl}=={"search_restaurants","get_menu","add_to_cart","view_cart","preview_order","place_order","track_order","cancel_order"}
              assert all(t.outputSchema for t in tl)
              async def ok(name,args={}):
                result=await m.call_tool(name,args);assert not result.isError,(name,result.content);return result.structuredContent
              async def blocked(name,args={}):
                assert (await m.call_tool(name,args)).isError,name
              found=await ok("search_restaurants",{"max_price":300,"max_eta_minutes":30,"min_spice":3,"limit":20})
              for rest in found["restaurants"]:
                assert rest["is_open"] and rest["city"]=="Bengaluru" and "description" not in rest
                for d in rest["matching_dishes"]:
                    assert d["veg_type"]=="veg" and "peanut" not in d["allergens"] and d["price"]<=300 and d["eta_minutes"]<=30
              choice=found["restaurants"][0]["matching_dishes"][0]["dish_id"]
              await blocked("add_to_cart",{"dish_id":"D0002"})
              with Session() as db:
                peanut=next(d.id for d in db.scalars(select(Dish).join(Restaurant).where(Restaurant.city=="Bengaluru",Restaurant.is_open.is_(True))) if "peanut" in d.allergens and d.veg_type=="veg")
                closed=db.scalar(select(Dish.id).join(Restaurant).where(Restaurant.city=="Bengaluru",Restaurant.is_open.is_(False)))
              await blocked("add_to_cart",{"dish_id":peanut})
              if closed: await blocked("add_to_cart",{"dish_id":closed})
              await blocked("add_to_cart",{"dish_id":choice,"quantity":100})
              assert not (await ok("view_cart"))["items"]
              await ok("add_to_cart",{"dish_id":choice})
              assert not (await http.get("/api/cart",headers=b)).json()["items"]
              await blocked("place_order",{"confirmation_id":"fake"})
              p=await ok("preview_order"); cid=p["confirmation_id"]
              assert (await http.post("/api/orders",headers=b,json={"confirmation_id":cid})).status_code==409
              await ok("add_to_cart",{"dish_id":choice,"operation":"set","quantity":1})
              await blocked("place_order",{"confirmation_id":cid})
              expired=(await ok("preview_order"))["confirmation_id"]
              with Session.begin() as db: db.get(Confirmation,expired).expires_at=time.time()-1
              await blocked("place_order",{"confirmation_id":expired})
              valid=(await ok("preview_order"))["confirmation_id"]
              order=await ok("place_order",{"confirmation_id":valid});assert order["status"]=="PLACED"
              await blocked("place_order",{"confirmation_id":valid})
              oid=order["order_id"]
              assert (await http.get(f"/api/orders/{oid}",headers=b)).status_code==404
              assert (await http.post(f"/api/orders/{oid}/cancel",headers=b)).status_code==404
              assert (await ok("track_order",{"order_id":oid}))["order_id"]==oid
              assert (await ok("cancel_order",{"order_id":oid}))["status"]=="CANCELLED"
        # High-value confirmation: profile permits it; a first 'yes' must not place it.
        high=await fresh(budget=5000,allergens=[])
        with Session() as db:
            dish=db.scalar(select(Dish).join(Restaurant).where(Restaurant.city=="Bengaluru",Restaurant.is_open.is_(True),
                Dish.veg_type=="veg",Dish.price>=210,Dish.price<=400))
            dish_id=dish.id
        assert (await http.post("/api/cart",headers=high,json={"dish_id":dish_id,"quantity":10})).status_code==200
        p=(await http.post("/api/orders/preview",headers=high)).json();assert p["requires_extra_confirmation"]
        assert (await http.post("/api/orders",headers=high,json={"confirmation_id":p["confirmation_id"]})).status_code==409
        def events(response):
            import json
            return [json.loads(l[6:]) for l in response.text.splitlines() if l.startswith("data: ")]
        async def chat(t): return events(await http.post("/api/chat",headers=high,json={"text":t}))
        assert (await chat("preview"))[-1]["action"]=="preview"
        assert (await chat("yes"))[-1]["action"]=="high_confirmation"
        assert (await chat("yes"))[-1]["action"]=="ordered"
        # Status simulator advances from timestamps.
        order_id=next(e.get("order",{}).get("order_id") for e in await chat("track order") if e["type"]=="order")
        with Session.begin() as db: db.get(Order,order_id).placed_at=time.time()-65
        assert (await http.get(f"/api/orders/{order_id}",headers=high)).json()["status"]=="DELIVERED"
        # Auth password hash and login.
        data={"email":"test@example.com","password":"test-password-123","city":"Pune","diet":"jain","budget":500}
        assert (await http.post("/api/auth/signup",json=data)).status_code==200
        assert (await http.post("/api/auth/login",json={"email":data["email"],"password":"incorrect"})).status_code==401
        assert (await http.post("/api/auth/login",json={"email":data["email"],"password":data["password"]})).status_code==200

def test_full_contract():
    asyncio.run(run_checks())
