"""Real network smoke test. Run Uvicorn first, then python -m scripts.check_mcp_http."""
import argparse
import asyncio
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

TOOLS={"search_restaurants","get_menu","add_to_cart","view_cart","preview_order","place_order","track_order","cancel_order"}

async def checks(base):
    async with httpx.AsyncClient(base_url=base,timeout=60,trust_env=False) as http:
        profile={"city":"Hyderabad","diet":"veg","allergens":["peanut"],"budget":500}
        async def fresh():
            r=await http.post("/api/eval/token",json=profile);r.raise_for_status()
            return {"Authorization":"Bearer "+r.json()["token"]}
        a,b=await fresh(),await fresh()
        assert (await http.get("/mcp")).status_code==401
        async with httpx.AsyncClient(headers=a,timeout=60,trust_env=False) as transport:
            async with streamable_http_client(base+"/mcp",http_client=transport) as (r,w,_):
                async with ClientSession(r,w) as client:
                    await client.initialize()
                    tools=(await client.list_tools()).tools
                    assert {t.name for t in tools}==TOOLS and all(t.outputSchema for t in tools)
                    print("PASS: External MCP connection, eight tools and schemas")
                    async def call(name,args=None):
                        result=await client.call_tool(name,args or {})
                        assert not result.isError,(name,result.content)
                        print("PASS:",name)
                        return result.structuredContent
                    async def blocked(name,args=None):
                        result=await client.call_tool(name,args or {})
                        assert result.isError,name
                        print("PASS: blocked",name)
                    result=await call("search_restaurants",{"max_price":300,"limit":20})
                    rest=next(x for x in result["restaurants"] if x["matching_dishes"])
                    assert "description" not in rest
                    menu=await call("get_menu",{"restaurant_id":rest["restaurant_id"],"max_price":300})
                    dish=next(d for d in menu["dishes"] if d["price"]<=300)
                    assert dish["veg_type"]=="veg" and "peanut" not in dish["allergens"]
                    await call("add_to_cart",{"dish_id":dish["dish_id"],"quantity":1})
                    cart=await call("view_cart")
                    assert cart["total"]==dish["price"]
                    assert not (await http.get("/api/cart",headers=b)).json()["items"]
                    await blocked("place_order",{"confirmation_id":"fake"})
                    preview=await call("preview_order")
                    assert (await http.post("/api/orders",headers=b,json={"confirmation_id":preview["confirmation_id"]})).status_code==409
                    order=await call("place_order",{"confirmation_id":preview["confirmation_id"]})
                    assert order["items"][0]["dish_id"]==dish["dish_id"]
                    tracked=await call("track_order",{"order_id":order["order_id"]})
                    assert tracked["order_id"]==order["order_id"]
                    await blocked("place_order",{"confirmation_id":preview["confirmation_id"]})
                    assert (await http.get("/api/orders/"+order["order_id"],headers=b)).status_code==404
                    cancelled=await call("cancel_order",{"order_id":order["order_id"]})
                    assert cancelled["status"]=="CANCELLED"
                    print("All external HTTP MCP tests passed. No token printed.")

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--base-url",default="http://127.0.0.1:8000");a=p.parse_args()
    asyncio.run(checks(a.base_url.rstrip("/")))
