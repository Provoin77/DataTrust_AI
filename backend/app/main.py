import hashlib
import hmac
import os
import secrets
import shutil
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
import pandas as pd
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.ai_service import AnalysisInput, analyze_csv, sha256_file
from app.blockchain import BlockchainUnavailable, blockchain_service
from app.database import SessionLocal, get_db, init_db_with_retry
from app.models import Dataset, Purchase, Review, TransactionLog, User
from app.schemas import AuthLoginRequest, AuthRegisterRequest, FaucetRequest, ModerationRequest, PurchaseRequest, ReviewRequest

UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "/app/uploads"))
LICENSE_DIR = UPLOAD_DIR / "licenses"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
LICENSE_DIR.mkdir(parents=True, exist_ok=True)

APPROVED = "approved"
PENDING = "pending"
REJECTED = "rejected"
PREVIEW_HEAD_ROWS = 5
PREVIEW_TAIL_ROWS = 5
PLATFORM_EMAIL = os.getenv("PLATFORM_EMAIL", "platform@datatrust.local")
PLATFORM_PASSWORD = os.getenv("PLATFORM_PASSWORD", "platform123")
DEFAULT_USER_ETH = Decimal(os.getenv("DEFAULT_USER_ETH", "5"))
DEFAULT_BUYER_DTAI = Decimal(os.getenv("DEFAULT_BUYER_DTAI", "50000"))
PASSWORD_ITERATIONS = 260_000

app = FastAPI(
    title="DataTrust AI API",
    description="Backend for a local Web3 dataset marketplace with AI quality scoring.",
    version="1.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def _hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), PASSWORD_ITERATIONS)
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${salt}${derived.hex()}"


def _verify_password(password: str, stored_hash: str) -> bool:
    try:
        algorithm, iterations, salt, digest = stored_hash.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), int(iterations)).hex()
        return hmac.compare_digest(derived, digest)
    except Exception:
        return False


def _make_token() -> str:
    return secrets.token_urlsafe(40)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _public_user(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "role": user.role,
        "display_name": user.display_name,
        "wallet_address": user.wallet_address,
        "created_at": user.created_at.isoformat() if user.created_at else None,
    }


def _seed_platform_user() -> None:
    wallet = blockchain_service.get_wallet("platform")
    with SessionLocal() as db:
        existing = db.query(User).filter(User.email == _normalize_email(PLATFORM_EMAIL)).first()
        if not existing:
            existing = User(
                email=_normalize_email(PLATFORM_EMAIL),
                role="platform",
                display_name="Platform moderator",
                wallet_address=wallet["address"],
                wallet_private_key=wallet["privateKey"],
                password_hash=_hash_password(PLATFORM_PASSWORD),
                is_active=True,
            )
        else:
            existing.role = "platform"
            existing.display_name = existing.display_name or "Platform moderator"
            existing.wallet_address = wallet["address"]
            existing.wallet_private_key = wallet["privateKey"]
            existing.password_hash = _hash_password(PLATFORM_PASSWORD)
            existing.is_active = True
        db.add(existing)
        db.commit()


def get_current_user(
    authorization: Optional[str] = Header(None),
    access_token: Optional[str] = Query(None),
    db: Session = Depends(get_db),
) -> User:
    token = access_token
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required")
    user = db.query(User).filter(User.auth_token_hash == _token_hash(token), User.is_active.is_(True)).first()
    if not user:
        raise HTTPException(status_code=401, detail="Invalid or expired session")
    return user


@app.on_event("startup")
def startup() -> None:
    init_db_with_retry()
    try:
        blockchain_service.wait_until_ready(attempts=20, delay=1)
        _seed_platform_user()
    except Exception as exc:
        print(f"[startup] Blockchain will be checked lazily: {exc}")


def _role_address(role: str | None) -> str | None:
    if not role:
        return None
    try:
        return blockchain_service.get_wallet(role)["address"]
    except Exception:
        return None


def _dataset_status(ds: Dataset) -> str:
    # Old v10 rows did not have the moderation field. Treat already existing
    # on-chain rows as approved so the marketplace remains usable after update.
    return getattr(ds, "moderation_status", None) or APPROVED


def _is_approved(ds: Dataset) -> bool:
    return _dataset_status(ds) == APPROVED


