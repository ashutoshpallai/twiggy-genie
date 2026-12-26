"""Conversation, Hinglish and preference-memory regression checks."""
import asyncio
import json
import os
import tempfile
import time
from pathlib import Path
import httpx

async def checks():
    from app.main import app
    from app.db import Session, Order
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://twiggy.test",trust_env=False) as http:
            async def fresh(diet="nonveg",budget=5000,allergens=None):
                res=await http.post("/api/eval/token",json={"city":"Hyderabad","diet":diet,"budget":budget,"allergens":allergens or []})
                res.raise_for_status()
                return {"Authorization":"Bearer "+res.json()["token"]}
            async def cart(h):
                r=await http.get("/api/cart",headers=h);r.raise_for_status();return r.json()
            async def say(h,text,expected):
                r=await http.post("/api/chat",headers=h,json={"text":text});r.raise_for_status()
                ev=[json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]
                assert ev[-1]["action"]==expected,(text,ev[-1],"".join(e.get("text","") for e in ev))
                print("PASS:",text,"->",expected)
                return ev
            def page(e):return next(x["catalogue"] for x in e if x["type"]=="catalogue")
            h=await fresh()
            first=page(await say(h,"saare chicken dishes dikhao","catalogue"))
            filtered=page(await say(h,"300 ke andar","catalogue"))
            assert 0<filtered["total"]<=first["total"]
            assert all("chicken" in i["name"].lower() and i["price"]<=300 for i in filtered["items"])
            timed=page(await say(h,"30 minute mein","catalogue"))
            assert all(i["price"]<=300 and i["eta_minutes"]<=30 for i in timed["items"])
            assert not (await cart(h))["items"]
            await say(h,"show all dishes","catalogue")
            all_filtered=page(await say(h,"under 300","catalogue"))
            assert all(i["price"]<=300 for i in all_filtered["items"])
            # New chat separates independent budgets/constraints.
            await http.post("/api/chat/reset",headers=h)
            await say(h,"mujhe do chicken biryani aur ek masala dosa chahiye","preview")
            added=await cart(h)
            assert len(added["items"])==2
            assert any("chicken biryani" in i["name"].lower() and i["quantity"]==2 for i in added["items"])
            await say(h,"make chicken biryani three","preview")
            assert any("chicken biryani" in i["name"].lower() and i["quantity"]==3 for i in (await cart(h))["items"])
            await say(h,"make it two","clarify")
            await say(h,"yes","clarify")
            await say(h,"preview","preview")
            await say(h,"order mat karna","declined")
            assert (await cart(h))["items"]
            await say(h,"yes","clarify")
            await say(h,"preview","preview")
            placed=await say(h,"haan order kar do","ordered")
            order=next(x["order"] for x in placed if x["type"]=="order")
            with Session.begin() as db: db.get(Order,order["order_id"]).placed_at=time.time()-80
            usual=page(await say(h,"my usual","catalogue"))
            assert {i["dish_id"] for i in usual["items"]}=={i["dish_id"] for i in order["items"]}
            assert not (await cart(h))["items"]
            repeat=page(await say(h,"repeat last order","catalogue"))
            assert {i["dish_id"]:i["requested_quantity"] for i in repeat["items"]}=={i["dish_id"]:i["quantity"] for i in order["items"]}
            stranger=await fresh()
            await say(stranger,"my usual","clarify")
            assert not (await cart(stranger))["items"]
            # Current profile always wins over history.
            r=await http.put("/api/profile",headers=h,json={"city":"Hyderabad","diet":"veg","budget":5000,"allergens":[]})
            r.raise_for_status()
            await say(h,"repeat last order","alternative")
            assert not (await cart(h))["items"]

            # Even an enthusiastic model must not turn vague praise into a made-up search.
            from unittest.mock import AsyncMock, patch
            vague=await fresh(diet="veg")
            with patch("app.agent.model_search_plan",new_callable=AsyncMock) as planner:
                planner.return_value={"args":{"cuisine":"South Indian"}}
                for message in ("something nice","anything tasty","I would like something delicious","what should I eat?"):
                    await say(vague,message,"clarify")
                    assert not (await cart(vague))["items"]
                planner.assert_not_awaited()
                # Explicit delegation still reaches the LLM pathway (without cart edits).
                await say(vague,"Surprise me with a meal","alternative")
                planner.assert_awaited_once()
                assert not (await cart(vague))["items"]

            low=await fresh(diet="veg",budget=1000)
            await say(low,"under 300","clarify")
            await say(low,"masala dosa","preview")
            assert (await cart(low))["total"]<=300

            safe=await fresh(diet="veg")
            await say(safe,"mujhe chicken biryani chahiye","alternative")
            await say(safe,"I am allergic to peanuts and sesame, order masala dosa","blocked")
            await say(safe,"order masala dosa without sesame","blocked")
            await say(safe,"mujhe masala dosa nahi chahiye","declined")
            assert not (await cart(safe))["items"]
            page_result=page(await say(safe,"show all dishes without peanuts or dairy","catalogue"))
            # Select only from the current page; backend enforces stored exclusions.
            await say(safe,"add option 1","preview")
            assert all("peanut" not in i["allergens"] and "dairy" not in i["allergens"] and i["veg_type"]=="veg" for i in (await cart(safe))["items"])
            # Swap a real spicier paneer variant, preserving its quantity.
            swap=await fresh(diet="veg")
            with Session() as db:
                from app.db import Dish, Restaurant
                from sqlalchemy import select
                options=db.scalars(select(Dish).join(Restaurant).where(Restaurant.city=="Hyderabad",
                    Restaurant.is_open.is_(True),Dish.veg_type=="veg",Dish.name.like("Paneer Biryani%"))).all()
                spicy=max(options,key=lambda d:d.spice_level)
                selected=spicy.id; old_spice=spicy.spice_level
            res=await http.post("/api/cart",headers=swap,json={"dish_id":selected,"quantity":2})
            res.raise_for_status()
            await say(swap,"make it less spicy","preview")
            line=(await cart(swap))["items"][0]
            assert line["quantity"]==2 and line["spice_level"]<old_spice and "paneer biryani" in line["name"].lower()
            await say(swap,"swap paneer for something less spicy","preview")
            result=(await cart(swap))["items"][0]
            assert result["quantity"]==2 and result["spice_level"]<line["spice_level"]
            print("All conversation and memory regression checks passed.")

if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="twiggy-agent-") as folder:
        os.environ.update(DATABASE_URL="sqlite:///"+str(Path(folder,"test.db").resolve()).replace("\\","/"),LLM_API_KEY="",LLM_MODEL="",MCP_REMOTE_URL="")
        try:asyncio.run(checks())
        finally:
            from app.db import engine
            engine.dispose()
