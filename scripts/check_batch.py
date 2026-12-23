"""Regression checks for atomic multi-dish ordering, using temporary SQLite."""
import asyncio
import json
import os
import tempfile
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def checks():
    from app.main import app
    from app.db import Session, Restaurant, Dish
    from sqlalchemy import select

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://twiggy.test", trust_env=False) as http:
            async def fresh(budget=5000, diet="nonveg", allergens=None):
                res = await http.post("/api/eval/token", json={
                    "city":"Hyderabad","budget":budget,"diet":diet,"allergens":allergens or []})
                res.raise_for_status()
                return {"Authorization":"Bearer "+res.json()["token"]}

            async def cart(headers):
                res=await http.get("/api/cart",headers=headers);res.raise_for_status()
                return res.json()

            async def say(headers,text,action,catalogue_id=None):
                body={"text":text}
                if catalogue_id: body["catalogue_id"]=catalogue_id
                res=await http.post("/api/chat",headers=headers,json=body);res.raise_for_status()
                events=[json.loads(l[6:]) for l in res.text.splitlines() if l.startswith("data: ")]
                assert events[-1]["action"]==action,(text,events)
                print("PASS:",text,"->",action)
                return events

            def page(events): return next(e["catalogue"] for e in events if e["type"]=="catalogue")

            a=await fresh()
            start=await cart(a)
            first=page(await say(a,"show all chicken dishes","catalogue"))
            cid=first["catalogue_id"]
            more=page(await say(a,"show more","catalogue",cid))
            assert cid==more["catalogue_id"]
            one,two=first["items"][0],more["items"][0]
            assert one["dish_id"]!=two["dish_id"]
            assert await cart(a)==start
            await say(a,f"add options {one['number']} x 2, {two['number']} x 3","preview",cid)
            updated=await cart(a)
            assert {i["dish_id"]:i["quantity"] for i in updated["items"]}=={one["dish_id"]:2,two["dish_id"]:3}
            assert updated["total"]==one["price"]*2+two["price"]*3 and updated["revision"]==start["revision"]+1
            assert (await http.get("/api/orders/unknown",headers=a)).status_code==404
            done=await say(a,"yes","ordered" if updated["total"]<=2000 else "high_confirmation")
            if updated["total"]>2000: done=await say(a,"yes","ordered")
            order=next(e["order"] for e in done if e["type"]=="order")
            assert order["total"]==updated["total"] and len(order["items"])==2
            assert not (await cart(a))["items"]

            b=await fresh()
            await say(b,"order 2 chicken biryanis and 1 masala dosa","preview")
            named=await cart(b)
            assert len(named["items"])==2
            assert any("chicken biryani" in i["name"].lower() and i["quantity"]==2 for i in named["items"])
            assert any("masala dosa" in i["name"].lower() and i["quantity"]==1 for i in named["items"])
            original=await cart(b)
            await say(b,"add 1 chicken biryani and 1 tandoori chicken","alternative")
            assert await cart(b)==original

            stale=await fresh()
            previous=page(await say(stale,"show all chicken dishes","catalogue"))
            latest=page(await say(stale,"show all dishes","catalogue"))
            assert previous["catalogue_id"]!=latest["catalogue_id"]
            await say(stale,"add options 1, 2","clarify",previous["catalogue_id"])
            assert not (await cart(stale))["items"]
            await say(stale,"add options 1, 9999","clarify",latest["catalogue_id"])
            assert not (await cart(stale))["items"]

            # Direct HTTP/MCP clients use the same atomic function.
            veg=await fresh(diet="veg",allergens=["peanut"])
            with Session() as db:
                dishes=list(db.scalars(select(Dish).join(Restaurant).where(
                    Restaurant.city=="Hyderabad",Restaurant.is_open.is_(True))))
                safe=next(d.id for d in dishes if d.veg_type=="veg" and "peanut" not in d.allergens
                          and "peanut" not in d.name.lower())
                peanut=next(d.id for d in dishes if d.veg_type=="veg" and "peanut" in d.allergens)
                chicken=next(d.id for d in dishes if d.veg_type=="nonveg")
                closed=db.scalar(select(Dish.id).join(Restaurant).where(Restaurant.city=="Hyderabad",Restaurant.is_open.is_(False)))
                high=next(d.id for d in dishes if d.price>=210 and d.veg_type=="veg")
            base=await cart(veg)
            async with httpx.AsyncClient(transport=transport,base_url="http://twiggy.test",headers=veg,trust_env=False) as mhttp:
                async with streamable_http_client("http://twiggy.test/mcp",http_client=mhttp) as (r,w,_):
                    async with ClientSession(r,w) as m:
                        await m.initialize()
                        assert len((await m.list_tools()).tools)==8
                        for bad in [peanut,chicken,closed,"not-a-real-dish"]:
                            if not bad: continue
                            res=await m.call_tool("add_to_cart",{"items":[{"dish_id":safe,"quantity":1},{"dish_id":bad,"quantity":1}]})
                            assert res.isError and await cart(veg)==base
                        res=await m.call_tool("add_to_cart",{"items":[{"dish_id":safe,"quantity":1},{"dish_id":safe,"quantity":100}]})
                        assert res.isError and await cart(veg)==base
                        res=await m.call_tool("add_to_cart",{"items":[{"dish_id":safe,"quantity":1}],"max_total":1})
                        assert res.isError and await cart(veg)==base
                        res=await m.call_tool("add_to_cart",{"items":[{"dish_id":safe,"quantity":1}],"expected_revision":base["revision"]+1})
                        assert res.isError and await cart(veg)==base
                        res=await m.call_tool("add_to_cart",{"dish_id":safe,"quantity":1})
                        assert not res.isError
                        assert (await cart(veg))["items"][0]["quantity"]==1
            print("PASS: MCP batch rollback for allergens, diet, closed restaurant, unknown dish, total, quantity, revision; legacy input still works")

            c=await fresh(budget=5000)
            res=await http.post("/api/cart",headers=c,json={"items":[{"dish_id":high,"quantity":10},{"dish_id":one["dish_id"],"quantity":1}]})
            res.raise_for_status()
            assert res.json()["total"]>2000
            await say(c,"preview","preview")
            await say(c,"yes","high_confirmation")
            assert (await cart(c))["items"]
            await say(c,"yes","ordered")
            assert not (await cart(c))["items"]
            print("PASS: Combined high-value cart requires two confirmations")

            low=await fresh(budget=500)
            before=await cart(low)
            res=await http.post("/api/cart",headers=low,json={"items":[{"dish_id":high,"quantity":1},{"dish_id":one["dish_id"],"quantity":10}]})
            assert res.status_code==409 and await cart(low)==before
            print("PASS: REST batch budget rejection is atomic")
    print("All multi-dish checks passed.")


if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="twiggy-batch-") as folder:
        os.environ.update(DATABASE_URL="sqlite:///"+str(Path(folder,"test.db").resolve()).replace("\\","/"),
                          LLM_API_KEY="",LLM_MODEL="",MCP_REMOTE_URL="")
        try: asyncio.run(checks())
        finally:
            from app.db import engine
            engine.dispose()
