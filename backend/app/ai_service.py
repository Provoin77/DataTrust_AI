import hashlib
import json
import math
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd

# -----------------------------------------------------------------------------
# DataTrust AI v10 inference service
# -----------------------------------------------------------------------------
# The module combines transparent rule-based checks with the trained models from
# datatrust_ai_models_v10.zip:
# - dataset_type_model.joblib    -> dataset type classification
# - price_model.joblib           -> recommended price in DTAI
# - ml_readiness_model.joblib    -> ready / needs_cleaning / poor
#
# v10 adds important backend post-processing for separating:
# - dataset_type = text
# - dataset_type = ml_classification
#
# In this project these are not the same thing:
# - text/review/title + label      -> dataset_type=text, ML task may be classification;
# - feature_0/feature_1 + target   -> dataset_type=ml_classification.
# -----------------------------------------------------------------------------

EXPECTED_LABELS = [
    "finance",
    "medical",
    "ecommerce",
    "text",
    "geospatial",
    "iot",
    "ml_classification",
    "tabular_general",
]

DOMAIN_LABELS = ["finance", "medical", "ecommerce", "text", "geospatial", "iot"]

PII_PATTERNS = {
    "email": r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
    # Strict phone pattern: requires separators or an international prefix.
    "phone": r"(?:\+\d{1,3}[\s\-]?)?(?:\(?\d{3}\)?[\s\-])\d{3}[\s\-]\d{2,4}[\s\-]\d{2,4}",
    "ip": r"(?:\d{1,3}\.){3}\d{1,3}",
    # Credit-card-like value only in a separated format. This avoids most false
    # positives on normal numeric columns.
    "credit_card_like": r"\b(?:\d{4}[ -]){3}\d{4}\b",
    "passport_like": r"\b\d{4}\s?\d{6}\b",
}

PII_COLUMN_KEYWORDS = [
    "email", "phone", "mobile", "tel", "passport", "ssn",
    "first_name", "last_name", "full_name", "customer_name", "patient_name", "person_name",
    "surname", "address", "street", "zip", "dob", "birth", "ip", "card", "iban", "account", "customer_id",
]

# Exact column names common in public fraud/medical demos. They are separated
# from substring keywords so columns like last_order_days are not treated as PII.
PII_EXACT_COLUMN_NAMES = {
    "first", "last", "fname", "lname", "name", "street", "zip", "zipcode",
    "postal_code", "dob", "date_of_birth", "birth_date", "cc_num", "card_number",
}

# Important v10 idea: generic target/label/class must not automatically beat
# medical/finance/ecommerce/text. ml_classification should represent generic
# tabular ML datasets, not every labeled dataset.
CATEGORY_HINTS = {
    "finance": [
        "amount", "amt", "transaction", "trans_num", "payment", "merchant", "card", "cc_num",
        "card_number", "credit_card", "is_fraud", "fraud_", "balance", "credit", "debit", "loan",
        "stock", "price", "bank", "fraud", "ticker", "volume", "default", "invoice", "currency",
        "fee", "settlement", "income", "debt",
    ],
    "medical": [
        "patient", "diagnosis", "diagnose", "disease", "symptom", "symptoms", "treatment", "therapy",
        "clinical", "clinic", "doctor", "hospital", "medical", "healthcare", "health", "blood",
        "pressure", "systolic", "diastolic", "bp", "glucose", "cholesterol", "bmi", "heart",
        "heart_rate", "fever", "cough", "shortness", "breath", "severity", "outcome", "lab",
        "admission", "discharge", "medication", "diabetes", "hypertension", "pneumonia", "asthma",
        "migraine", "anemia", "gastritis", "arthritis",
    ],
    "ecommerce": [
        "order", "product", "sku", "cart", "purchase", "delivery", "churn", "subscription", "review",
        "sales", "rating", "returned", "buyer", "checkout", "coupon", "shop", "verified_purchase",
        "helpful_votes",
    ],
    "text": [
        "text", "sentence", "article", "news", "comment", "tokens", "language", "title", "topic",
        "document", "paragraph", "corpus", "abstract", "summary", "content", "body", "review_text",
        "comment_text", "response_text", "headline", "story", "wiki", "prompt", "question", "answer",
        "translation", "nlp", "language_model", "large_language_model", "llm", "chatgpt",
    ],
    "geospatial": [
        "latitude", "longitude", "lat", "lon", "long", "gps", "coordinate", "city", "country", "map",
        "route", "region", "location", "distance", "geo", "spatial",
    ],
    "iot": [
        "sensor", "temperature", "humidity", "pressure", "vibration", "telemetry", "timestamp", "machine",
        "device", "current", "flow", "anomaly", "rms", "amp",
    ],
    "ml_classification": [
        "feature_", "x_", "metric_", "predictor_", "target_label", "class_label",
        "synthetic_classification", "x_train", "y_train", "train_split", "fold_id",
    ],
    "tabular_general": [
        "record", "attribute", "table", "csv", "numeric", "categorical", "status", "value", "department",
    ],
}

TEXT_COLUMN_KEYWORDS = [
    "text", "title", "article", "body", "content", "abstract", "review", "comment", "summary",
    "prompt", "response", "question", "answer", "sentence", "paragraph", "document", "headline", "story",
]