def _is_dataset_owner(ds: Dataset, user: User | None) -> bool:
    if not user:
        return False
    seller_user_id = getattr(ds, "seller_user_id", None)
    if seller_user_id and int(seller_user_id) == int(user.id):
        return True
    return bool(ds.seller_address and user.wallet_address and ds.seller_address.lower() == user.wallet_address.lower())


def _buyer_has_purchase(ds: Dataset, user: User, db: Session | None) -> bool:
    if not db or not user or user.role != "buyer":
        return False
    query = db.query(Purchase).filter(Purchase.dataset_id == ds.id)
    # New v14 rows are linked by buyer_user_id. Fallback by wallet keeps old
    # local volumes usable if a user happens to use the same demo wallet.
    return query.filter(or_(
        Purchase.buyer_user_id == user.id,
        Purchase.buyer_address.ilike(user.wallet_address),
    )).first() is not None


def _has_dataset_access(ds: Dataset, user: User, db: Session | None = None) -> bool:
    """User-aware access policy.

    * platform can download every submitted dataset and license for moderation;
    * seller can download only datasets that belong to this seller account;
    * buyer can download only approved datasets purchased by this buyer account.
    """
    if user.role == "platform":
        return True
    if user.role == "seller":
        return _is_dataset_owner(ds, user)
    if user.role == "buyer":
        return bool(_is_approved(ds) and ds.onchain_id and _buyer_has_purchase(ds, user, db))
    return False


def _can_view_license(ds: Dataset, user: User) -> bool:
    if user.role == "platform":
        return True
    if user.role == "seller":
        return _is_dataset_owner(ds, user)
    return user.role == "buyer" and _is_approved(ds)


def _can_preview_dataset(ds: Dataset, user: User) -> bool:
    """Allow a small, safe sample before purchase, but not the whole file."""
    if user.role == "platform":
        return True
    if user.role == "seller":
        return _is_dataset_owner(ds, user)
    return user.role == "buyer" and _is_approved(ds)


def _json_safe_records(frame: pd.DataFrame, start_index: int) -> list[dict]:
    if frame.empty:
        return []
    safe = frame.copy()
    safe.insert(0, "_row_number", range(start_index, start_index + len(safe)))
    safe = safe.astype(object).where(pd.notnull(safe), None)
    records: list[dict] = []
    for row in safe.to_dict(orient="records"):
        normalized = {}
        for key, value in row.items():
            if isinstance(value, (datetime, pd.Timestamp)):
                normalized[key] = value.isoformat()
            elif value is None:
                normalized[key] = None
            elif hasattr(value, "item"):
                try:
                    normalized[key] = value.item()
                except Exception:
                    normalized[key] = str(value)
            else:
                normalized[key] = value
        records.append(normalized)
    return records


def _dataset_preview_payload(ds: Dataset) -> dict:
    try:
        df = pd.read_csv(ds.stored_path, low_memory=False)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Cannot read CSV preview: {exc}") from exc

    rows_total = int(len(df))
    columns = [str(col) for col in df.columns.tolist()]
    head_df = df.head(PREVIEW_HEAD_ROWS)
    tail_start = max(rows_total - PREVIEW_TAIL_ROWS + 1, 1)
    if rows_total <= PREVIEW_HEAD_ROWS + PREVIEW_TAIL_ROWS:
        tail_df = df.iloc[0:0]
        tail_start = 0
        note = "В датасете не больше 10 строк, поэтому показан весь доступный фрагмент без повторов."
    else:
        tail_df = df.tail(PREVIEW_TAIL_ROWS)
        note = "Показаны только первые 5 и последние 5 строк. Полный CSV доступен только после покупки."

    return {
        "dataset_id": ds.id,
        "title": ds.title,
        "filename": ds.filename,
        "rows_total": rows_total,
        "columns_total": int(len(columns)),
        "columns": columns,
        "head": _json_safe_records(head_df, 1),
        "tail": _json_safe_records(tail_df, tail_start) if tail_start else [],
        "head_count": int(len(head_df)),
        "tail_count": int(len(tail_df)),
        "note": note,
    }


def _review_rating_from_db(db: Session | None, ds: Dataset, user: User | None) -> int | None:
    if not db or not user:
        return None

    review = db.query(Review).filter(
        Review.dataset_id == ds.id,
        or_(Review.reviewer_user_id == user.id, Review.reviewer_address.ilike(user.wallet_address)),
    ).first()
    if review:
        return int(review.rating)

    # Backward compatibility for old runs: v5 stored the rating only in transaction_logs.
    logs = db.query(TransactionLog).filter(
        TransactionLog.kind == "dataset_reviewed",
        TransactionLog.actor_address.ilike(user.wallet_address),
    ).order_by(TransactionLog.created_at.desc()).all()
    for log in logs:
        payload = log.payload or {}
        if int(payload.get("dataset_id", -1)) == int(ds.id) and payload.get("rating") is not None:
            return int(payload["rating"])
    return None


