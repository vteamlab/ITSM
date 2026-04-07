from datetime import datetime, timedelta

from jose import JWTError, jwt
from passlib.context import CryptContext

from config import Config

pwd_context = CryptContext(schemes=["sha256_crypt"], deprecated="auto")


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


def get_password_hash(password: str) -> str:
    return pwd_context.hash(password)


def create_access_token(data: dict) -> str:
    payload = data.copy()
    payload["exp"] = datetime.utcnow() + timedelta(minutes=Config.ACCESS_TOKEN_EXPIRE_MINUTES)
    return jwt.encode(payload, Config.SECRET_KEY, algorithm=Config.ALGORITHM)


def verify_token(token: str) -> dict:
    """Decode and return payload; raises JWTError on failure."""
    return jwt.decode(token, Config.SECRET_KEY, algorithms=[Config.ALGORITHM])