TARGET_COLUMN_NAMES = {
    "label", "labels", "target", "class", "y", "category", "sentiment", "is_fraud",
    "target_label", "class_label", "label_text", "disease_target", "readmission_label",
}

STOP_TOKENS = set("the and for with from this that data dataset value values true false none nan unknown".split())

READINESS_ORDER = {
    "ready": 0,
    "needs_cleaning": 1,
    "poor": 2,
}


@dataclass
class AnalysisInput:
    file_path: str
    title: str = ""
    description: str = ""


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return "0x" + digest.hexdigest()


def _safe_float(value: Any) -> float:
    try:
        if value is None or pd.isna(value):
            return 0.0
        return float(value)
    except Exception:
        return 0.0


def _clean_float(value: Any, digits: int = 4) -> float:
    return round(_safe_float(value), digits)


def normalize_token(text: Any) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", str(text).lower()).strip("_")


def is_target_like_column(token: str) -> bool:
    if token in TARGET_COLUMN_NAMES:
        return True
    if token.startswith("target_") or token.endswith("_target"):
        return True
    if token.startswith("label_") or token.endswith("_label"):
        return True
    if token.startswith("class_") or token.endswith("_class"):
        return True
    return False


def count_text_signal_columns(col_tokens: list[str]) -> int:
    return sum(1 for token in col_tokens if any(keyword in token for keyword in TEXT_COLUMN_KEYWORDS))


def count_feature_like_columns(col_tokens: list[str]) -> int:
    prefixes = ("feature_", "x_", "metric_", "predictor_")
    return sum(1 for token in col_tokens if token.startswith(prefixes))


def safe_string_sample(series: pd.Series, n: int = 10, max_len: int = 80) -> str:
    try:
        values = series.dropna().astype(str).head(n).tolist()
        return " ".join(v[:max_len] for v in values)
    except Exception:
        return ""


def infer_column_role(col_name: Any, series: pd.Series) -> str:
    name = str(col_name).lower()
    if any(k in name for k in ["lat", "latitude", "lon", "long", "longitude", "gps"]):
        return "geo_coordinate"
    if any(k in name for k in PII_COLUMN_KEYWORDS):
        return "pii_name_hint"
    if pd.api.types.is_datetime64_any_dtype(series):
        return "datetime"
    if pd.api.types.is_numeric_dtype(series):
        return "numeric"
    nunique = series.nunique(dropna=True)
    if nunique <= 20:
        return "categorical"
    avg_len = series.dropna().astype(str).str.len().mean()
    if pd.notna(avg_len) and avg_len > 40:
        return "long_text"
    return "text"


def detect_strong_text_structure(col_tokens: list[str], text_ratio: float, n_cols: int, role_counts: dict[str, Any]) -> bool:
    """v10 structural rule: text/title/review/body + few columns/much text => dataset_type=text.

    Even if a labeled text dataset has label/target, its marketplace category is
    still text; the ML task can be classification separately.
    """
    text_signal_cols = count_text_signal_columns(col_tokens)
    feature_cols = count_feature_like_columns(col_tokens)
    long_text_roles = int(role_counts.get("long_text", 0))
    text_roles = int(role_counts.get("text", 0))

    if feature_cols >= 3:
        return False

    if text_signal_cols >= 1 and (text_ratio >= 0.45 or n_cols <= 5):
        return True

    if long_text_roles >= 1 and n_cols <= 6:
        return True

    if text_signal_cols >= 2 and (long_text_roles + text_roles) >= 1:
        return True

    return False


def detect_strong_finance_structure(col_tokens: list[str], sample_text: str) -> bool:
    """Detect finance/payment/fraud datasets even when they contain geo columns.

    Public credit-card-fraud datasets often contain customer/merchant latitude,
    longitude, city, state and zip. Those coordinates are auxiliary transaction
    attributes, not the main dataset domain. If card/transaction/fraud/payment
    signals are present, finance should win over geospatial.
    """
    token_set = set(col_tokens)
    joined = " ".join(col_tokens + [sample_text]).lower()

    card_signals = {
        "cc_num", "card_number", "credit_card", "credit_card_number",
        "cardholder", "card_holder", "card_id",
    }
    transaction_signals = {
        "trans_num", "transaction_id", "transaction", "transaction_amount",
        "merchant", "amt", "amount", "payment", "purchase_amount",
    }
    fraud_signals = {"is_fraud", "fraud", "fraud_label", "fraudulent"}

    has_card = bool(token_set.intersection(card_signals)) or "credit_card_like" in joined
    has_transaction = bool(token_set.intersection(transaction_signals)) or "merchant" in joined
    has_fraud = bool(token_set.intersection(fraud_signals)) or "fraud" in joined
    has_money = "amt" in token_set or "amount" in token_set or "price" in token_set or "currency" in token_set

    return (has_card and (has_transaction or has_fraud or has_money)) or (has_transaction and has_fraud and has_money)


def detect_generic_ml_classification_structure(
    col_tokens: list[str],
    numeric_ratio: float,
    text_ratio: float,
    n_cols: int,
    hint_scores: dict[str, int],
) -> bool:
    """Generic ml_classification = feature table + target, without strong domain signals."""
    feature_cols = count_feature_like_columns(col_tokens)
    target_cols = sum(1 for token in col_tokens if is_target_like_column(token))
    strongest_domain_score = max([hint_scores.get(label, 0) for label in DOMAIN_LABELS] + [0])

    if feature_cols >= 4 and target_cols >= 1:
        return True

    if feature_cols >= 6:
        return True

    if target_cols >= 1 and numeric_ratio >= 0.55 and text_ratio <= 0.35 and n_cols >= 6 and strongest_domain_score < 3:
        return True

    return False


