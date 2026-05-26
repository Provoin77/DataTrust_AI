from pydantic import BaseModel
from typing import Any, Optional


class PurchaseRequest(BaseModel):
    role: str = "buyer"


class FaucetRequest(BaseModel):
    role: str = "buyer"
    amount: float = 1000.0


class ReviewRequest(BaseModel):
    role: str = "buyer"
    rating: int


class ModerationRequest(BaseModel):
    role: str = "platform"
    note: str = ""


class DatasetOut(BaseModel):
    id: int
    onchain_id: Optional[int]
    title: str
    description: Optional[str]
    category: Optional[str]
    license: Optional[str]
    license_filename: Optional[str] = None
    moderation_status: Optional[str] = None
    moderation_note: Optional[str] = None
    filename: str
    file_hash: str
    seller_address: str
    price_tokens: float
    ai_score: int
    ai_category: Optional[str]
    ai_report: Any
    tx_hash: Optional[str]

    class Config:
        from_attributes = True


class AuthRegisterRequest(BaseModel):
    email: str
    password: str
    role: str
    display_name: Optional[str] = None


class AuthLoginRequest(BaseModel):
    email: str
    password: str
