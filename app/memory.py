"""Private preference memory based only on a user's delivered orders."""
from collections import Counter
from sqlalchemy import select
from app.db import Session, Order
from app.commerce import status


def past_choices(uid, city, repeat=False):
    """Return historical IDs; the agent must validate the current menu before suggesting."""
    with Session() as db:
        orders = db.scalars(select(Order).where(
            Order.user_id == uid, Order.city == city, Order.cancelled_at.is_(None)
        ).order_by(Order.placed_at.desc()).limit(50)).all()
        delivered = [o for o in orders if status(o) == "DELIVERED"]
        if not delivered:
            return []
        if repeat:
            return [{"dish_id":i["dish_id"], "restaurant_id":i["restaurant_id"],
                     "quantity":i["quantity"]} for i in delivered[0].items]
        counts, last_seen = Counter(), {}
        for o in delivered:
            for item in o.items:
                dish_id = item["dish_id"]
                counts[dish_id] += 1
                last_seen.setdefault(dish_id, item)
        # Counter preserves first-seen order, so ties prefer the latest delivered order.
        return [{"dish_id":dish_id, "restaurant_id":last_seen[dish_id]["restaurant_id"],
                 "quantity":1} for dish_id,_ in counts.most_common(5)]