def detect_pii(df: pd.DataFrame, sample_rows: int = 300) -> dict[str, Any]:
    findings: dict[str, Any] = {}
    sample = df.head(sample_rows).copy()

    suspicious_cols: list[str] = []
    false_positive_column_names = {
        "card_present", "card_flag", "has_card", "credit_score",
        "patient_id_hash", "record_id", "sample_id", "device_id", "order_id",
    }
    for col in df.columns:
        col_low = str(col).lower()
        if col_low in false_positive_column_names:
            continue
        if col_low in PII_EXACT_COLUMN_NAMES or any(k in col_low for k in PII_COLUMN_KEYWORDS):
            suspicious_cols.append(str(col))

    # Search patterns cell-by-cell, not in one giant concatenated string. This
    # prevents false phones/cards assembled from adjacent rows.
    text_like_cols = []
    for col in sample.columns:
        col_low = str(col).lower()
        is_datetime_like = pd.api.types.is_datetime64_any_dtype(sample[col]) or any(k in col_low for k in ["date", "time", "timestamp"])
        if is_datetime_like and str(col) not in suspicious_cols:
            continue
        if (not pd.api.types.is_numeric_dtype(sample[col])) or (str(col) in suspicious_cols):
            text_like_cols.append(col)

    pattern_counts = {name: 0 for name in PII_PATTERNS}
    checked_values = 0
    for col in text_like_cols[:40]:
        values = sample[col].dropna().astype(str).head(250).tolist()
        for value in values:
            text_value = value[:300]
            checked_values += 1
            for name, pattern in PII_PATTERNS.items():
                if re.search(pattern, text_value):
                    pattern_counts[name] += 1
        if checked_values > 5000:
            break

    for name, cnt in pattern_counts.items():
        if cnt > 0:
            findings[name] = min(int(cnt), 100)

    if suspicious_cols:
        findings["suspicious_column_names"] = suspicious_cols[:25]

    return findings


def _pii_count(pii_findings: dict[str, Any]) -> int:
    total = 0
    for value in pii_findings.values():
        total += len(value) if isinstance(value, list) else int(value)
    return int(total)


def _pii_report(pii_findings: dict[str, Any]) -> dict[str, Any]:
    pii_count = _pii_count(pii_findings)
    pii_columns = [
        {"column": str(col), "reason": "suspicious_column_name"}
        for col in pii_findings.get("suspicious_column_names", [])
    ]
    pii_patterns = [
        {"pattern": key, "matches": int(value)}
        for key, value in pii_findings.items()
        if key != "suspicious_column_names" and isinstance(value, (int, float, np.integer, np.floating))
    ]
    if pii_count >= 8:
        risk_level = "high"
    elif pii_count > 0:
        risk_level = "medium"
    else:
        risk_level = "low"
    return {
        "has_pii_risk": pii_count > 0,
        "pii_risk_level": risk_level,
        "pii_columns": pii_columns,
        "pii_patterns": pii_patterns,
        "pii_findings": pii_findings,
        "pii_count": pii_count,
    }


def calc_outlier_ratio(df: pd.DataFrame, numeric_cols: list[Any]) -> float:
    if not numeric_cols:
        return 0.0
    outlier_flags = []
    for col in numeric_cols[:30]:
        s = pd.to_numeric(df[col], errors="coerce").dropna()
        if len(s) < 30:
            continue
        q1, q3 = s.quantile(0.25), s.quantile(0.75)
        iqr = q3 - q1
        if iqr <= 0 or pd.isna(iqr):
            continue
        lower, upper = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        outlier_flags.append(float(((s < lower) | (s > upper)).mean()))
    return float(np.mean(outlier_flags)) if outlier_flags else 0.0


def _target_imbalance(df: pd.DataFrame) -> dict[str, Any]:
    candidates = [c for c in df.columns if normalize_token(c) in {"target", "label", "class", "y", "category"}]
    if not candidates:
        return {"detected": False, "column": None, "imbalance_ratio": 0.0, "warning": None}

    col = candidates[0]
    value_counts = df[col].dropna().value_counts(normalize=True)
    if value_counts.empty or len(value_counts) < 2:
        return {"detected": True, "column": str(col), "imbalance_ratio": 1.0, "warning": "target column has one class or no valid values"}
    max_share = float(value_counts.iloc[0])
    warning = "class imbalance detected" if max_share > 0.75 else None
    return {"detected": True, "column": str(col), "imbalance_ratio": round(max_share, 4), "warning": warning}