def _moderation_flags(ds: Dataset) -> list[dict]:
    report = ds.ai_report or {}
    flags: list[dict] = []

    if not getattr(ds, "license_stored_path", None):
        flags.append({"level": "warn", "text": "Нет PDF-файла лицензии"})

    if int(ds.ai_score or 0) < 55:
        flags.append({"level": "danger", "text": "Низкий AI quality score"})

    if report.get("ml_readiness") == "poor":
        flags.append({"level": "danger", "text": "ML readiness: poor"})

    pii = report.get("pii") or {}
    if pii.get("has_pii_risk"):
        flags.append({"level": "danger", "text": f"PII risk: {pii.get('pii_risk_level', 'detected')}"})

    declared_category = (ds.category or "").strip().lower()
    ai_category = (ds.ai_category or "").strip().lower()
    if declared_category and ai_category and declared_category != ai_category:
        flags.append({"level": "warn", "text": f"Категория продавца отличается от AI: {ai_category}"})

    if not flags:
        flags.append({"level": "ok", "text": "Критичных замечаний не найдено"})
    return flags


def _serialize_dataset(ds: Dataset, user: User, db: Session | None = None) -> dict:
    has_access = _has_dataset_access(ds, user=user, db=db)
    is_owner_for_user = _is_dataset_owner(ds, user)

    review_rating = None
    has_reviewed = False
    if user.role == "buyer" and ds.onchain_id and _is_approved(ds):
        review_rating = _review_rating_from_db(db, ds, user)
        has_reviewed = review_rating is not None
        try:
            has_reviewed = has_reviewed or blockchain_service.has_reviewed(onchain_id=ds.onchain_id, address=user.wallet_address)
        except Exception:
            pass

    rating_summary = {"average_rating": 0.0, "rating_count": 0}
    if ds.onchain_id and _is_approved(ds):
        try:
            rating_summary = blockchain_service.rating_summary(onchain_id=ds.onchain_id)
        except Exception:
            pass

    purchase_count = 0
    if db:
        try:
            purchase_count = db.query(Purchase).filter(Purchase.dataset_id == ds.id).count()
        except Exception:
            purchase_count = 0

    license_filename = getattr(ds, "license_filename", None)
    moderation_status = _dataset_status(ds)
    moderated_at = getattr(ds, "moderated_at", None)

    return {
        "id": ds.id,
        "onchain_id": ds.onchain_id,
        "title": ds.title,
        "description": ds.description,
        "category": ds.category,
        "license": ds.license,
        "license_filename": license_filename,
        "has_license_pdf": bool(getattr(ds, "license_stored_path", None)),
        "filename": ds.filename,
        "file_hash": ds.file_hash,
        "seller_address": ds.seller_address,
        "seller_user_id": getattr(ds, "seller_user_id", None),
        "price_tokens": float(ds.price_tokens),
        "ai_score": ds.ai_score,
        "ai_category": ds.ai_category,
        "ai_report": ds.ai_report,
        "tx_hash": ds.tx_hash,
        "created_at": ds.created_at.isoformat(),
        "moderation_status": moderation_status,
        "moderation_note": getattr(ds, "moderation_note", None),
        "moderator_address": getattr(ds, "moderator_address", None),
        "moderated_at": moderated_at.isoformat() if moderated_at else None,
        "moderation_flags": _moderation_flags(ds),
        "has_access_for_role": has_access,
        "is_owner_for_role": is_owner_for_user,
        "can_download_for_role": has_access,
        "has_reviewed_for_role": has_reviewed,
        "review_rating_for_role": review_rating,
        "average_rating": rating_summary.get("average_rating", 0.0),
        "rating_count": rating_summary.get("rating_count", 0),
        "purchase_count": purchase_count,
        "seller_revenue_estimate_dtai": round(float(ds.price_tokens) * 0.95 * purchase_count, 6),
    }


def _offchain_tx_hash(prefix: str) -> str:
    return f"offchain:{prefix}:{uuid.uuid4().hex}"


