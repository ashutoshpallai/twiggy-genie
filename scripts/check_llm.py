"""Check the configured model through the real Genie agent. No secret printed."""
import argparse
import asyncio
import json
import httpx

async def checks(base):
    async with httpx.AsyncClient(base_url=base,timeout=90,trust_env=False) as http:
        r=await http.post("/api/eval/token",json={"city":"Hyderabad","diet":"veg","allergens":[],"budget":500})
        r.raise_for_status(); headers={"Authorization":"Bearer "+r.json()["token"]}
        r=await http.post("/api/chat",headers=headers,json={"text":"Surprise me with a meal"})
        r.raise_for_status()
        events=[json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]
        done=next(e for e in events if e["type"]=="done")
        stats=done["stats"];print("Model statistics:",json.dumps(stats,indent=2))
        cart=(await http.get("/api/cart",headers=headers)).json()
        assert not cart["items"],"Model-only discovery must not add or place food"
        if stats.get("llm_errors"):
            raise SystemExit("Provider call failed; check model ID, API key, endpoint URL and quota in .env. No key printed.")
        if not stats.get("llm_calls"):
            raise SystemExit("No model call recorded; check LLM_API_KEY and LLM_MODEL and restart the server.")
        print("PASS: Authenticated Genie made a successful model request without ordering.")

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--base-url",default="http://127.0.0.1:8000");a=p.parse_args()
    asyncio.run(checks(a.base_url.rstrip("/")))
