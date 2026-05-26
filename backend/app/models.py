from datetime import datetime
from sqlalchemy import Column, DateTime, Integer, Numeric, String, Text, JSON, Boolean, UniqueConstraint
from app.database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, index=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(32), nullable=False, index=True)
    display_name = Column(String(120), nullable=True)
    wallet_address = Column(String(80), unique=True, index=True, nullable=False)
    wallet_private_key = Column(String(120), nullable=False)
    auth_token_hash = Column(String(128), nullable=True, index=True)
    is_active = Column(Boolean, default=True, nullable=False)
    last_login_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class Dataset(Base):
    __tablename__ = "datasets"

    id = Column(Integer, primary_key=True, index=True)
    onchain_id = Column(Integer, unique=True, index=True, nullable=True)
    title = Column(String(180), nullable=False)
    description = Column(Text, nullable=True)
    category = Column(String(80), nullable=True)
    license = Column(String(120), nullable=True)
    license_filename = Column(String(255), nullable=True)
    license_stored_path = Column(String(500), nullable=True)
    license_content_type = Column(String(120), nullable=True)
    filename = Column(String(255), nullable=False)
    stored_path = Column(String(500), nullable=False)
    file_hash = Column(String(66), nullable=False, index=True)
    seller_address = Column(String(80), nullable=False, index=True)
    seller_user_id = Column(Integer, nullable=True, index=True)
    price_tokens = Column(Numeric(24, 6), nullable=False)
    ai_score = Column(Integer, nullable=False)
    ai_category = Column(String(100), nullable=True)
    ai_report = Column(JSON, nullable=False)
    tx_hash = Column(String(120), nullable=True)
    moderation_status = Column(String(32), default="pending", nullable=False, index=True)
    moderation_note = Column(Text, nullable=True)
    moderator_address = Column(String(80), nullable=True)
    moderated_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class Purchase(Base):
    __tablename__ = "purchases"
    __table_args__ = (UniqueConstraint("dataset_id", "buyer_address", name="uq_dataset_buyer"),)

    id = Column(Integer, primary_key=True)
    dataset_id = Column(Integer, nullable=False, index=True)
    onchain_id = Column(Integer, nullable=False, index=True)
    buyer_address = Column(String(80), nullable=False, index=True)
    buyer_user_id = Column(Integer, nullable=True, index=True)
    tx_hash = Column(String(120), nullable=False)
    price_tokens = Column(Numeric(24, 6), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class Review(Base):
    __tablename__ = "reviews"
    __table_args__ = (UniqueConstraint("dataset_id", "reviewer_address", name="uq_dataset_reviewer"),)

    id = Column(Integer, primary_key=True)
    dataset_id = Column(Integer, nullable=False, index=True)
    onchain_id = Column(Integer, nullable=False, index=True)
    reviewer_address = Column(String(80), nullable=False, index=True)
    reviewer_user_id = Column(Integer, nullable=True, index=True)
    rating = Column(Integer, nullable=False)
    tx_hash = Column(String(120), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class TransactionLog(Base):
    __tablename__ = "transaction_logs"

    id = Column(Integer, primary_key=True)
    kind = Column(String(80), nullable=False)
    tx_hash = Column(String(120), nullable=False, index=True)
    actor_address = Column(String(80), nullable=True)
    actor_user_id = Column(Integer, nullable=True, index=True)
    payload = Column(JSON, nullable=True)
    success = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