def _store_upload(upload: UploadFile, target_dir: Path, allowed_suffixes: set[str], prefix: str) -> tuple[str, Path]:
    safe_name = Path(upload.filename or "file").name.replace(" ", "_")
    suffix = Path(safe_name).suffix.lower()
    if suffix not in allowed_suffixes:
        allowed = ", ".join(sorted(allowed_suffixes))
        raise HTTPException(status_code=400, detail=f"Unsupported file type. Allowed: {allowed}")
    stored_name = f"{uuid.uuid4().hex}_{prefix}_{safe_name}"
    stored_path = target_dir / stored_name
    with stored_path.open("wb") as buffer:
        shutil.copyfileobj(upload.file, buffer)
    return safe_name, stored_path


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "DataTrust AI API"}


@app.get("/config")
def config() -> dict:
    try:
        return blockchain_service.public_config()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Blockchain config is not ready: {exc}") from exc




@app.post("/auth/register")
def register_user(payload: AuthRegisterRequest, db: Session = Depends(get_db)) -> dict:
    email = _normalize_email(payload.email)
    password = payload.password or ""
    role = (payload.role or "").strip().lower()

    if role not in {"seller", "buyer"}:
        raise HTTPException(status_code=400, detail="Registration is available only for seller or buyer")
    if "@" not in email or len(email) < 5:
        raise HTTPException(status_code=400, detail="Enter a valid email")
    if len(password) < 6:
        raise HTTPException(status_code=400, detail="Password must contain at least 6 characters")
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(status_code=400, detail="User with this email already exists")

    try:
        wallet = blockchain_service.create_wallet()
        # Every local user receives ETH for gas. Buyers also receive demo DTAI
        # so they can purchase datasets immediately after registration.
        blockchain_service.transfer_eth_from_platform(to_address=wallet["address"], amount_eth=DEFAULT_USER_ETH)
        if role == "buyer":
            blockchain_service.transfer_dtai_from_platform(to_address=wallet["address"], amount=DEFAULT_BUYER_DTAI)

        user = User(
            email=email,
            password_hash=_hash_password(password),
            role=role,
            display_name=(payload.display_name or "").strip() or None,
            wallet_address=wallet["address"],
            wallet_private_key=wallet["privateKey"],
            is_active=True,
        )
        token = _make_token()
        user.auth_token_hash = _token_hash(token)
        user.last_login_at = datetime.utcnow()
        db.add(user)
        db.commit()
        db.refresh(user)
        return {"status": "ok", "token": token, "user": _public_user(user)}
    except BlockchainUnavailable as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Registration failed: {exc}") from exc


