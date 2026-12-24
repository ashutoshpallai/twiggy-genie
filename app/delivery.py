"""Owner-only simulated GPS snapshots. No routing or external location API."""
import math
import time
from app.db import Session, DeliverySnapshot
from app.commerce import get_order, order_out, distance_km, STAGE_SECONDS

OUT_AT = 3 * STAGE_SECONDS
DELIVER_AT = 4 * STAGE_SECONDS


def delivery_update(uid, order_id=None, *, now=None):
    """Return an existing order and its immutable demo delivery snapshot.

    The accelerated state machine remains unchanged. GPS is straight-line interpolation,
    not a road route. Multi-restaurant orders use one simulated rider per restaurant.
    """
    clock = time.time() if now is None else now
    with Session() as db:
        o = get_order(db, uid, order_id)
        result = order_out(o, clock).model_dump()
        snapshot = db.get(DeliverySnapshot, o.id)
        age = max(0, clock - o.placed_at)
        state = result["status"]
        progress = max(0.0, min(1.0, (age - OUT_AT) / STAGE_SECONDS))
        remaining_seconds = max(0, math.ceil(DELIVER_AT - age))
        cancelled = state == "CANCELLED"
        delivery = {"mode":"simulated", "route_available": snapshot is not None and not cancelled,
                    "progress": round(progress,4) if not cancelled else 0.0,
                    "demo_remaining_seconds": None if cancelled else remaining_seconds,
                    "estimated_minutes_remaining": None, "destination":None, "riders":[]}
        if not cancelled:
            # Keep the original ETA as the starting estimate and the final travel estimate
            # as the out-for-delivery ETA; all minutes are demo estimates, not live traffic.
            if snapshot:
                travel = min(o.eta_minutes, max((p["travel_minutes"] for p in snapshot.pickups), default=0))
                estimated = (o.eta_minutes - (o.eta_minutes-travel)*min(1,age/OUT_AT)
                             if age < OUT_AT else travel*(1-progress))
            else:
                estimated = o.eta_minutes * max(0, 1-age/DELIVER_AT)
            delivery["estimated_minutes_remaining"] = max(0,math.ceil(estimated))
        if snapshot and not cancelled:
            target = snapshot.destination
            delivery["destination"] = target
            for pickup in snapshot.pickups:
                lat = pickup["lat"] + (target["lat"] - pickup["lat"])*progress
                lng = pickup["lng"] + (target["lng"] - pickup["lng"])*progress
                delivery["riders"].append({"restaurant_id": pickup["restaurant_id"], "name": pickup["name"],
                    "origin":{"lat":pickup["lat"],"lng":pickup["lng"]},
                    "position":{"lat":lat,"lng":lng},
                    "distance_remaining_km":round(distance_km(lat,lng,target["lat"],target["lng"])*1.25,2),
                    "estimated_minutes_remaining":math.ceil(pickup["travel_minutes"]*(1-progress)) if age>=OUT_AT else None})
        result["delivery"] = delivery
        return result
