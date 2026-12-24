import os
import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, Depends, Header, Request, Query, Response
from fastapi.responses import JSONResponse, FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from typing import Literal
from app.auth import AppError, authenticate, create_user, login, read_profile, update_profile, digest
from app.schemas import Profile, Signup, Login, Diet, BatchCartItem
from app.db import init_db, Session, Token
from app import commerce as c
from app.delivery import delivery_update
from app.mcp_server import identity,mcp,mcp_app

@asynccontextmanager
async def lifespan(app):
    init_db()
    async with mcp.session_manager.run():
        yield

app=FastAPI(title="Twiggy Genie",version="1.0.0",lifespan=lifespan)
@app.exception_handler(AppError)
async def error_handler(request,exc): return JSONResponse({"detail":exc.message},status_code=exc.status)

class McpBearerMiddleware:
    def __init__(self,app): self.app=app
    async def __call__(self,scope,receive,send):
        if scope["type"]=="http" and scope["path"].rstrip("/") == "/mcp":
            header=dict(scope.get("headers",[])).get(b"authorization",b"").decode()
            try: uid=authenticate(header)
            except AppError as e:
                await JSONResponse({"error":e.message},status_code=401,headers={"WWW-Authenticate":"Bearer"})(scope,receive,send)
                return
            token=identity.set(uid)
            try: await self.app(scope,receive,send)
            finally: identity.reset(token)
        else: await self.app(scope,receive,send)

app.add_middleware(McpBearerMiddleware)

def user_id(authorization: str|None=Header(None)): return authenticate(authorization)

@app.get("/health")
def health(): return {"status":"ok"}

@app.post("/api/eval/token")
def eval_token(profile: Profile): return create_user(profile,is_eval=True)

@app.post("/api/auth/signup")
def signup(profile: Signup): return create_user(profile,email=profile.email,password=profile.password)

@app.post("/api/auth/login")
def sign_in(body: Login): return login(body.email,body.password)

@app.post("/api/auth/logout")
def sign_out(authorization: str|None=Header(None), uid: str=Depends(user_id)):
    with Session.begin() as db:
        record=db.get(Token,digest(authorization.split(" ",1)[1].strip()))
        if record: db.delete(record)
    return {"ok":True}

@app.post("/api/chat/reset")
def reset_chat(uid: str=Depends(user_id)):
    from app.agent import save_state
    save_state(uid,{})
    return {"ok":True}

@app.get("/api/profile")
def profile(uid: str=Depends(user_id)): return read_profile(uid)

@app.put("/api/profile")
def profile_update(body: Profile,uid: str=Depends(user_id)): return update_profile(uid,body)

@app.get("/api/restaurants")
def restaurants(uid: str=Depends(user_id),query: str="",cuisine: str|None=None,city: str|None=None,
                diet: Diet|None=None,veg_only: bool=False,max_price: int|None=Query(None,ge=1),
                min_rating: float|None=Query(None,ge=0,le=5),max_eta_minutes: int|None=Query(None,ge=1),
                min_spice: int|None=Query(None,ge=0,le=5),max_spice: int|None=Query(None,ge=0,le=5),
                limit: int=Query(10,ge=1,le=20),sort_by: Literal["rating","price","eta"]="rating",
                max_dishes_per_restaurant: int=Query(5,ge=1,le=25)):
    return c.search(uid,query,cuisine,city,diet,veg_only,max_price,min_rating,max_eta_minutes,min_spice,max_spice,None,limit,sort_by,max_dishes_per_restaurant)

@app.get("/api/restaurants/{restaurant_id}/menu")
def menu(restaurant_id: str,uid: str=Depends(user_id)): return c.menu(uid,restaurant_id)

class CartChange(BaseModel):
    dish_id: str|None=None
    quantity: int=Field(1,ge=0,le=100)
    operation: Literal["add","set","remove"]="add"
    remove_dish_id: str|None=None
    max_total: int|None=Field(None,ge=1)
    items: list[BatchCartItem]|None=Field(None,min_length=1,max_length=25)
    expected_revision: int|None=Field(None,ge=0)

@app.post("/api/cart")
def cart_add(body: CartChange,uid: str=Depends(user_id)):
    if body.items is not None:
        if body.dish_id is not None or body.operation!="add" or body.remove_dish_id is not None or body.quantity!=1:
            raise AppError("Use either a single dish_id or items, not both")
        return c.add_many(uid,body.items,max_total=body.max_total,expected_revision=body.expected_revision)
    if body.dish_id is None or body.expected_revision is not None:
        raise AppError("Provide dish_id for a single change, or items for a batch")
    return c.add(uid,**body.model_dump(exclude={"items","expected_revision"}))

@app.get("/api/cart")
def cart(uid: str=Depends(user_id)): return c.view(uid)

@app.post("/api/orders/preview")
def preview(uid: str=Depends(user_id)): return c.preview(uid)

class Place(BaseModel):
    confirmation_id: str
    acknowledge_high_total: bool=False

@app.post("/api/orders")
def place(body: Place,uid: str=Depends(user_id)): return c.place(uid,**body.model_dump())

@app.get("/api/orders/{order_id}")
def track(order_id: str,uid: str=Depends(user_id)): return c.track(uid,order_id)

@app.post("/api/orders/{order_id}/cancel")
def cancel(order_id: str,uid: str=Depends(user_id)): return c.cancel(uid,order_id)

@app.get("/api/orders/latest/delivery")
def latest_delivery(response: Response, uid: str=Depends(user_id)):
    response.headers["Cache-Control"]="private, no-store"
    return delivery_update(uid)

@app.get("/api/orders/{order_id}/delivery")
def delivery_status(order_id: str, response: Response, uid: str=Depends(user_id)):
    response.headers["Cache-Control"]="private, no-store"
    return delivery_update(uid,order_id)

@app.get("/api/orders/{order_id}/events")
async def order_events(order_id: str, request: Request, uid: str=Depends(user_id)):
    delivery_update(uid,order_id)  # Check ownership before opening stream.
    async def updates():
        for _ in range(100):
            if await request.is_disconnected(): break
            current=await asyncio.to_thread(delivery_update,uid,order_id)
            yield "data: "+json.dumps(current)+"\n\n"
            if current["status"] in ("DELIVERED","CANCELLED"): break
            await asyncio.sleep(1)
    return StreamingResponse(updates(),media_type="text/event-stream",headers={"Cache-Control":"no-cache, no-store","X-Accel-Buffering":"no"})

class Message(BaseModel):
    text: str=Field(min_length=1,max_length=2000)
    catalogue_id: str|None=Field(None,max_length=100)

@app.post("/api/chat")
async def chat(body: Message,authorization: str|None=Header(None),uid: str=Depends(user_id)):
    from app.agent import stream_chat
    return StreamingResponse(stream_chat(uid,authorization.split(" ",1)[1],body.text,body.catalogue_id),
        media_type="text/event-stream",headers={"Cache-Control":"no-cache","X-Accel-Buffering":"no"})

web=Path(__file__).resolve().parents[1]/"web"
app.mount("/assets",StaticFiles(directory=web),name="assets")
@app.get("/",include_in_schema=False)
def index(): return FileResponse(web/"index.html")
app.mount("/",mcp_app)