@app.post("/auth/login")
def login_user(payload: AuthLoginRequest, db: Session = Depends(get_db)) -> dict:
    email = _normalize_email(payload.email)
    user = db.query(User).filter(User.email == email, User.is_active.is_(True)).first()
    if not user or not _verify_password(payload.password or "", user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    token = _make_token()
    user.auth_token_hash = _token_hash(token)
    user.last_login_at = datetime.utcnow()
    db.commit()
    db.refresh(user)
    return {"status": "ok", "token": token, "user": _public_user(user)}


@app.get("/auth/me")
def auth_me(current_user: User = Depends(get_current_user)) -> dict:
    return {"status": "ok", "user": _public_user(current_user)}


@app.post("/auth/logout")
def logout_user(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    current_user.auth_token_hash = None
    db.commit()
    return {"status": "ok"}


@app.get("/wallets")
def wallets(current_user: User = Depends(get_current_user)) -> dict:
    try:
        current_balance = blockchain_service.wallet_balance(current_user.wallet_address)
        totals = blockchain_service.balances()
        return {
            "current": {
                **current_balance,
                "role": current_user.role,
                "email": current_user.email,
                "display_name": current_user.display_name,
            },
            "platform_treasury": totals.get("platform"),
            "total_supply_dtai": totals.get("total_supply_dtai"),
        }
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Cannot read balances: {exc}") from exc


@app.post("/tokens/faucet")
def faucet(payload: FaucetRequest, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    if current_user.role != "buyer":
        raise HTTPException(status_code=400, detail="Demo DTAI faucet is available only for buyer accounts")
    try:
        result = blockchain_service.transfer_dtai_from_platform(
            to_address=current_user.wallet_address,
            amount=Decimal(str(payload.amount)),
        )
        db.add(TransactionLog(
            kind="buyer_faucet",
            tx_hash=result["tx_hash"],
            actor_address=current_user.wallet_address,
            actor_user_id=current_user.id,
            payload={"amount": float(payload.amount), "buyer_user_id": current_user.id},
        ))
        db.commit()
        return {"status": "ok", **result}
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/ai/analyze-preview")
def analyze_preview(
    file: UploadFile = File(...),
    title: str = Form(""),
    description: str = Form(""),
    current_user: User = Depends(get_current_user),
) -> dict:
    if current_user.role != "seller":
        raise HTTPException(status_code=403, detail="AI preview before submission is available only for seller accounts")
    if not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only CSV files are supported in MVP")

    tmp_path = UPLOAD_DIR / f"preview_{uuid.uuid4().hex}_{Path(file.filename).name}"
    with tmp_path.open("wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
    try:
        report = analyze_csv(AnalysisInput(str(tmp_path), title=title, description=description))
        return {"status": "ok", "file_hash": sha256_file(str(tmp_path)), "report": report}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"AI analysis failed: {exc}") from exc
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass


@app.post("/datasets")
def upload_dataset(
    file: UploadFile = File(...),
    title: str = Form(...),
    description: str = Form(""),
    category: str = Form(""),
    license: str = Form("Research/demo license"),
    price_tokens: float = Form(10.0),
    seller_role: str = Form("seller"),
    license_file: Optional[UploadFile] = File(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    if current_user.role != "seller":
        raise HTTPException(status_code=400, detail="Dataset submissions are accepted only from seller accounts")
    if not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only CSV files are supported in MVP")
    if price_tokens <= 0:
        raise HTTPException(status_code=400, detail="Price must be positive")

    safe_name, stored_path = _store_upload(file, UPLOAD_DIR, {".csv"}, "dataset")

    license_filename = None
    license_stored_path = None
    license_content_type = None
    if license_file and license_file.filename:
        license_filename, license_path = _store_upload(license_file, LICENSE_DIR, {".pdf"}, "license")
        license_stored_path = str(license_path)
        license_content_type = license_file.content_type or "application/pdf"

    try:
        report = analyze_csv(AnalysisInput(str(stored_path), title=title, description=description))
        file_hash = sha256_file(str(stored_path))
        ai_score = int(report["quality_score"])
        ai_category = str(report["predicted_category"])
        seller_address = current_user.wallet_address
        submitted_hash = _offchain_tx_hash("dataset_submitted")

        ds = Dataset(
            onchain_id=None,
            title=title,
            description=description,
            category=category or ai_category,
            license=license,
            license_filename=license_filename,
            license_stored_path=license_stored_path,
            license_content_type=license_content_type,
            filename=safe_name,
            stored_path=str(stored_path),
            file_hash=file_hash,
            seller_address=seller_address,
            seller_user_id=current_user.id,
            price_tokens=Decimal(str(price_tokens)),
            ai_score=ai_score,
            ai_category=ai_category,
            ai_report=report,
            tx_hash=None,
            moderation_status=PENDING,
        )
        db.add(ds)
        db.flush()
        db.add(TransactionLog(
            kind="dataset_submitted_for_moderation",
            tx_hash=submitted_hash,
            actor_address=seller_address,
            actor_user_id=current_user.id,
            payload={
                "dataset_id": ds.id,
                "seller_user_id": current_user.id,
                "title": title,
                "file_hash": file_hash,
                "license_filename": license_filename,
                "ai_score": ai_score,
                "ai_category": ai_category,
            },
        ))
        db.commit()
        db.refresh(ds)
        return {"status": "ok", "dataset": _serialize_dataset(ds, user=current_user, db=db)}
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Cannot submit dataset for moderation: {exc}") from exc


@app.get("/datasets")
def list_datasets(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    query = db.query(Dataset)

    if current_user.role == "buyer":
        # Buyer sees the approved marketplace, but purchase/download state is
        # calculated per concrete buyer account.
        query = query.filter(or_(Dataset.moderation_status == APPROVED, Dataset.moderation_status.is_(None)))
    elif current_user.role == "seller":
        query = query.filter(or_(
            Dataset.seller_user_id == current_user.id,
            Dataset.seller_address.ilike(current_user.wallet_address),
        ))
    elif current_user.role != "platform":
        query = query.filter(False)
    # platform sees the complete moderation queue and approved marketplace.

    rows = query.order_by(Dataset.created_at.desc()).all()
    return {"items": [_serialize_dataset(ds, user=current_user, db=db) for ds in rows]}


@app.get("/datasets/{dataset_id}")
def get_dataset(dataset_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    ds = db.query(Dataset).filter(Dataset.id == dataset_id).first()
    if not ds:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if current_user.role == "buyer" and not _is_approved(ds):
        raise HTTPException(status_code=404, detail="Dataset not found")
    if current_user.role == "seller" and not _is_dataset_owner(ds, current_user):
        raise HTTPException(status_code=404, detail="Dataset not found")
    return _serialize_dataset(ds, user=current_user, db=db)


@app.post("/datasets/{dataset_id}/ai-preview")
def dataset_ai_preview(
    dataset_id: int,
    payload: ModerationRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    if current_user.role != "platform":
        raise HTTPException(status_code=403, detail="Only platform can run moderation AI preview")
    ds = db.query(Dataset).filter(Dataset.id == dataset_id).first()
    if not ds:
        raise HTTPException(status_code=404, detail="Dataset not found")
    try:
        report = analyze_csv(AnalysisInput(ds.stored_path, title=ds.title, description=ds.description or ""))
        ds.ai_report = report
        ds.ai_score = int(report["quality_score"])
        ds.ai_category = str(report["predicted_category"])
        db.add(TransactionLog(
            kind="moderation_ai_preview",
            tx_hash=_offchain_tx_hash("ai_preview"),
            actor_address=current_user.wallet_address,
            actor_user_id=current_user.id,
            payload={"dataset_id": ds.id, "ai_score": ds.ai_score, "ai_category": ds.ai_category},
        ))
        db.commit()
        db.refresh(ds)
        return {"status": "ok", "dataset": _serialize_dataset(ds, user=current_user, db=db), "report": report}
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"AI preview failed: {exc}") from exc


@app.post("/datasets/{dataset_id}/moderation/approve")
def approve_dataset(
    dataset_id: int,
    payload: ModerationRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    if current_user.role != "platform":
        raise HTTPException(status_code=403, detail="Only platform can approve datasets")
    ds = db.query(Dataset).filter(Dataset.id == dataset_id).first()
    if not ds:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if _is_approved(ds) and ds.onchain_id:
        return {"status": "ok", "dataset": _serialize_dataset(ds, user=current_user, db=db), "already_approved": True}

    try:
        seller_user = None
        if getattr(ds, "seller_user_id", None):
            seller_user = db.query(User).filter(User.id == ds.seller_user_id, User.role == "seller").first()
        metadata_uri = f"datatrust://datasets/{ds.file_hash}"
        if seller_user:
            chain_result = blockchain_service.register_dataset_with_wallet(
                private_key=seller_user.wallet_private_key,
                metadata_uri=metadata_uri,
                file_hash=ds.file_hash,
                price_tokens=Decimal(str(ds.price_tokens)),
                ai_score=int(ds.ai_score),
            )
        else:
            # Compatibility fallback for old local volumes where seller_user_id did not exist yet.
            chain_result = blockchain_service.register_dataset(
                seller_role="seller",
                metadata_uri=metadata_uri,
                file_hash=ds.file_hash,
                price_tokens=Decimal(str(ds.price_tokens)),
                ai_score=int(ds.ai_score),
            )
        ds.onchain_id = chain_result["onchain_id"]
        ds.seller_address = chain_result["seller_address"]
        ds.tx_hash = chain_result["tx_hash"]
        ds.moderation_status = APPROVED
        ds.moderation_note = payload.note or "Одобрено модератором платформы"
        ds.moderator_address = current_user.wallet_address
        ds.moderated_at = datetime.utcnow()
        db.add(TransactionLog(
            kind="dataset_approved_and_registered",
            tx_hash=chain_result["tx_hash"],
            actor_address=current_user.wallet_address,
            actor_user_id=current_user.id,
            payload={
                "dataset_id": ds.id,
                "seller_user_id": getattr(ds, "seller_user_id", None),
                "onchain_id": ds.onchain_id,
                "file_hash": ds.file_hash,
            },
        ))
        db.commit()
        db.refresh(ds)
        return {"status": "ok", "dataset": _serialize_dataset(ds, user=current_user, db=db)}
    except BlockchainUnavailable as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Dataset approval failed: {exc}") from exc


@app.post("/datasets/{dataset_id}/moderation/reject")
def reject_dataset(
    dataset_id: int,
    payload: ModerationRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    if current_user.role != "platform":
        raise HTTPException(status_code=403, detail="Only platform can reject datasets")
    ds = db.query(Dataset).filter(Dataset.id == dataset_id).first()
    if not ds:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if _is_approved(ds) and ds.onchain_id:
        raise HTTPException(status_code=400, detail="Already approved on-chain dataset cannot be rejected")

    ds.moderation_status = REJECTED
    ds.moderation_note = payload.note or "Отклонено модератором платформы"
    ds.moderator_address = current_user.wallet_address
    ds.moderated_at = datetime.utcnow()
    db.add(TransactionLog(
        kind="dataset_rejected_by_moderation",
        tx_hash=_offchain_tx_hash("dataset_rejected"),
        actor_address=current_user.wallet_address,
        actor_user_id=current_user.id,
        payload={"dataset_id": ds.id, "seller_user_id": getattr(ds, "seller_user_id", None), "reason": ds.moderation_note, "file_hash": ds.file_hash},
    ))
    db.commit()
    db.refresh(ds)
    return {"status": "ok", "dataset": _serialize_dataset(ds, user=current_user, db=db)}


@app.post("/datasets/{dataset_id}/purchase")
def purchase_dataset(
    dataset_id: int,
    payload: PurchaseRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    if current_user.role != "buyer":
        raise HTTPException(status_code=400, detail="Only buyer accounts can purchase datasets")
    ds = db.query(Dataset).filter(Dataset.id == dataset_id).first()
    if not ds:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if not _is_approved(ds):
        raise HTTPException(status_code=400, detail="Dataset is waiting for platform moderation")
    if not ds.onchain_id:
        raise HTTPException(status_code=400, detail="Dataset has no on-chain id")
    if _is_dataset_owner(ds, current_user):
        raise HTTPException(status_code=400, detail="Dataset owner cannot buy own dataset")

    existing = db.query(Purchase).filter(
        Purchase.dataset_id == ds.id,
        or_(Purchase.buyer_user_id == current_user.id, Purchase.buyer_address.ilike(current_user.wallet_address)),
    ).first()
    if existing:
        return {"status": "ok", "already_purchased": True, "buyer_address": current_user.wallet_address, "tx_hash": existing.tx_hash}

    try:
        result = blockchain_service.purchase_dataset_with_wallet(
            private_key=current_user.wallet_private_key,
            onchain_id=ds.onchain_id,
        )
        db.add(Purchase(
            dataset_id=ds.id,
            onchain_id=ds.onchain_id,
            buyer_address=result["buyer_address"],
            buyer_user_id=current_user.id,
            tx_hash=result["tx_hash"],
            price_tokens=Decimal(str(result["price_tokens"])),
        ))
        db.add(TransactionLog(
            kind="dataset_purchased",
            tx_hash=result["tx_hash"],
            actor_address=result["buyer_address"],
            actor_user_id=current_user.id,
            payload={
                "dataset_id": ds.id,
                "seller_user_id": getattr(ds, "seller_user_id", None),
                "buyer_user_id": current_user.id,
                "onchain_id": ds.onchain_id,
                "approve_tx_hash": result["approve_tx_hash"],
            },
        ))
        db.commit()
        return {"status": "ok", "already_purchased": False, **result}
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Purchase failed: {exc}") from exc


@app.post("/datasets/{dataset_id}/review")
def review_dataset(
    dataset_id: int,
    payload: ReviewRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    ds = db.query(Dataset).filter(Dataset.id == dataset_id).first()
    if not ds or not ds.onchain_id or not _is_approved(ds):
        raise HTTPException(status_code=404, detail="Dataset not found")
    if current_user.role != "buyer":
        raise HTTPException(status_code=400, detail="Only buyer can review datasets")
    if payload.rating < 1 or payload.rating > 5:
        raise HTTPException(status_code=400, detail="Rating must be from 1 to 5")
    if not _has_dataset_access(ds, user=current_user, db=db):
        raise HTTPException(status_code=403, detail="Buyer can review only purchased datasets")

    previous_rating = _review_rating_from_db(db, ds, current_user)
    if previous_rating is not None:
        return {
            "status": "ok",
            "already_reviewed": True,
            "reviewer_address": current_user.wallet_address,
            "rating": previous_rating,
            "message": "Dataset was already reviewed by this buyer.",
        }

    try:
        if blockchain_service.has_reviewed(onchain_id=ds.onchain_id, address=current_user.wallet_address):
            return {
                "status": "ok",
                "already_reviewed": True,
                "reviewer_address": current_user.wallet_address,
                "rating": None,
                "message": "Dataset was already reviewed on-chain by this buyer.",
            }

        result = blockchain_service.review_dataset_with_wallet(
            private_key=current_user.wallet_private_key,
            onchain_id=ds.onchain_id,
            rating=payload.rating,
        )
        db.add(Review(
            dataset_id=ds.id,
            onchain_id=ds.onchain_id,
            reviewer_address=result["reviewer_address"],
            reviewer_user_id=current_user.id,
            rating=int(payload.rating),
            tx_hash=result["tx_hash"],
        ))
        db.add(TransactionLog(
            kind="dataset_reviewed",
            tx_hash=result["tx_hash"],
            actor_address=result["reviewer_address"],
            actor_user_id=current_user.id,
            payload={"dataset_id": ds.id, "buyer_user_id": current_user.id, "onchain_id": ds.onchain_id, "rating": payload.rating},
        ))
        db.commit()
        return {"status": "ok", "already_reviewed": False, "rating": int(payload.rating), **result}
    except Exception as exc:
        if "already reviewed" in str(exc).lower():
            return {
                "status": "ok",
                "already_reviewed": True,
                "reviewer_address": current_user.wallet_address,
                "rating": _review_rating_from_db(db, ds, current_user),
                "message": "Dataset was already reviewed by this buyer.",
            }
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Review failed: {exc}") from exc


@app.get("/datasets/{dataset_id}/preview")
def preview_dataset(
    dataset_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    ds = db.query(Dataset).filter(Dataset.id == dataset_id).first()
    if not ds:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if not _can_preview_dataset(ds, user=current_user):
        raise HTTPException(status_code=403, detail="Preview is available only for approved datasets or moderator/owner accounts")
    return {"status": "ok", "preview": _dataset_preview_payload(ds)}


@app.get("/datasets/{dataset_id}/download")
def download_dataset(
    dataset_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ds = db.query(Dataset).filter(Dataset.id == dataset_id).first()
    if not ds:
        raise HTTPException(status_code=404, detail="Dataset not found")
    try:
        access = _has_dataset_access(ds, user=current_user, db=db)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Cannot check access: {exc}") from exc
    if not access:
        raise HTTPException(status_code=403, detail="No access for current account.")
    return FileResponse(ds.stored_path, filename=ds.filename, media_type="text/csv")


@app.get("/datasets/{dataset_id}/license")
def download_license(
    dataset_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ds = db.query(Dataset).filter(Dataset.id == dataset_id).first()
    if not ds:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if not getattr(ds, "license_stored_path", None):
        raise HTTPException(status_code=404, detail="License PDF not uploaded")
    if not _can_view_license(ds, user=current_user):
        raise HTTPException(status_code=403, detail="No access to license for current account")
    return FileResponse(
        ds.license_stored_path,
        filename=ds.license_filename or "license.pdf",
        media_type=ds.license_content_type or "application/pdf",
    )


@app.get("/transactions")
def transactions(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    query = db.query(TransactionLog).order_by(TransactionLog.created_at.desc())
    rows = query.limit(200).all()

    if current_user.role == "buyer":
        rows = [row for row in rows if row.actor_user_id == current_user.id or (row.actor_address or "").lower() == current_user.wallet_address.lower()]
    elif current_user.role == "seller":
        owned_dataset_ids = {row.id for row in db.query(Dataset.id).filter(or_(
            Dataset.seller_user_id == current_user.id,
            Dataset.seller_address.ilike(current_user.wallet_address),
        )).all()}
        filtered = []
        for row in rows:
            payload = row.payload or {}
            dataset_id = payload.get("dataset_id")
            if row.actor_user_id == current_user.id or (row.actor_address or "").lower() == current_user.wallet_address.lower():
                filtered.append(row)
            elif dataset_id is not None and int(dataset_id) in owned_dataset_ids:
                filtered.append(row)
        rows = filtered
    # platform sees all rows.

    rows = rows[:50]
    return {
        "items": [
            {
                "id": row.id,
                "kind": row.kind,
                "tx_hash": row.tx_hash,
                "actor_address": row.actor_address,
                "actor_user_id": row.actor_user_id,
                "payload": row.payload,
                "success": row.success,
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ]
    }