def calculate_hint_scores(col_tokens: list[str], sample_text: str, source_name: str = "unknown") -> dict[str, int]:
    # Do not use source_name/repo as model feature: otherwise the model can
    # memorize HF repository names and get artificial confidence.
    all_profile_words = (" ".join(col_tokens) + " " + sample_text).lower()
    hint_scores: dict[str, int] = {}
    for label, hints in CATEGORY_HINTS.items():
        score = 0
        for hint in hints:
            hint_norm = normalize_token(hint)
            if hint_norm == "feature_":
                score += sum(1 for token in col_tokens if token.startswith("feature_"))
            elif hint_norm in all_profile_words:
                score += 1
        hint_scores[label] = int(score)

    feature_cols = sum(1 for token in col_tokens if token.startswith("feature_"))
    if feature_cols >= 5:
        hint_scores["ml_classification"] += min(8, feature_cols)
    else:
        hint_scores["ml_classification"] = max(0, hint_scores["ml_classification"] - 2)

    return hint_scores


def build_dataset_profile(df: pd.DataFrame, source_name: str = "uploaded_csv") -> dict[str, Any]:
    df = df.copy()

    # Parse date-like columns carefully. We only use this for profiling.
    for col in df.columns[:80]:
        if df[col].dtype == "object" and any(k in str(col).lower() for k in ["date", "time", "timestamp"]):
            try:
                converted = pd.to_datetime(df[col], errors="coerce")
                if converted.notna().mean() > 0.6:
                    df[col] = converted
            except Exception:
                pass

    n_rows, n_cols = df.shape
    total_cells = max(n_rows * max(n_cols, 1), 1)

    missing_ratio = float(df.isna().sum().sum() / total_cells)
    duplicate_ratio = float(df.duplicated().sum() / max(n_rows, 1))

    numeric_cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]
    text_cols = [c for c in df.columns if not pd.api.types.is_numeric_dtype(df[c])]
    datetime_cols = [c for c in df.columns if pd.api.types.is_datetime64_any_dtype(df[c])]

    numeric_ratio = len(numeric_cols) / max(n_cols, 1)
    text_ratio = len(text_cols) / max(n_cols, 1)
    datetime_ratio = len(datetime_cols) / max(n_cols, 1)

    constant_cols = [c for c in df.columns if df[c].nunique(dropna=True) <= 1]
    high_cardinality_cols = [
        c for c in df.columns
        if n_rows > 50 and df[c].nunique(dropna=True) / max(n_rows, 1) > 0.82
    ]

    pii_findings = detect_pii(df)
    pii_count = _pii_count(pii_findings)
    outlier_ratio = calc_outlier_ratio(df, numeric_cols)

    roles = []
    for col in list(df.columns)[:100]:
        try:
            roles.append(infer_column_role(col, df[col]))
        except Exception:
            roles.append("unknown")
    role_counts = pd.Series(roles).value_counts().to_dict() if roles else {}

    col_tokens = [normalize_token(c) for c in df.columns]
    col_tokens = [token for token in col_tokens if token and token not in STOP_TOKENS]
    col_text = " ".join(col_tokens[:160])

    target_like_cols = [token for token in col_tokens if is_target_like_column(token)]
    feature_like_cols_count = count_feature_like_columns(col_tokens)
    text_signal_cols_count = count_text_signal_columns(col_tokens)

    sample_text_parts = []
    for col in text_cols[:10]:
        sample_text_parts.append(safe_string_sample(df[col], n=8, max_len=80))
    sample_text = normalize_token(" ".join(sample_text_parts))[:1800]

    hint_scores = calculate_hint_scores(col_tokens, sample_text, source_name=source_name)

    strong_finance_structure = detect_strong_finance_structure(col_tokens, sample_text)

    strong_text_structure = detect_strong_text_structure(
        col_tokens=col_tokens,
        text_ratio=text_ratio,
        n_cols=n_cols,
        role_counts=role_counts,
    )
    generic_ml_structure = detect_generic_ml_classification_structure(
        col_tokens=col_tokens,
        numeric_ratio=numeric_ratio,
        text_ratio=text_ratio,
        n_cols=n_cols,
        hint_scores=hint_scores,
    )

    # Credit-card / payment fraud datasets can contain many geo columns
    # (lat/long/city/zip). Finance should remain the main marketplace category.
    if strong_finance_structure:
        hint_scores["finance"] = hint_scores.get("finance", 0) + 12
        hint_scores["geospatial"] = max(0, hint_scores.get("geospatial", 0) - 3)

    # v10: explicit text structure strengthens text and suppresses generic ML.
    # This fixes text/title datasets about AI/ML and review classification datasets with label columns.
    if strong_text_structure:
        hint_scores["text"] = hint_scores.get("text", 0) + 10
        hint_scores["ml_classification"] = max(0, hint_scores.get("ml_classification", 0) - 6)

    # And vice versa: generic ml_classification is strengthened only for feature/target tables.
    if generic_ml_structure and not strong_text_structure:
        hint_scores["ml_classification"] = hint_scores.get("ml_classification", 0) + 10

    # Rule-based quality score: transparent 0..100 metric.
    quality_score = 100.0
    quality_score -= missing_ratio * 38
    quality_score -= duplicate_ratio * 26
    quality_score -= (len(constant_cols) / max(n_cols, 1)) * 10
    quality_score -= (len(high_cardinality_cols) / max(n_cols, 1)) * 6
    quality_score -= outlier_ratio * 8
    quality_score -= min(pii_count, 15) * 1.2
    if n_rows < 100:
        quality_score -= 12
    if n_cols < 2:
        quality_score -= 18
    quality_score = float(np.clip(quality_score, 0, 100))

    shape_bucket = "small" if n_rows < 300 else "medium" if n_rows < 3000 else "large"
    width_bucket = "narrow" if n_cols < 8 else "normal_width" if n_cols < 40 else "wide"

    profile_tokens = [
        f"shape_{shape_bucket}",
        f"width_{width_bucket}",
        f"rows_{n_rows}",
        f"cols_{n_cols}",
        f"numeric_ratio_{round(numeric_ratio, 2)}",
        f"text_ratio_{round(text_ratio, 2)}",
        f"datetime_ratio_{round(datetime_ratio, 2)}",
        f"missing_{round(missing_ratio, 2)}",
        f"duplicates_{round(duplicate_ratio, 2)}",
        f"quality_{int(quality_score // 10) * 10}",
    ]

    if strong_finance_structure:
        profile_tokens.extend(["structure_finance_payment_fraud", "rule_preferred_finance"])
        profile_tokens.extend(["domain_finance"] * 5)
    if strong_text_structure:
        profile_tokens.extend(["structure_text_dataset", "rule_preferred_text"])
        profile_tokens.extend(["domain_text"] * 4)
    if generic_ml_structure and not strong_text_structure:
        profile_tokens.extend(["structure_generic_ml_classification", "rule_preferred_ml_classification"])
        profile_tokens.extend(["domain_ml_classification"] * 4)
    if target_like_cols:
        profile_tokens.append("has_target_like_columns")
    if feature_like_cols_count:
        profile_tokens.append(f"feature_like_cols_{feature_like_cols_count}")
    if text_signal_cols_count:
        profile_tokens.append(f"text_signal_cols_{text_signal_cols_count}")

    for role, cnt in role_counts.items():
        profile_tokens.append(f"role_{role}_{cnt}")

    for label, score in hint_scores.items():
        if score > 0:
            profile_tokens.append(f"hint_{label}_{score}")
            profile_tokens.extend([f"domain_{label}"] * min(2, score))

    top_domain = max(DOMAIN_LABELS, key=lambda label: hint_scores.get(label, 0))
    top_domain_score = hint_scores.get(top_domain, 0)
    if top_domain_score >= 3:
        profile_tokens.extend([f"strong_domain_{top_domain}"] * min(3, max(1, top_domain_score // 3)))

    profile_tokens.append("columns " + col_text)
    if sample_text:
        profile_tokens.append("sample_text " + sample_text)

    return {
        "source_name": source_name,
        "n_rows": int(n_rows),
        "n_cols": int(n_cols),
        "numeric_columns": int(len(numeric_cols)),
        "text_columns": int(len(text_cols)),
        "datetime_columns": int(len(datetime_cols)),
        "missing_ratio": missing_ratio,
        "duplicate_ratio": duplicate_ratio,
        "numeric_ratio": numeric_ratio,
        "text_ratio": text_ratio,
        "datetime_ratio": datetime_ratio,
        "constant_cols_ratio": len(constant_cols) / max(n_cols, 1),
        "high_cardinality_cols_ratio": len(high_cardinality_cols) / max(n_cols, 1),
        "outlier_ratio": outlier_ratio,
        "pii_count": int(pii_count),
        "pii_findings": pii_findings,
        "quality_score": quality_score,
        "hint_scores": hint_scores,
        "strong_finance_structure": bool(strong_finance_structure),
        "strong_text_structure": bool(strong_text_structure),
        "generic_ml_structure": bool(generic_ml_structure),
        "target_like_columns": target_like_cols[:30],
        "feature_like_cols_count": int(feature_like_cols_count),
        "text_signal_cols_count": int(text_signal_cols_count),
        "profile_text": " ".join(profile_tokens),
    }


def _rule_category_scores(profile: dict[str, Any], title: str = "", description: str = "") -> dict[str, float]:
    user_text = f"{title} {description}".lower()
    profile_text = str(profile.get("profile_text", "")).lower()
    scores = {label: float(score) for label, score in (profile.get("hint_scores") or {}).items()}
    for label, hints in CATEGORY_HINTS.items():
        user_hits = sum(1 for hint in hints if normalize_token(hint) in normalize_token(user_text))
        profile_hits = sum(1 for hint in hints if normalize_token(hint) in profile_text)
        explicit_label_bonus = 3 if label.replace("_", " ") in user_text or label in user_text else 0
        scores[label] = scores.get(label, 0.0) + user_hits * 3.0 + profile_hits * 0.5 + explicit_label_bonus
    return scores


def _rule_category_from_profile(profile: dict[str, Any], title: str = "", description: str = "") -> str:
    scores = _rule_category_scores(profile, title, description)
    best_label = max(scores, key=scores.get) if scores else "tabular_general"
    return best_label if scores.get(best_label, 0) > 0 else "tabular_general"


def postprocess_dataset_type(profile: dict[str, Any], raw_prediction: str) -> str:
    """v10 business post-processing for dataset type.

    Dataset type and ML task are different things:
    - text/review/title + label => dataset_type=text, ML task could be classification;
    - product/order/review/rating => ecommerce, even if review_text is present;
    - generic feature_* + target table => dataset_type=ml_classification.
    """
    pred = str(raw_prediction)
    hint_scores = profile.get("hint_scores", {}) or {}

    # First protect strong finance/payment/fraud structure. Such datasets often
    # contain auxiliary geo columns (lat/long/city/zip), but the domain is finance.
    if profile.get("strong_finance_structure", False):
        return "finance"

    # Protect strong non-text domains. Example: product_title + review_text
    # + rating + order_id is ecommerce, not merely text. Geospatial is handled
    # more carefully because many finance/ecommerce datasets contain addresses.
    protected_domains = ["medical", "ecommerce", "iot"]
    best_protected = max(protected_domains, key=lambda label: hint_scores.get(label, 0))
    if int(hint_scores.get(best_protected, 0)) >= 4:
        return best_protected

    # Geospatial wins only if it is clearly stronger than finance/ecommerce/medical.
    if int(hint_scores.get("geospatial", 0)) >= 5:
        competing = max(int(hint_scores.get(x, 0)) for x in ["finance", "medical", "ecommerce"])
        if int(hint_scores.get("geospatial", 0)) >= competing + 2:
            return "geospatial"

    if profile.get("strong_text_structure", False):
        return "text"

    if profile.get("generic_ml_structure", False) and pred in ["text", "tabular_general", "ml_classification"]:
        return "ml_classification"

    return pred


def readiness_rule(row: dict[str, Any] | pd.Series) -> str:
    q = float(row["quality_score"])
    if int(row["n_rows"]) < 50 or int(row["n_cols"]) < 2:
        return "poor"
    if float(row["missing_ratio"]) > 0.38 or float(row["duplicate_ratio"]) > 0.30 or q < 68:
        return "poor"
    if q >= 84 and float(row["missing_ratio"]) < 0.12 and float(row["duplicate_ratio"]) < 0.12 and int(row["pii_count"]) == 0:
        return "ready"
    return "needs_cleaning"


def combine_rule_and_model_readiness(rule_value: str, model_value: str) -> str:
    """Safe business logic: final readiness cannot be better than rule-readiness."""
    if rule_value not in READINESS_ORDER:
        rule_value = "needs_cleaning"
    if model_value not in READINESS_ORDER:
        model_value = "needs_cleaning"
    return rule_value if READINESS_ORDER[rule_value] >= READINESS_ORDER[model_value] else model_value


def business_price_formula_dtai(row: dict[str, Any] | pd.Series) -> float:
    category_multiplier = {
        "finance": 1.35,
        "medical": 1.42,
        "ecommerce": 1.18,
        "text": 0.95,
        "geospatial": 1.25,
        "iot": 1.32,
        "ml_classification": 1.12,
        "tabular_general": 0.88,
    }
    readiness_multiplier = {"ready": 1.12, "needs_cleaning": 0.92, "poor": 0.55}
    readiness = readiness_rule(row)
    label = str(row.get("label", "tabular_general"))

    size_component = math.log10(max(float(row["n_rows"]), 1) + 10) * 105
    width_component = math.log2(max(float(row["n_cols"]), 1) + 2) * 38
    quality_factor = 0.50 + float(row["quality_score"]) / 100.0
    pii_penalty = 1.0 - min(0.28, int(row["pii_count"]) * 0.025)
    outlier_penalty = 1.0 - min(0.18, float(row.get("outlier_ratio", 0)) * 0.7)

    raw_price = (65 + size_component + width_component)
    raw_price *= category_multiplier.get(label, 1.0)
    raw_price *= quality_factor
    raw_price *= readiness_multiplier[readiness]
    raw_price *= pii_penalty
    raw_price *= outlier_penalty
    clipped = float(np.clip(raw_price, 35, 2500))
    return float(round(clipped / 5) * 5)


def _model_dir() -> Path:
    if os.getenv("AI_MODEL_DIR"):
        return Path(os.environ["AI_MODEL_DIR"])
    if os.getenv("AI_MODEL_PATH"):
        return Path(os.environ["AI_MODEL_PATH"]).parent
    return Path(__file__).resolve().parent / "ai_models"


@lru_cache(maxsize=1)
def _load_models() -> dict[str, Any]:
    model_dir = _model_dir()
    paths = {
        "dataset_type": model_dir / "dataset_type_model.joblib",
        "price": model_dir / "price_model.joblib",
        "readiness": model_dir / "ml_readiness_model.joblib",
        "manifest": model_dir / "model_manifest.json",
    }

    models: dict[str, Any] = {
        "model_dir": str(model_dir),
        "dataset_type": None,
        "price": None,
        "readiness": None,
        "manifest": None,
        "load_errors": [],
    }

    for key in ["dataset_type", "price", "readiness"]:
        path = paths[key]
        if not path.exists():
            models["load_errors"].append(f"missing: {path}")
            continue
        try:
            models[key] = joblib.load(path)
        except Exception as exc:
            models["load_errors"].append(f"{path.name}: {type(exc).__name__}: {exc}")

    if paths["manifest"].exists():
        try:
            models["manifest"] = json.loads(paths["manifest"].read_text(encoding="utf-8"))
        except Exception as exc:
            models["load_errors"].append(f"model_manifest.json: {type(exc).__name__}: {exc}")

    return models


def _prediction_confidence(model: Any, texts: list[str]) -> float | None:
    try:
        if hasattr(model, "predict_proba"):
            proba = model.predict_proba(texts)
            return float(np.max(proba[0]))
        clf = getattr(model, "named_steps", {}).get("clf", None)
        if clf is not None and hasattr(clf, "decision_function"):
            scores = model.decision_function(texts)
            scores = np.array(scores).reshape(1, -1)
            exp_scores = np.exp(scores - scores.max(axis=1, keepdims=True))
            pseudo_proba = exp_scores / exp_scores.sum(axis=1, keepdims=True)
            return float(np.max(pseudo_proba[0]))
    except Exception:
        pass
    return None


def _profile_features(profile: dict[str, Any], label: str, include_readiness_rule: bool = False) -> pd.DataFrame:
    data = {
        "label": label,
        "n_rows": profile["n_rows"],
        "n_cols": profile["n_cols"],
        "missing_ratio": profile["missing_ratio"],
        "duplicate_ratio": profile["duplicate_ratio"],
        "numeric_ratio": profile["numeric_ratio"],
        "text_ratio": profile["text_ratio"],
        "datetime_ratio": profile["datetime_ratio"],
        "constant_cols_ratio": profile["constant_cols_ratio"],
        "high_cardinality_cols_ratio": profile["high_cardinality_cols_ratio"],
        "outlier_ratio": profile["outlier_ratio"],
        "pii_count": profile["pii_count"],
        "quality_score": profile["quality_score"],
    }
    if include_readiness_rule:
        data["readiness_rule"] = readiness_rule(data)
        ordered = [
            "label", "readiness_rule", "n_rows", "n_cols", "missing_ratio", "duplicate_ratio",
            "numeric_ratio", "text_ratio", "datetime_ratio", "constant_cols_ratio",
            "high_cardinality_cols_ratio", "outlier_ratio", "pii_count", "quality_score",
        ]
    else:
        ordered = [
            "label", "n_rows", "n_cols", "missing_ratio", "duplicate_ratio",
            "numeric_ratio", "text_ratio", "datetime_ratio", "constant_cols_ratio",
            "high_cardinality_cols_ratio", "outlier_ratio", "pii_count", "quality_score",
        ]
    return pd.DataFrame([{k: data[k] for k in ordered}])


def _recommendations(profile: dict[str, Any], pii_info: dict[str, Any], imbalance: dict[str, Any], readiness: str) -> list[str]:
    recs: list[str] = []
    if profile["missing_ratio"] > 0.15:
        recs.append("Снизить количество пропусков или добавить описание стратегии заполнения.")
    if profile["duplicate_ratio"] > 0.05:
        recs.append("Удалить или объяснить дублирующиеся строки перед публикацией.")
    if profile["outlier_ratio"] > 0.08:
        recs.append("Проверить числовые выбросы: часть значений может быть ошибочной.")
    if pii_info["has_pii_risk"]:
        recs.append("Проверить и обезличить потенциальные персональные данные перед продажей.")
    if imbalance.get("warning"):
        recs.append("Добавить предупреждение о дисбалансе классов или сбалансировать выборку.")
    if profile["n_rows"] < 300:
        recs.append("Увеличить число строк: маленькие датасеты хуже подходят для обучения моделей.")
    if profile["n_cols"] < 2:
        recs.append("Добавить признаки: один столбец почти не даёт ML-ценности.")
    if readiness == "needs_cleaning" and not recs:
        recs.append("Датасет полезный, но перед продажей желательно провести дополнительную очистку и описание признаков.")
    if readiness == "poor" and not recs:
        recs.append("Датасет требует доработки перед публикацией: качество ниже желательного уровня.")
    if not recs:
        recs.append("Датасет выглядит пригодным для публикации. Рекомендуется добавить подробное описание признаков.")
    return recs


def analyze_csv(input_data: AnalysisInput) -> dict[str, Any]:
    df = pd.read_csv(input_data.file_path, low_memory=False)
    if df.empty:
        raise ValueError("CSV file is empty")

    profile = build_dataset_profile(df, source_name=Path(input_data.file_path).name)
    pii_info = _pii_report(profile["pii_findings"])
    imbalance = _target_imbalance(df)
    models = _load_models()

    rule_scores = _rule_category_scores(profile, input_data.title, input_data.description)
    raw_rule_category = _rule_category_from_profile(profile, input_data.title, input_data.description)
    rule_category = postprocess_dataset_type(profile, raw_rule_category)
    raw_model_category = None
    category = rule_category
    type_confidence = None
    model_used_parts = ["rules"]

    dataset_type_model = models.get("dataset_type")
    if dataset_type_model is not None:
        try:
            # v10 model was validated on profile_text. Title/description are still
            # used by the rule score, but not injected directly into the ML vector.
            descriptor = profile["profile_text"]
            raw_model_category = str(dataset_type_model.predict([descriptor])[0])
            model_category = postprocess_dataset_type(profile, raw_model_category)
            type_confidence = _prediction_confidence(dataset_type_model, [descriptor])

            # If confidence is low and rules strongly indicate another domain,
            # prefer the safer rule; otherwise use model prediction after v10 postprocessing.
            best_rule_score = float(rule_scores.get(rule_category, 0.0))
            model_rule_score = float(rule_scores.get(model_category, 0.0))
            if type_confidence is not None and type_confidence < 0.35 and best_rule_score >= model_rule_score + 1.0:
                category = rule_category
                model_used_parts.append("dataset_type_rule_override_low_confidence")
            else:
                category = model_category
                model_used_parts.append("dataset_type_model_v10")
        except Exception as exc:
            print(f"[ai] Dataset type model failed, fallback to rules: {exc}")

    rule_profile = dict(profile)
    rule_profile["label"] = category
    rule_readiness = readiness_rule(rule_profile)

    # Price prediction: trained model first, transparent formula as fallback.
    recommended_price = business_price_formula_dtai(rule_profile)
    price_model = models.get("price")
    if price_model is not None:
        try:
            price_features = _profile_features(profile, category, include_readiness_rule=True)
            recommended_price = float(price_model.predict(price_features)[0])
            recommended_price = float(np.clip(recommended_price, 30, 2600))
            model_used_parts.append("price_model_v10")
        except Exception as exc:
            print(f"[ai] Price model failed, fallback to business formula: {exc}")

    # Readiness prediction: trained model first, then conservative rule/model merge.
    ml_readiness = rule_readiness
    model_readiness_raw = None
    readiness_model = models.get("readiness")
    if readiness_model is not None:
        try:
            ready_features = _profile_features(profile, category, include_readiness_rule=False)
            model_readiness_raw = str(readiness_model.predict(ready_features)[0])
            ml_readiness = combine_rule_and_model_readiness(rule_readiness, model_readiness_raw)
            model_used_parts.append("ml_readiness_model_v10")
        except Exception as exc:
            print(f"[ai] Readiness model failed, fallback to readiness rules: {exc}")

    load_errors = models.get("load_errors") or []
    if load_errors and len(model_used_parts) == 1:
        model_used = "rules_fallback"
    else:
        model_used = "+".join(model_used_parts)

    report = {
        "rows": int(profile["n_rows"]),
        "columns": int(profile["n_cols"]),
        "numeric_columns": int(profile["numeric_columns"]),
        "text_columns": int(profile["text_columns"]),
        "datetime_columns": int(profile["datetime_columns"]),
        "missing_ratio": _clean_float(profile["missing_ratio"]),
        "duplicate_ratio": _clean_float(profile["duplicate_ratio"]),
        "outlier_ratio": _clean_float(profile["outlier_ratio"]),
        "numeric_ratio": _clean_float(profile["numeric_ratio"]),
        "text_ratio": _clean_float(profile["text_ratio"]),
        "datetime_ratio": _clean_float(profile["datetime_ratio"]),
        "constant_cols_ratio": _clean_float(profile["constant_cols_ratio"]),
        "high_cardinality_cols_ratio": _clean_float(profile["high_cardinality_cols_ratio"]),
        "target_imbalance": imbalance,
        "pii": pii_info,
        "pii_count": int(profile["pii_count"]),
        "pii_findings": profile["pii_findings"],
        "quality_score": int(round(profile["quality_score"])),
        "quality_score_raw": round(float(profile["quality_score"]), 2),
        "predicted_category": category,
        "dataset_type": category,
        "raw_dataset_type_prediction": raw_model_category,
        "rule_dataset_type": rule_category,
        "strong_finance_structure": bool(profile.get("strong_finance_structure", False)),
        "strong_text_structure": bool(profile.get("strong_text_structure", False)),
        "generic_ml_structure": bool(profile.get("generic_ml_structure", False)),
        "target_like_columns": profile.get("target_like_columns", []),
        "feature_like_cols_count": int(profile.get("feature_like_cols_count", 0)),
        "text_signal_cols_count": int(profile.get("text_signal_cols_count", 0)),
        "dataset_type_confidence": None if type_confidence is None else round(type_confidence, 4),
        "ml_readiness": ml_readiness,
        "model_readiness_raw": model_readiness_raw,
        "rule_readiness": rule_readiness,
        "recommended_price_dtai": round(float(recommended_price), 2),
        "token": "DTAI",
        "model_used": model_used,
        "model_version": (models.get("manifest") or {}).get("model_version", "v10_or_rules_fallback"),
        "model_load_errors": load_errors,
        "rule_reasons": [],
        "recommendations": _recommendations(profile, pii_info, imbalance, ml_readiness),
        "column_preview": [
            {
                "name": str(col),
                "dtype": str(df[col].dtype),
                "missing_ratio": round(_safe_float(df[col].isna().mean()), 4),
                "unique_values": int(min(df[col].nunique(dropna=True), 1_000_000)),
            }
            for col in list(df.columns)[:30]
        ],
    }

    if profile["n_rows"] < 50:
        report["rule_reasons"].append("too_few_rows")
    if profile["n_cols"] < 2:
        report["rule_reasons"].append("too_few_columns")
    if profile["missing_ratio"] > 0.15:
        report["rule_reasons"].append("high_missing_ratio")
    if profile["duplicate_ratio"] > 0.15:
        report["rule_reasons"].append("high_duplicate_ratio")
    if profile["pii_count"] > 0:
        report["rule_reasons"].append("pii_risk_detected")
    if profile["quality_score"] < 70:
        report["rule_reasons"].append("low_quality_score")
    if not report["rule_reasons"]:
        report["rule_reasons"].append("no_critical_rule_based_issues")

    return report


def report_to_stable_json(report: dict[str, Any]) -> str:
    return json.dumps(report, sort_keys=True, ensure_ascii=False, default=str)
