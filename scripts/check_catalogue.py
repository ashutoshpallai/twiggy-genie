"""Regression test for full catalogue browsing. Run from project root:
    python -m scripts.check_catalogue

Uses a temporary SQLite database and disables external LLM calls. The real Neon
database and your private keys are not used or modified.
"""
import asyncio
import json
import os
import tempfile
from pathlib import Path

import httpx


async def checks():
    from app.main import app

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://twiggy.test",
            trust_env=False,
        ) as client:
            async def fresh(budget=5000, diet="nonveg"):
                response = await client.post("/api/eval/token", json={
                    "city": "Hyderabad", "diet": diet, "allergens": [], "budget": budget
                })
                response.raise_for_status()
                return {"Authorization": "Bearer " + response.json()["token"]}

            async def say(headers, text, expected):
                response = await client.post("/api/chat", headers=headers, json={"text": text})
                response.raise_for_status()
                events = [json.loads(line[6:]) for line in response.text.splitlines()
                          if line.startswith("data: ")]
                done = next(e for e in events if e["type"] == "done")
                assert done["action"] == expected, (text, done)
                print(f"PASS: {text} -> {expected}")
                return events

            async def cart(headers):
                response = await client.get("/api/cart", headers=headers)
                response.raise_for_status()
                return response.json()

            def page(events):
                return next(event["catalogue"] for event in events
                            if event["type"] == "catalogue")

            user = await fresh()
            original = await cart(user)
            current = page(await say(user, "show me all chicken dishes", "catalogue"))
            assert current["total"] == 65 and current["page_count"] == 6
            assert len(current["types"]) == 3
            discovered = set()
            for index in range(1, current["page_count"] + 1):
                if index > 1:
                    current = page(await say(user, "show more", "catalogue"))
                assert current["page"] == index
                assert all("chicken" in d["name"].casefold() for d in current["items"])
                discovered.update(d["dish_id"] for d in current["items"])
                assert await cart(user) == original
            assert len(discovered) == 65 and not current["has_next"]
            print("PASS: All 65 distinct Hyderabad chicken listings are accessible; browsing does not change the cart.")

            current = page(await say(user, "previous page", "catalogue"))
            selected = current["items"][0]
            await say(user, f"add option {selected['number']}", "preview")
            added = await cart(user)
            assert len(added["items"]) == 1
            assert added["items"][0]["dish_id"] == selected["dish_id"]
            assert added["total"] == selected["price"]

            limited = await fresh(300)
            filtered = page(await say(limited, "show all chicken dishes under 200", "catalogue"))
            assert all(d["price"] <= 200 for d in filtered["items"])
            assert not (await cart(limited))["items"]
            whole = page(await say(limited, "show all dishes", "catalogue"))
            assert len(whole["types"]) > 3

            vegetarian = await fresh(diet="veg")
            await say(vegetarian, "show all chicken dishes", "alternative")
            assert not (await cart(vegetarian))["items"]

            stale = await fresh()
            current = page(await say(stale, "list every chicken dish", "catalogue"))
            response = await client.post("/api/cart", headers=stale, json={
                "dish_id": current["items"][0]["dish_id"], "quantity": 1
            })
            response.raise_for_status()
            await say(stale, "show more", "clarify")
            await say(stale, "add option 2", "clarify")
            assert (await cart(stale))["items"][0]["quantity"] == 1
            print("All catalogue regression checks passed.")


def main():
    with tempfile.TemporaryDirectory(prefix="twiggy-catalogue-") as folder:
        os.environ["DATABASE_URL"] = "sqlite:///" + str(Path(folder, "test.db").resolve()).replace("\\", "/")
        os.environ["LLM_API_KEY"] = ""
        os.environ["LLM_MODEL"] = ""
        os.environ["MCP_REMOTE_URL"] = ""
        try:
            asyncio.run(checks())
        finally:
            from app.db import engine
            engine.dispose()


if __name__ == "__main__":
    main()
