import hashlib
import secrets
import time
import uuid
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from app.db import Session, User, Token, local_write_lock
from app.schemas import Profile

CITY_CENTERS = {
    "Bengaluru": (12.9716,77.5946), "Mumbai": (19.0760,72.8777),
    "Delhi": (28.6139,77.2090), "Hyderabad": (17.3850,78.4867),
    "Chennai": (13.0827,80.2707), "Pune": (18.5204,73.8567)
}
ph = PasswordHasher()
class AppError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message, self.status = message, status

def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()

def issue_token(db, user_id):
    token = secrets.token_urlsafe(32)
    db.add(Token(hash=digest(token), user_id=user_id, expires_at=time.time()+86400*7))
    return token

def profile_values(profile):
    lat, lng = CITY_CENTERS[profile.city] if profile.lat is None else (profile.lat, profile.lng)
    return dict(diet=profile.diet, allergens=profile.allergens, city=profile.city,
                address=profile.address or f"{profile.city} city centre (demo address)",
                lat=lat, lng=lng, budget=profile.budget)

def create_user(profile, email=None, password=None, is_eval=False):
    uid = str(uuid.uuid4())
    try:
        with Session.begin() as db:
            u = User(id=uid, email=(email or f"{uid}@eval.invalid").strip().lower(),
                     password_hash=ph.hash(password) if password else "", is_eval=is_eval, **profile_values(profile))
            db.add(u)
            db.flush()
            token = issue_token(db, uid)
        return {"token": token}
    except IntegrityError:
        raise AppError("Email already registered", 409)

def login(email, password):
    with Session.begin() as db:
        u = db.scalar(select(User).where(User.email == email.strip().lower()))
        try:
            if not u or not u.password_hash or not ph.verify(u.password_hash, password):
                raise AppError("Invalid email or password", 401)
        except VerificationError:
            raise AppError("Invalid email or password", 401)
        return {"token": issue_token(db, u.id)}

def authenticate(authorization):
    if not authorization or not authorization.lower().startswith("bearer "):
        raise AppError("Bearer token required", 401)
    token = authorization.split(" ",1)[1].strip()
    with Session() as db:
        record = db.get(Token, digest(token))
        if not record or record.expires_at <= time.time():
            raise AppError("Invalid or expired token", 401)
        return record.user_id

def read_profile(uid):
    with Session() as db:
        user = db.get(User, uid)
        return {k: getattr(user,k) for k in ("email","city","diet","allergens","budget","address","lat","lng")}

def update_profile(uid, profile):
    with local_write_lock, Session.begin() as db:
        u = db.scalar(select(User).where(User.id == uid).with_for_update())
        for key,value in profile_values(profile).items():
            setattr(u,key,value)
        u.cart_revision += 1
    return read_profile(uid)
