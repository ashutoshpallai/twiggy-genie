"""Regression check for simulated GPS, ETA, private SSE and checkout snapshots."""
import asyncio
import json
import os
import tempfile
import time

# Protect the user's Neon/dev data. All writes go into a disposable SQLite database.
with_temp = tempfile.TemporaryDirectory(prefix="twiggy-delivery-")
os.environ["DATABASE_URL"] = "sqlite:///" + with_temp.name + "/delivery.db"
os.environ["LLM_API_KEY"] = ""

import httpx
from app.main import app
from app.db import Session, Order, DeliverySnapshot, engine


async def check():
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
            profile = {"city":"Hyderabad","diet":"veg","budget":5000,"allergens":[],
                       "lat":17.385,"lng":78.4867}
            async def user():
                response = await http.post("/api/eval/token",json=profile)
                assert response.status_code==200,response.text
                return {"Authorization":"Bearer "+response.json()["token"]}
            a,b = await user(),await user()
            async def get(path):
                r=await http.get(path,headers=a)
                assert r.status_code==200,r.text
                return r.json()
            async def post(path,body):
                r=await http.post(path,headers=a,json=body)
                assert r.status_code==200,r.text
                return r.json()

            assert (await http.get("/api/orders/latest/delivery",headers=a)).status_code==404
            found=await get("/api/restaurants?limit=5&max_price=300")
            choices=[r["matching_dishes"][0] for r in found["restaurants"] if r["matching_dishes"]][:2]
            assert len(choices)==2 and choices[0]["restaurant_id"]!=choices[1]["restaurant_id"]
            async def place():
                await post("/api/cart",{"items":[{"dish_id":d["dish_id"],"quantity":1} for d in choices]})
                p=await post("/api/orders/preview",{})
                return await post("/api/orders",{"confirmation_id":p["confirmation_id"]})
            order=await place()
            oid=order["order_id"]
            path=f"/api/orders/{oid}/delivery"
            initial=await get(path)
            assert initial["status"]=="PLACED",initial
            d=initial["delivery"]
            assert d["mode"]=="simulated" and d["demo_remaining_seconds"]>0
            assert d["route_available"] and len(d["riders"])==2
            for rider in d["riders"]: assert rider["position"]==rider["origin"]
            assert (await http.get(path)).status_code==401
            assert (await http.get(path,headers=b)).status_code==404
            assert (await http.get(f"/api/orders/{oid}/events",headers=b)).status_code==404
            assert (await http.get("/api/orders/latest/delivery",headers=b)).status_code==404

            destination=d["destination"]
            edited={**profile,"lat":17.45,"lng":78.50}
            assert (await http.put("/api/profile",headers=a,json=edited)).status_code==200
            assert (await get(path))["delivery"]["destination"]==destination
            print("PASS: checkout coordinates retained; two private rider routes.")

            def age(seconds):
                with Session.begin() as db: db.get(Order,oid).placed_at=time.time()-seconds

            age(47)
            early=await get(path)
            age(55)
            late=await get(path)
            assert early["status"]==late["status"]=="OUT_FOR_DELIVERY"
            for r0,r1 in zip(early["delivery"]["riders"],late["delivery"]["riders"]):
                assert r0["position"]!=r1["position"]
                assert r0["distance_remaining_km"]>=r1["distance_remaining_km"]
            assert early["delivery"]["estimated_minutes_remaining"]>=late["delivery"]["estimated_minutes_remaining"]
            assert early["delivery"]["demo_remaining_seconds"]>late["delivery"]["demo_remaining_seconds"]
            assert (await get("/api/orders/latest/delivery"))["order_id"]==oid
            print("PASS: moving rider positions, decreasing distance and countdown.")

            # Real SSE response with successive frames at one-second intervals.
            age(57)
            stream=await http.get(f"/api/orders/{oid}/events",headers=a)
            assert stream.status_code==200 and "text/event-stream" in stream.headers["content-type"]
            frames=[json.loads(line[6:]) for line in stream.text.splitlines() if line.startswith("data: ")]
            assert len(frames)>=2 and frames[-1]["status"]=="DELIVERED",frames
            assert frames[0]["delivery"]["progress"]<frames[-1]["delivery"]["progress"]==1
            final=frames[-1]["delivery"]
            assert final["demo_remaining_seconds"]==final["estimated_minutes_remaining"]==0
            assert all(r["position"]==destination for r in final["riders"])
            print("PASS: SSE sends moving coordinates and stops at delivered.")

            cancelled=await place()
            cid=cancelled["order_id"]
            assert (await post(f"/api/orders/{cid}/cancel",{}))["status"]=="CANCELLED"
            stopped=await get(f"/api/orders/{cid}/delivery")
            assert stopped["delivery"]["demo_remaining_seconds"] is None
            assert not stopped["delivery"]["route_available"] and not stopped["delivery"]["riders"]
            stream=await http.get(f"/api/orders/{cid}/events",headers=a)
            assert len([l for l in stream.text.splitlines() if l.startswith("data: ")])==1
            print("PASS: cancellation stops tracking.")

            # Legacy orders have no fabricated route; existing data remains readable.
            with Session.begin() as db: db.delete(db.get(DeliverySnapshot,oid))
            legacy=await get(path)
            assert not legacy["delivery"]["route_available"]
            assert legacy["status"]=="DELIVERED"
            print("PASS: older orders remain readable without fake GPS history.")
            print("All delivery tracking checks passed.")


if __name__=="__main__":
    try: asyncio.run(check())
    finally:
        engine.dispose()
        with_temp.cleanup()
