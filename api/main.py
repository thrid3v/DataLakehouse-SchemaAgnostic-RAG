"""
RetailNexus FastAPI Backend
============================
Exposes analytics endpoints that reuse existing kpi_queries.py functions.
Serves data to the React frontend.
Simplified auth: Role-based via X-User-Role header (no JWT).
"""
from __future__ import annotations

import sys
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional
from datetime import datetime

import json
import math

from fastapi import FastAPI, HTTPException, Header, UploadFile, File, status, Request, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field, validator


def _sanitize_for_json(obj):
    """Recursively replace float NaN/Inf with None so json.dumps never sees them."""
    if isinstance(obj, float) and (math.isnan(obj) or math.isinf(obj)):
        return None
    if isinstance(obj, dict):
        return {k: _sanitize_for_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_for_json(v) for v in obj]
    return obj


class NaNSafeJSONResponse(JSONResponse):
    """JSONResponse that converts NaN/Inf to null before serializing."""
    def render(self, content) -> bytes:
        return json.dumps(
            _sanitize_for_json(content),
            ensure_ascii=False,
            allow_nan=False,
            indent=None,
            separators=(",", ":"),
        ).encode("utf-8")


def df_to_records(df) -> list:
    """Convert a DataFrame to JSON-safe records. df.where(notna, None) is NOT
    reliable — pandas silently converts None back to NaN in float columns before
    to_dict() runs. Sanitize after the conversion instead."""
    records = df.to_dict(orient="records")
    return [
        {k: (None if isinstance(v, float) and (math.isnan(v) or math.isinf(v)) else v)
         for k, v in row.items()}
        for row in records
    ]

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.analytics.kpi_queries import (
    compute_summary_kpis,
    compute_clv,
    compute_market_basket,
    compute_revenue_timeseries,
    compute_city_sales,
    compute_top_products,
    compute_inventory_turnover,
    compute_delivery_metrics,
    compute_seasonal_trends,
    compute_customer_segmentation,
    _table_cache,
)
from src.analytics.schema_inspector import load_business_context, get_business_rules, discover_tables
from api.context_manager import get_business_contexts, save_business_contexts
from src.utils.logging_config import get_logger

logger = get_logger(__name__)

# ── Input Validation Models ────────────────────────────────

class RevenueTimeseriesRequest(BaseModel):
    granularity: str = Field(default="daily", description="Time granularity: daily, monthly, or yearly")
    
    @validator('granularity')
    def validate_granularity(cls, v):
        try:
            allowed = get_business_rules().get("supported_granularities", ['daily', 'monthly', 'yearly'])
        except Exception:
            allowed = ['daily', 'monthly', 'yearly']
        if v.lower() not in allowed:
            raise ValueError(f'granularity must be one of: {", ".join(allowed)}')
        return v.lower()

class TopProductsRequest(BaseModel):
    limit: int = Field(default=10, ge=1, le=100, description="Maximum number of products to return (1-100)")

class MarketBasketRequest(BaseModel):
    min_support: int = Field(default=2, ge=1, le=1000, description="Minimum support count (1-1000)")

app = FastAPI(
    title="RetailNexus API",
    version="1.0.0",
    default_response_class=NaNSafeJSONResponse,
)

@app.on_event("startup")
def clear_caches_on_startup():
    """Invalidate table cache on server (re)start so we always discover fresh paths."""
    import src.analytics.kpi_queries as kpi_mod
    kpi_mod._table_cache = None
    logger.info("Table cache cleared on startup")

# ── Auth Helpers ─────────────────────────────────────

def get_role(x_user_role: str = Header(default="customer")) -> str:
    """Extract user role from X-User-Role header."""
    if x_user_role not in ("admin", "customer"):
        return "customer"
    return x_user_role


def require_admin(x_user_role: str = Header(default="customer")) -> str:
    """Require admin role for endpoint access."""
    role = get_role(x_user_role)
    if role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required"
        )
    return role


# ── CORS Configuration ───────────────────────────────
# allow_origins=["*"] combined with allow_credentials=True is rejected by browsers.
# Read explicit origins from the CORS_ORIGINS env var (comma-separated).
_cors_origins_raw = os.getenv(
    "CORS_ORIGINS",
    "http://localhost:5173,http://localhost:3000,http://localhost:8080"
)
_cors_origins = [o.strip() for o in _cors_origins_raw.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
    max_age=3600,
)


import traceback

# ── Logging & Error Handling ─────────────────────────

@app.middleware("http")
async def log_requests(request: Request, call_next):
    """Log all incoming requests and their response status."""
    logger.info(f"{request.method} {request.url.path}")
    try:
        response = await call_next(request)
        logger.debug(f"Response: {response.status_code} for {request.method} {request.url.path}")
        return response
    except Exception as e:
        logger.error(f"Request failed: {request.method} {request.url.path}", exc_info=True)
        traceback.print_exc()
        return JSONResponse(
            status_code=500,
            content={"detail": f"Internal Server Error: {str(e)}", "traceback": traceback.format_exc()}
        )

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.critical(f"Unhandled {type(exc).__name__}: {str(exc)}", exc_info=True)
    traceback.print_exc()
    return JSONResponse(
        status_code=500,
        content={"detail": str(exc), "traceback": traceback.format_exc()}
    )

# ── Endpoints ────────────────────────────────────────

@app.get("/")
def root():
    """Health check endpoint"""
    return {
        "status": "ok",
        "message": "RetailNexus API is running",
        "version": "1.0.0"
    }


# ── Analytics Endpoints ─────────────────────────────

@app.get("/api/kpis", response_model=Dict[str, Any])
def get_summary_kpis(role: str = Header(default="customer", alias="X-User-Role")):
    """Get summary KPIs: total revenue, active users, total orders."""
    try:
        return compute_summary_kpis()
    except Exception as e:
        logger.warning(f"KPIs unavailable: {e}")
        return {"total_revenue": 0.0, "active_users": 0, "total_orders": 0}


@app.get("/api/clv", response_model=List[Dict])
def get_clv(role: str = Header(default="customer", alias="X-User-Role")):
    """Get Customer Lifetime Value analysis."""
    try:
        df = compute_clv()
        return df_to_records(df)
    except Exception as e:
        logger.warning(f"CLV unavailable: {e}")
        return []


@app.get("/api/basket", response_model=List[Dict])
def get_market_basket(
    role: str = Header(default="customer", alias="X-User-Role"), 
    min_support: int = Query(default=2, ge=1, le=1000)
):
    """Get market basket analysis - product pairs frequently bought together."""
    try:
        # Validate min_support
        if min_support < 1 or min_support > 1000:
            raise HTTPException(status_code=400, detail="min_support must be between 1 and 1000")
        
        df = compute_market_basket(min_support=min_support)
        return df_to_records(df)
    except HTTPException:
        raise
    except Exception as e:
        logger.warning(f"Market basket unavailable: {e}")
        return []


@app.get("/api/revenue/timeseries", response_model=List[Dict])
def get_revenue_timeseries(granularity: str = Query(default='daily', pattern='^(daily|monthly|yearly)$')):
    """Get revenue time-series (daily, monthly, or yearly)."""
    try:
        # Validate granularity
        if granularity.lower() not in ['daily', 'monthly', 'yearly']:
            raise HTTPException(status_code=400, detail="granularity must be 'daily', 'monthly', or 'yearly'")
        
        df = compute_revenue_timeseries(granularity=granularity.lower())
        return df_to_records(df)
    except HTTPException:
        raise
    except Exception as e:
        logger.warning(f"Revenue timeseries unavailable: {e}")
        return []


@app.get("/api/sales/city", response_model=List[Dict])
def get_city_sales():
    """Get city-wise sales breakdown."""
    try:
        df = compute_city_sales()
        return df_to_records(df)
    except Exception as e:
        logger.warning(f"City sales unavailable: {e}")
        return []


@app.get("/api/products/top", response_model=List[Dict])
def get_top_products(limit: int = Query(default=10, ge=1, le=100)):
    """Get top-selling products by revenue."""
    try:
        # Validate limit
        if limit < 1 or limit > 100:
            raise HTTPException(status_code=400, detail="limit must be between 1 and 100")
        
        df = compute_top_products(limit=limit)
        return df_to_records(df)
    except HTTPException:
        raise
    except Exception as e:
        logger.warning(f"Top products unavailable: {e}")
        return []


@app.get("/api/inventory/turnover", response_model=List[Dict])
def get_inventory_turnover(role: str = Header(default="customer", alias="X-User-Role")):
    """Get inventory turnover ratio analysis."""
    try:
        df = compute_inventory_turnover()
        return df_to_records(df)
    except Exception as e:
        logger.warning(f"Inventory turnover unavailable: {e}")
        return []


@app.get("/api/delivery/metrics", response_model=List[Dict])
def get_delivery_metrics(role: str = Header(default="customer", alias="X-User-Role")):
    """Get delivery performance metrics by carrier and region."""
    try:
        df = compute_delivery_metrics()
        return df_to_records(df)
    except Exception as e:
        logger.warning(f"Delivery metrics unavailable: {e}")
        return []


@app.get("/api/trends/seasonal", response_model=List[Dict])
def get_seasonal_trends(role: str = Header(default="customer", alias="X-User-Role")):
    """Get seasonal demand trends by category."""
    try:
        df = compute_seasonal_trends()
        return df_to_records(df)
    except Exception as e:
        logger.warning(f"Seasonal trends unavailable: {e}")
        return []


@app.get("/api/customers/segmentation", response_model=List[Dict])
def get_customer_segmentation(role: str = Header(default="customer", alias="X-User-Role")):
    """Get new vs. returning customer segmentation."""
    try:
        df = compute_customer_segmentation()
        return df_to_records(df)
    except Exception as e:
        logger.warning(f"Customer segmentation unavailable: {e}")
        return []


def check_duckdb_connection() -> bool:
    """Check if DuckDB connection can be established."""
    try:
        import duckdb
        conn = duckdb.connect()
        conn.close()
        return True
    except Exception as e:
        logger.warning(f"DuckDB connection check failed: {e}")
        return False

def check_data_availability() -> bool:
    """Check if data files exist in gold layer."""
    try:
        ctx = load_business_context()
        gold_dir = PROJECT_ROOT / ctx["gold_layer_path"]
        if not gold_dir.exists():
            return False
        
        # Check for at least one parquet file
        parquet_files = list(gold_dir.glob("*.parquet"))
        return len(parquet_files) > 0
    except Exception as e:
        logger.warning(f"Data availability check failed: {e}")
        return False

def check_disk_space() -> dict:
    """Check available disk space."""
    try:
        import shutil
        total, used, free = shutil.disk_usage(PROJECT_ROOT)
        return {
            "total_gb": round(total / (1024**3), 2),
            "used_gb": round(used / (1024**3), 2),
            "free_gb": round(free / (1024**3), 2),
            "percent_free": round((free / total) * 100, 2)
        }
    except Exception as e:
        logger.warning(f"Disk space check failed: {e}")
        return {"error": str(e)}

@app.get("/api/health")
def health_check():
    """Comprehensive health check with multiple system checks."""
    checks = {
        "api": "healthy",
        "database": check_duckdb_connection(),
        "data_available": check_data_availability(),
        "disk_space": check_disk_space(),
    }
    
    # Determine overall status
    critical_checks = ["api", "database"]
    all_critical_healthy = all(checks.get(c) for c in critical_checks)
    
    if all_critical_healthy and checks.get("data_available"):
        status = "healthy"
        message = "API and data pipeline operational"
    elif all_critical_healthy:
        status = "degraded"
        message = "API running but no data available"
    else:
        status = "unhealthy"
        message = "Critical system components unavailable"
    
    try:
        kpis = compute_summary_kpis()
        checks["sample_kpis"] = {
            "total_orders": kpis.get("total_orders", 0),
            "total_revenue": kpis.get("total_revenue", 0),
            "active_users": kpis.get("active_users", 0)
        }
    except Exception as e:
        logger.warning(f"Could not fetch sample KPIs: {e}")
        checks["sample_kpis"] = None
    
    return {
        "status": status,
        "message": message,
        "checks": checks,
        "timestamp": datetime.now().isoformat()
    }



# ── File Upload & Pipeline Endpoints ────────────────

@app.post("/api/upload/scan")
async def scan_file_headers(
    file: UploadFile = File(...),
    x_user_role: str = Header(default="customer", alias="X-User-Role"),
):
    """
    Step 1: Scan uploaded file headers and save to staging.
    Returns detected headers and recommended column mappings.
    """
    if x_user_role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")

    # Validate file type. Path(...).name strips any directory components so a
    # crafted filename can't escape the staging directory.
    filename = Path(file.filename or "uploaded_data").name
    allowed_extensions = {".csv", ".xlsx", ".xls", ".tsv", ".parquet", ".json"}
    file_ext = Path(filename).suffix.lower()

    if file_ext not in allowed_extensions:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{file_ext}'. Allowed: {', '.join(allowed_extensions)}"
        )

    try:
        import pandas as pd
        import io

        # Read file to get headers
        contents = await file.read()

        total_rows = None
        if file_ext == ".csv":
            for encoding in ['utf-8', 'latin-1', 'cp1252', 'iso-8859-1']:
                try:
                    df = pd.read_csv(io.BytesIO(contents), encoding=encoding, nrows=5)
                    break
                except UnicodeDecodeError:
                    continue
            else:
                raise HTTPException(status_code=400, detail="Could not decode CSV file")
            total_rows = max(0, sum(1 for line in contents.splitlines() if line.strip()) - 1)
        elif file_ext == ".tsv":
            df = pd.read_csv(io.BytesIO(contents), sep='\t', nrows=5)
            total_rows = max(0, sum(1 for line in contents.splitlines() if line.strip()) - 1)
        elif file_ext in (".xlsx", ".xls"):
            df = pd.read_excel(io.BytesIO(contents))
            total_rows = len(df)
            df = df.head(5)
        elif file_ext == ".parquet":
            df = pd.read_parquet(io.BytesIO(contents))
            total_rows = len(df)
            df = df.head(5)
        elif file_ext == ".json":
            df = pd.read_json(io.BytesIO(contents))
            total_rows = len(df)
            df = df.head(5)

        if df.empty:
            raise HTTPException(status_code=400, detail="Uploaded file is empty")
        
        # Save to staging directory
        staging_dir = PROJECT_ROOT / "data" / "staging"
        staging_dir.mkdir(parents=True, exist_ok=True)
        
        # Save original file to staging
        staging_path = staging_dir / filename
        with open(staging_path, 'wb') as f:
            f.write(contents)
        
        # Detect headers and recommend mappings
        headers = df.columns.tolist()
        recommended_mapping = recommend_column_mapping(headers)
        
        # Detect likely file type
        file_type = detect_file_type(headers)
        
        return {
            "status": "success",
            "filename": filename,
            "headers": headers,
            "recommended_mapping": recommended_mapping,
            "detected_type": file_type,
            "row_count": total_rows if total_rows is not None else len(df),
            "sample_data": df.head(3).to_dict(orient="records"),
        }
        
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to scan file: {str(e)}")


def recommend_column_mapping(headers: list) -> dict:
    """
    Recommend mappings from user columns to system standard columns.
    Returns dict: { system_column: user_column }
    """
    import re
    
    mapping = {}
    headers_lower = {h.lower(): h for h in headers}
    
    # Define standard columns and their patterns
    standard_patterns = {
        # Transaction fields
        'transaction_id': [r'\b(transaction|order|invoice|sale)\b[_\s]*(id|no|number|#)?', r'^id$', r'invoiceno'],
        'user_id': [r'(user|customer|client|member)[_\s]*(id|no|number)?', r'customerid'],
        'product_id': [r'(product|item|sku|stock)[_\s]*(id|no|code)?', r'stockcode'],
        'timestamp': [r'(date|time|timestamp|created|ordered|invoice[_\s]*date)', r'invoicedate'],
        'amount': [r'(amount|total|revenue|sales?)[_\s]*(amount)?$'],
        'quantity': [r'quantity|qty'],
        'store_id': [r'(store|location|branch|shop|country)[_\s]*(id|no)?'],
        # User fields
        'name': [r'(full[_\s]*)?name$', r'(customer|user)[_\s]*name', r'description'],
        'email': [r'email[_\s]*(address)?'],
        'city': [r'city|town'],
        'signup_date': [r'(signup|join|register|member)[_\s]*date'],
        # Product fields
        'category': [r'category|dept|department'],
        'price': [r'(unit[_\s]*)?price$', r'unit[_\s]*cost'],
        'product_name': [r'(product|item)[_\s]*name', r'^description$', r'^desc$'],
        # Inventory fields
        'stock_level': [r'stock[_\s]*(level|qty|quantity|count)?$', r'qty[_\s]*on[_\s]*hand', r'inventory[_\s]*level', r'on[_\s]*hand'],
        'reorder_point': [r'reorder[_\s]*(point|level|qty|threshold)?', r'min[_\s]*stock', r'safety[_\s]*stock'],
        'stock_status': [r'stock[_\s]*status', r'availability'],
        'last_restock_date': [r'(last[_\s]*)?restock[_\s]*date', r'replenish', r'restocked'],
        # Shipment fields
        'shipment_id': [r'shipment[_\s]*(id|no|number)?'],
        'carrier': [r'^carrier$', r'shipping[_\s]*carrier', r'courier', r'shipper'],
        'shipped_date': [r'(ship(ped)?|dispatch)[_\s]*date', r'ship[_\s]*date'],
        'delivered_date': [r'deliver(ed|y)[_\s]*date', r'arrival[_\s]*date'],
        'delivery_days': [r'delivery[_\s]*days', r'transit[_\s]*days', r'days[_\s]*to[_\s]*deliver'],
        'tracking_number': [r'tracking[_\s]*(number|no|code|id)?', r'^tracking$'],
        'shipping_cost': [r'shipping[_\s]*(cost|fee|charge|price)?', r'freight'],
        'status': [r'^status$', r'shipment[_\s]*status', r'order[_\s]*status', r'delivery[_\s]*status'],
    }
    
    for std_col, patterns in standard_patterns.items():
        for header_lower, header_orig in headers_lower.items():
            for pattern in patterns:
                if re.search(pattern, header_lower, re.IGNORECASE):
                    mapping[std_col] = header_orig
                    break
            if std_col in mapping:
                break
    
    return mapping


def detect_file_type(headers: list) -> str:
    """Detect the likely file type based on headers.
    Checks most-specific types first (inventory/shipments) before falling
    back to the broader transaction/user/product categories."""
    headers_lower = [h.lower() for h in headers]

    headers_set = set(headers_lower)

    def _any(indicators):
        return any(any(ind in h for ind in indicators) for h in headers_lower)

    # Exact-match inventory columns first — avoids 'order' matching inside 'reorder_point'
    INVENTORY_COLS = {'stock_level', 'reorder_point', 'qty_on_hand', 'on_hand', 'stock_qty', 'inventory_level'}
    SHIPMENT_COLS  = {'shipment_id', 'carrier', 'tracking_number', 'shipped_date', 'delivery_days'}

    if headers_set & INVENTORY_COLS:
        return "inventory"
    if headers_set & SHIPMENT_COLS:
        return "shipments"

    has_transaction = _any(['transaction', 'order', 'invoice', 'sale', 'amount'])
    has_user        = _any(['user', 'customer', 'name', 'email'])
    has_product     = _any(['product', 'item', 'sku', 'category', 'description'])

    if has_transaction:
        return "transactions"
    if has_user and not has_product:
        return "users"
    if has_product:
        return "products"
    return "transactions"  # safe default



@app.post("/api/upload/process")
async def process_mapped_file(
    request: dict,
    x_user_role: str = Header(default="customer", alias="X-User-Role"),
):
    """
    Step 2: Process file from staging with user-defined column mapping.
    Applies mapping, fills missing columns, and runs pipeline.
    
    Request body:
    {
        "filename": "data.csv",
        "file_type": "transactions",
        "mapping": {"transaction_id": "InvoiceNo", "amount": "Price", ...}
    }
    """
    if x_user_role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    
    try:
        import pandas as pd

        filename = request.get("filename")
        file_type = request.get("file_type", "transactions")
        mapping = request.get("mapping", {})

        if not filename:
            raise HTTPException(status_code=400, detail="filename is required")

        # Strip any directory components — must match the sanitized name used by /scan
        filename = Path(filename).name

        # Read from staging
        staging_path = PROJECT_ROOT / "data" / "staging" / filename
        if not staging_path.exists():
            raise HTTPException(status_code=404, detail=f"File '{filename}' not found in staging")

        # Read file — CSV/TSV use the same encoding fallback chain as /scan,
        # otherwise a latin-1 file that scanned fine fails here.
        file_ext = Path(filename).suffix.lower()
        if file_ext in (".csv", ".tsv"):
            sep = '\t' if file_ext == ".tsv" else ','
            for encoding in ['utf-8', 'latin-1', 'cp1252', 'iso-8859-1']:
                try:
                    df = pd.read_csv(staging_path, sep=sep, encoding=encoding)
                    break
                except UnicodeDecodeError:
                    continue
            else:
                raise HTTPException(status_code=400, detail="Could not decode file")
        elif file_ext in (".xlsx", ".xls"):
            df = pd.read_excel(staging_path)
        elif file_ext == ".parquet":
            df = pd.read_parquet(staging_path)
        elif file_ext == ".json":
            df = pd.read_json(staging_path)
        else:
            raise HTTPException(status_code=400, detail=f"Unsupported file type: {file_ext}")

        # Apply column mapping (system_col <- user_col). Done via explicit copies
        # rather than a reversed rename dict: if two system columns point at the
        # same source column, a reversed dict silently loses one of them.
        mapping = {k: v for k, v in mapping.items() if v and v != "__ignore__"}
        renames = {}
        seen_sources = set()
        for sys_col, user_col in mapping.items():
            if user_col not in df.columns or sys_col == user_col:
                continue
            if user_col in seen_sources or user_col in mapping:
                df[sys_col] = df[user_col]  # duplicate source or source is itself a target: copy
            else:
                renames[user_col] = sys_col
                seen_sources.add(user_col)
        df = df.rename(columns=renames)

        # Auto-detect file type from mapped headers if not explicitly provided
        if not request.get("file_type"):
            file_type = detect_file_type(list(df.columns))

        # Required columns per file type. We ONLY synthesize a table's OWN primary
        # key (uniquely per row) when it is genuinely absent — never a shared
        # constant id. Foreign keys (user_id, product_id, store_id, ...) are left
        # absent on purpose: the pipeline resolves missing FKs to the "unknown"
        # sentinel (key = fk_null_value) instead of fabricating one mega-record.
        required_columns = {
            "transactions": {
                "transaction_id": lambda: [f"TXN_{i}" for i in range(len(df))],
                "timestamp": lambda: datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                "amount": lambda: 0.0,
            },
            "users": {
                "user_id": lambda: [f"U{i}" for i in range(len(df))],
                "name": lambda: "Unknown",
                "email": lambda: "unknown@example.com",
                "city": lambda: "Unknown",
                "signup_date": lambda: datetime.now().strftime('%Y-%m-%d'),
            },
            "products": {
                "product_id": lambda: [f"P{i}" for i in range(len(df))],
                "product_name": lambda: "Unknown Product",
                "category": lambda: "General",
                "price": lambda: 0.0,
            },
            "inventory": {
                "product_id": lambda: [f"PRD_{i:04d}" for i in range(len(df))],
                "stock_level": lambda: 0,
                "reorder_point": lambda: 10,
                "last_restock_date": lambda: datetime.now().strftime('%Y-%m-%d'),
                "stock_status": lambda: "in_stock",
            },
            "shipments": {
                "shipment_id": lambda: [f"SHP_{i:04d}" for i in range(len(df))],
                "shipped_date": lambda: datetime.now().strftime('%Y-%m-%d'),
                "carrier": lambda: "Unknown",
                "tracking_number": lambda: [f"TRK{i:06d}" for i in range(len(df))],
                "status": lambda: "shipped",
                "shipping_cost": lambda: 0.0,
            },
        }
        
        # Compute derived columns BEFORE filling defaults so defaults don't mask real data
        if file_type == "transactions":
            if 'amount' not in df.columns or df['amount'].isna().all() or (df['amount'].fillna(0) == 0).all():
                if 'price' in df.columns and 'quantity' in df.columns:
                    df['amount'] = pd.to_numeric(df['price'], errors='coerce') * pd.to_numeric(df['quantity'], errors='coerce')
                elif 'price' in df.columns:
                    df['amount'] = pd.to_numeric(df['price'], errors='coerce')

        # Fill remaining missing required columns
        if file_type in required_columns:
            for col, default_func in required_columns[file_type].items():
                if col not in df.columns:
                    df[col] = default_func()
        
        # Save to raw directory
        raw_dir = PROJECT_ROOT / "data" / "raw"
        raw_dir.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_path = raw_dir / f"{file_type}_{timestamp}.csv"
        df.to_csv(output_path, index=False)

        # ── Multi-table extraction ────────────────────────────────────────────
        # Many real-world CSVs contain data for multiple tables in one file
        # (e.g. a Kaggle retail dataset with transaction + customer + product
        # columns all in the same rows).  Extract each sub-table into its own
        # dated CSV so the cleaners can pick it up independently.

        extracted = []

        # Extract users from any file that has user_id + at least one profile col
        if 'user_id' in df.columns and file_type != "users":
            user_profile_cols = [c for c in ['name', 'email', 'city', 'signup_date'] if c in df.columns]
            if user_profile_cols:
                user_df = df[['user_id'] + user_profile_cols].drop_duplicates('user_id').dropna(subset=['user_id'])
                for col, default in [('name', 'Unknown'), ('email', 'unknown@example.com'),
                                     ('city', 'Unknown'), ('signup_date', datetime.now().strftime('%Y-%m-%d'))]:
                    if col not in user_df.columns:
                        user_df = user_df.copy()
                        user_df[col] = default
                if len(user_df) > 0:
                    user_path = raw_dir / f"users_{timestamp}.csv"
                    user_df[['user_id', 'name', 'email', 'city', 'signup_date']].to_csv(user_path, index=False)
                    extracted.append(f"users ({len(user_df)} rows)")

        # Extract products from any file that has product_id + name/category/price.
        # Deliberately avoid 'name' as a product name source — in comprehensive CSVs
        # 'name' is the customer name; use 'description'/'product_name'/'title' instead.
        if 'product_id' in df.columns and file_type != "products":
            prod_name_col = next(
                (c for c in ['product_name', 'description', 'title', 'item_name'] if c in df.columns), None
            )
            prod_extra_cols = ([prod_name_col] if prod_name_col else []) + [c for c in ['category', 'price'] if c in df.columns]
            if prod_extra_cols:
                prod_df = df[['product_id'] + prod_extra_cols].drop_duplicates('product_id').dropna(subset=['product_id'])
                if prod_name_col and prod_name_col != 'product_name':
                    prod_df = prod_df.copy()
                    prod_df['product_name'] = prod_df[prod_name_col]
                for col, default in [('product_name', 'Unknown Product'), ('category', 'General'), ('price', 0.0)]:
                    if col not in prod_df.columns:
                        prod_df = prod_df.copy()
                        prod_df[col] = default
                if len(prod_df) > 0:
                    prod_path = raw_dir / f"products_{timestamp}.csv"
                    prod_df[['product_id', 'product_name', 'category', 'price']].to_csv(prod_path, index=False)
                    extracted.append(f"products ({len(prod_df)} rows)")

        # Extract inventory from any file that has product_id + stock_level
        if 'stock_level' in df.columns and 'product_id' in df.columns and file_type != "inventory":
            inv_cols = ['product_id'] + [c for c in ['store_id', 'stock_level', 'reorder_point',
                                                       'last_restock_date', 'stock_status'] if c in df.columns]
            inv_df = df[inv_cols].dropna(subset=['product_id', 'stock_level'])
            for col, default in [('store_id', 'S001'), ('reorder_point', 10),
                                  ('last_restock_date', datetime.now().strftime('%Y-%m-%d')),
                                  ('stock_status', 'in_stock')]:
                if col not in inv_df.columns:
                    inv_df = inv_df.copy()
                    inv_df[col] = default
            if len(inv_df) > 0:
                inv_path = raw_dir / f"inventory_{timestamp}.csv"
                inv_df[['product_id', 'store_id', 'stock_level', 'reorder_point',
                         'last_restock_date', 'stock_status']].to_csv(inv_path, index=False)
                extracted.append(f"inventory ({len(inv_df)} rows)")

        if extracted:
            logger.info(f"[Upload] Also extracted: {', '.join(extracted)}")

        # ─────────────────────────────────────────────────────────────────────

        # Clear KPI cache
        import src.analytics.kpi_queries as kpi_mod
        kpi_mod._table_cache = None

        # Run pipeline
        pipeline_result = run_transformation_pipeline()
        
        # Clean up staging
        try:
            staging_path.unlink()
        except Exception:
            pass
        
        return {
            "status": "success",
            "message": f"File processed successfully as {file_type}",
            "rows": len(df),
            "columns": list(df.columns),
            "output_file": output_path.name,
            "pipeline": pipeline_result,
        }
        
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        raise HTTPException(
            status_code=500,
            detail=f"Failed to process file: {str(e)}\n{traceback.format_exc()}"
        )


@app.post("/api/upload")
async def upload_dataset(
    file: UploadFile = File(...),
    x_user_role: str = Header(default="customer", alias="X-User-Role"),
):
    """
    Upload a CSV or Excel file for processing.
    Auto-detects data type and saves to raw data directory.
    Then runs the transformation pipeline.
    """
    if x_user_role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    
    # Validate file type
    filename = file.filename or "uploaded_data"
    allowed_extensions = {".csv", ".xlsx", ".xls", ".tsv"}
    file_ext = Path(filename).suffix.lower()
    
    if file_ext not in allowed_extensions:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{file_ext}'. Allowed: {', '.join(allowed_extensions)}"
        )
    
    try:
        import pandas as pd
        
        # Read the uploaded file into a DataFrame
        contents = await file.read()
        
        if file_ext == ".csv":
            import io
            # Try multiple encodings
            for encoding in ['utf-8', 'latin-1', 'cp1252', 'iso-8859-1']:
                try:
                    df = pd.read_csv(io.BytesIO(contents), encoding=encoding)
                    break
                except UnicodeDecodeError:
                    continue
            else:
                raise HTTPException(status_code=400, detail="Could not decode CSV file")
        elif file_ext == ".tsv":
            import io
            df = pd.read_csv(io.BytesIO(contents), sep='\t')
        elif file_ext in (".xlsx", ".xls"):
            import io
            df = pd.read_excel(io.BytesIO(contents))
        
        if df.empty:
            raise HTTPException(status_code=400, detail="Uploaded file is empty")
        
        # Auto-detect what type of data this is and save to raw/
        raw_dir = PROJECT_ROOT / "data" / "raw"
        raw_dir.mkdir(parents=True, exist_ok=True)
        
        tables_detected = auto_detect_and_save(df, raw_dir, filename)
        
        # Clear the KPI table cache so new data is picked up
        import src.analytics.kpi_queries as kpi_mod
        kpi_mod._table_cache = None
        
        # Run the transformation pipeline
        pipeline_result = run_transformation_pipeline()
        
        return {
            "status": "success",
            "message": f"File '{filename}' processed successfully",
            "rows": len(df),
            "columns": list(df.columns),
            "tables_detected": tables_detected,
            "pipeline": pipeline_result,
        }
        
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to process file: {str(e)}")


def auto_detect_and_save(df, raw_dir: Path, original_filename: str) -> list:
    """
    Auto-detect the type of data in the DataFrame and save as appropriate CSV files.
    Returns list of detected table types.
    """
    import re
    
    columns_lower = [c.lower() for c in df.columns]
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    tables_detected = []
    
    # Check for transaction-like data
    transaction_indicators = ['transaction', 'order', 'invoice', 'sale', 'purchase', 'amount', 'total', 'price']
    has_transaction = any(any(ind in col for ind in transaction_indicators) for col in columns_lower)
    
    # Check for user/customer-like data
    user_indicators = ['user', 'customer', 'client', 'member', 'name', 'email']
    has_user = any(any(ind in col for ind in user_indicators) for col in columns_lower)
    
    # Check for product-like data
    product_indicators = ['product', 'item', 'sku', 'category', 'brand']
    has_product = any(any(ind in col for ind in product_indicators) for col in columns_lower)
    
    # Check for inventory-like data
    inventory_indicators = ['stock', 'inventory', 'warehouse', 'reorder', 'quantity_on_hand']
    has_inventory = any(any(ind in col for ind in inventory_indicators) for col in columns_lower)
    
    # Check for shipment-like data
    shipment_indicators = ['shipment', 'shipping', 'delivery', 'carrier', 'tracking', 'shipped']
    has_shipment = any(any(ind in col for ind in shipment_indicators) for col in columns_lower)
    
    # Normalize column names for saving
    col_mapping = normalize_columns(df.columns.tolist())
    df_normalized = df.rename(columns=col_mapping)
    
    # Compute derived columns after normalization
    if 'amount' not in df_normalized.columns and 'price' in df_normalized.columns:
        if 'quantity' in df_normalized.columns:
            df_normalized['amount'] = df_normalized['price'] * df_normalized['quantity']
        else:
            df_normalized['amount'] = df_normalized['price']
    
    # Derive store_id from country when present. If neither exists we leave it
    # absent on purpose — the cleaner emits NULL and the fact resolves it to the
    # "unknown store" sentinel rather than a fabricated 'S001'.
    if 'store_id' not in df_normalized.columns and 'country' in df_normalized.columns:
        df_normalized['store_id'] = df_normalized['country']
    
    if has_transaction and has_product and has_user:
        # This is a combined transaction dataset - split it
        tables_detected.extend(split_and_save_combined(df_normalized, raw_dir, timestamp))
    elif has_transaction:
        df_normalized.to_csv(raw_dir / f"transactions_{timestamp}.csv", index=False)
        tables_detected.append("transactions")
    elif has_user and not has_product:
        df_normalized.to_csv(raw_dir / f"users_{timestamp}.csv", index=False)
        tables_detected.append("users")
    elif has_product and not has_transaction:
        if has_inventory:
            df_normalized.to_csv(raw_dir / f"inventory_{timestamp}.csv", index=False)
            tables_detected.append("inventory")
        else:
            df_normalized.to_csv(raw_dir / f"products_{timestamp}.csv", index=False)
            tables_detected.append("products")
    elif has_shipment:
        df_normalized.to_csv(raw_dir / f"shipments_{timestamp}.csv", index=False)
        tables_detected.append("shipments")
    elif has_inventory:
        df_normalized.to_csv(raw_dir / f"inventory_{timestamp}.csv", index=False)
        tables_detected.append("inventory")
    else:
        # Unknown schema - save as transactions with best-effort column mapping
        df_mapped = best_effort_transaction_mapping(df)
        df_mapped.to_csv(raw_dir / f"transactions_{timestamp}.csv", index=False)
        tables_detected.append("transactions (auto-mapped)")
    
    return tables_detected


def normalize_columns(columns: list) -> dict:
    """Map common column name variations to standard names."""
    import re
    
    mapping = {}
    standard_names = {
        # Transaction fields
        r'(transaction|order|invoice|sale)[\s_]*(id|no|number|#)?$': 'transaction_id',
        r'(user|customer|client|member)[\s_]*(id|no|number)?$': 'user_id',
        r'(product|item|sku|stock)[\s_]*(id|no|number|code)?$': 'product_id',
        r'(store|location|branch|shop|country)[\s_]*(id|no|number)?$': 'store_id',
        r'(amount|total|revenue|sales?)[\s_]*(amount)?$': 'amount',
        r'(unit[\s_]*)?price$': 'price',
        r'(date|time|timestamp|created|ordered|invoice[\s_]*date)[\s_]*(at|on|stamp)?$': 'timestamp',
        r'quantity|qty$': 'quantity',
        # User fields
        r'(full[\s_]*)?name$': 'name',
        r'email[\s_]*(address)?$': 'email',
        r'city$': 'city',
        r'(signup|registration|created|join)[\s_]*(date|at)?$': 'signup_date',
        # Product fields
        r'(product[\s_]*)?name|description$': 'product_name',
        r'category$': 'category',
        # Inventory fields
        r'stock[\s_]*(level|qty|quantity)?$': 'stock_level',
        r'reorder[\s_]*(point|level)$': 'reorder_point',
        r'(last[\s_]*)?restock[\s_]*(date)?$': 'last_restock_date',
        r'stock[\s_]*status$': 'stock_status',
    }
    
    for col in columns:
        col_lower = col.lower().strip()
        matched = False
        for pattern, standard in standard_names.items():
            if re.match(pattern, col_lower, re.IGNORECASE):
                mapping[col] = standard
                matched = True
                break
        if not matched:
            # Clean up the column name (replace spaces with underscores, lowercase)
            mapping[col] = re.sub(r'[^\w]', '_', col.lower()).strip('_')
    
    return mapping


def split_and_save_combined(df, raw_dir: Path, timestamp: str) -> list:
    """Split a combined dataset into separate tables."""
    tables = []
    
    # Extract unique users if user columns exist
    user_cols = [c for c in df.columns if any(x in c.lower() for x in ['user_id', 'name', 'email', 'city', 'signup'])]
    if user_cols and 'user_id' in df.columns:
        users_df = df[user_cols].drop_duplicates(subset=['user_id'])
        if 'signup_date' not in users_df.columns:
            users_df['signup_date'] = datetime.now().strftime('%Y-%m-%d')
        users_df.to_csv(raw_dir / f"users_{timestamp}.csv", index=False)
        tables.append("users")
    
    # Extract unique products if product columns exist
    product_cols = [c for c in df.columns if any(x in c.lower() for x in ['product_id', 'product_name', 'category', 'price'])]
    if product_cols and 'product_id' in df.columns:
        products_df = df[product_cols].drop_duplicates(subset=['product_id'])
        products_df.to_csv(raw_dir / f"products_{timestamp}.csv", index=False)
        tables.append("products")
    
    # Save transaction data
    txn_cols = [c for c in df.columns if any(x in c.lower() for x in ['transaction_id', 'user_id', 'product_id', 'amount', 'timestamp', 'store_id'])]
    if txn_cols:
        txn_df = df[txn_cols]
        txn_df.to_csv(raw_dir / f"transactions_{timestamp}.csv", index=False)
        tables.append("transactions")
    
    return tables if tables else ["transactions"]


def best_effort_transaction_mapping(df) -> 'pd.DataFrame':
    """Best-effort mapping for an unrecognized file. Preserves ALL original columns
    (schema-agnostic) and only synthesizes a transaction_id / derives an amount when
    they are genuinely missing. Never fabricates foreign keys (user/product/store) —
    those stay absent and resolve to the 'unknown' sentinel downstream."""
    result = df.copy()
    columns_lower = {c.lower(): c for c in df.columns}

    # Reuse an existing id-like column for transaction_id, else synthesize a unique one.
    if 'transaction_id' not in {c.lower() for c in result.columns}:
        id_col = None
        for pattern in ['id', 'number', 'no', 'key']:
            for col_lower, col_orig in columns_lower.items():
                if pattern in col_lower:
                    id_col = col_orig
                    break
            if id_col:
                break
        result['transaction_id'] = df[id_col].astype(str) if id_col else [f"TXN_{i}" for i in range(len(df))]

    # Derive amount from the first numeric column when no amount is present.
    if 'amount' not in {c.lower() for c in result.columns}:
        numeric_cols = df.select_dtypes(include=['number']).columns.tolist()
        if numeric_cols:
            result['amount'] = df[numeric_cols[0]]

    if 'timestamp' not in {c.lower() for c in result.columns}:
        result['timestamp'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    return result


def run_transformation_pipeline() -> dict:
    """Run the Bronze -> Silver -> Gold transformation pipeline."""
    try:
        pipeline_path = PROJECT_ROOT / "src" / "transformation" / "pipeline.py"
        timeout_s = int(get_business_rules().get("pipeline_timeout_seconds", 120))

        result = subprocess.run(
            [sys.executable, str(pipeline_path)],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )

        # Parse the structured stage summary the pipeline prints, so the UI can
        # show exactly which tables built / were skipped / failed.
        summary = None
        for line in (result.stdout or "").splitlines():
            if line.startswith("__PIPELINE_SUMMARY__"):
                try:
                    summary = json.loads(line[len("__PIPELINE_SUMMARY__"):])
                except Exception:
                    summary = None

        if result.returncode == 0:
            return {"status": "success", "message": "Pipeline completed",
                    "summary": summary, "output": result.stdout}
        else:
            return {"status": "error", "message": "Pipeline failed",
                    "summary": summary, "error": result.stderr or result.stdout}
    except subprocess.TimeoutExpired:
        return {"status": "error", "message": f"Pipeline timed out (>{timeout_s}s)"}
    except Exception as e:
        return {"status": "error", "message": f"Pipeline error: {str(e)}"}


@app.post("/api/pipeline/run")
async def trigger_pipeline(x_user_role: str = Header(default="customer", alias="X-User-Role")):
    """Manually trigger the transformation pipeline."""
    if x_user_role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    
    # Clear the KPI table cache
    import src.analytics.kpi_queries as kpi_mod
    kpi_mod._table_cache = None
    
    result = run_transformation_pipeline()
    return result


@app.delete("/api/data/reset")
async def reset_data(x_user_role: str = Header(default="customer", alias="X-User-Role")):
    """Clear all data and reset to empty state."""
    if x_user_role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    
    try:
        # Clear medallion data directories
        for dir_name in ["raw", "silver", "gold"]:
            dir_path = PROJECT_ROOT / "data" / dir_name
            if dir_path.exists():
                shutil.rmtree(dir_path)
                dir_path.mkdir(parents=True, exist_ok=True)

        # Ensure staging directory exists for column mapping
        staging_dir = PROJECT_ROOT / "data" / "staging"
        staging_dir.mkdir(parents=True, exist_ok=True)

        # Clear the KPI table cache
        import src.analytics.kpi_queries as kpi_mod
        kpi_mod._table_cache = None

        return {"status": "success", "message": "All data has been cleared"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to reset data: {str(e)}")


# ── Data Quality Endpoints ──────────────────────────

@app.get("/api/data-quality/kpis")
def get_data_quality_kpis(role: str = Header(default="customer", alias="X-User-Role")):
    """Get data quality KPIs computed from actual data."""
    try:
        import duckdb

        ctx = load_business_context()
        gold_dir = PROJECT_ROOT / ctx["gold_layer_path"]
        fact_txn_path = gold_dir / "fact_transactions.parquet"
        
        if not fact_txn_path.exists():
            return {"completeness": 0, "accuracy": 0, "consistency": 0, "timeliness": 0}

        conn = duckdb.connect()
        gold_path = str(gold_dir).replace("\\", "/")
        fact_rel = f"read_parquet('{gold_path}/fact_transactions.parquet')"

        # Discover the fact's actual columns so the checks adapt to any schema.
        fact_cols = {r[0].lower() for r in conn.sql(f"DESCRIBE SELECT * FROM {fact_rel}").fetchall()}
        fk_null = int(get_business_rules().get("fk_null_value", -1))

        # Completeness: % of non-null values across whichever key columns exist.
        completeness_cols = [c for c in ("transaction_id", "amount", "user_key") if c in fact_cols]
        if completeness_cols:
            null_sum = " + ".join(f"SUM(CASE WHEN {c} IS NULL THEN 1 ELSE 0 END)" for c in completeness_cols)
            completeness_result = conn.sql(f"""
                SELECT (1.0 - (CAST({null_sum} AS DOUBLE) /
                        (COUNT(*) * {len(completeness_cols)}.0))) * 100 as completeness
                FROM {fact_rel}
            """).fetchone()
        else:
            completeness_result = (100.0,)

        # Accuracy: % of positive amounts (only meaningful if amount exists).
        if "amount" in fact_cols:
            accuracy_result = conn.sql(f"""
                SELECT CAST(SUM(CASE WHEN amount > 0 THEN 1 ELSE 0 END) AS DOUBLE)
                       / NULLIF(COUNT(*), 0) * 100 as accuracy
                FROM {fact_rel}
            """).fetchone()
        else:
            accuracy_result = (100.0,)

        # Consistency: % of records whose foreign keys resolved (not the null sentinel).
        fk_cols = [c for c in ("user_key", "product_key", "store_key") if c in fact_cols]
        if fk_cols:
            valid_fk = " AND ".join(f"{c} != {fk_null}" for c in fk_cols)
            consistency_result = conn.sql(f"""
                SELECT CAST(SUM(CASE WHEN {valid_fk} THEN 1 ELSE 0 END) AS DOUBLE)
                       / NULLIF(COUNT(*), 0) * 100 as consistency
                FROM {fact_rel}
            """).fetchone()
        else:
            consistency_result = (100.0,)

        # Timeliness: % of transactions recorded in the last 30 days
        if "timestamp" in fact_cols:
            timeliness_result = conn.sql(f"""
                SELECT
                    CAST(SUM(CASE WHEN timestamp >= CURRENT_TIMESTAMP - INTERVAL '30' DAY THEN 1 ELSE 0 END)
                         AS DOUBLE) / NULLIF(COUNT(*), 0) * 100 as timeliness
                FROM {fact_rel}
            """).fetchone()
        else:
            timeliness_result = (0.0,)

        conn.close()

        return {
            "completeness": round(completeness_result[0] or 0, 1),
            "accuracy": round(accuracy_result[0] or 0, 1),
            "consistency": round(consistency_result[0] or 0, 1),
            "timeliness": round(timeliness_result[0] or 0, 1),
        }
    except Exception as e:
        return {"completeness": 0, "accuracy": 0, "consistency": 0, "timeliness": 0}


@app.get("/api/data-quality/trend")
def get_data_quality_trend(role: str = Header(default="customer", alias="X-User-Role")):
    """Get data quality trends over time."""
    try:
        import duckdb

        ctx = load_business_context()
        gold_dir = PROJECT_ROOT / ctx["gold_layer_path"]
        fact_txn_path = gold_dir / "fact_transactions.parquet"

        if not fact_txn_path.exists():
            return []
        
        conn = duckdb.connect()
        gold_path = str(gold_dir).replace("\\", "/")
        
        df = conn.sql(f"""
            SELECT 
                strftime(timestamp, '%Y-%m') as month,
                (1.0 - CAST(SUM(CASE WHEN amount IS NULL THEN 1 ELSE 0 END) AS DOUBLE) / NULLIF(COUNT(*), 0)) * 100 as completeness,
                CAST(SUM(CASE WHEN amount > 0 THEN 1 ELSE 0 END) AS DOUBLE) / NULLIF(COUNT(*), 0) * 100 as accuracy,
                CAST(SUM(CASE WHEN user_key != {int(get_business_rules().get('fk_null_value', -1))} THEN 1 ELSE 0 END) AS DOUBLE) / NULLIF(COUNT(*), 0) * 100 as consistency
            FROM read_parquet('{gold_path}/fact_transactions.parquet')
            GROUP BY strftime(timestamp, '%Y-%m')
            ORDER BY month
        """).df()
        conn.close()
        
        return df.to_dict(orient="records")
    except Exception:
        return []


@app.get("/api/data-quality/checks")
def get_data_quality_checks(role: str = Header(default="customer", alias="X-User-Role")):
    """Get data quality check results."""
    try:
        import duckdb

        ctx = load_business_context()
        gold_dir = PROJECT_ROOT / ctx["gold_layer_path"]
        checks = []
        now = datetime.now().isoformat()
        
        # Check each gold table
        for table_file in gold_dir.glob("*.parquet"):
            try:
                conn = duckdb.connect()
                table_path = str(table_file).replace("\\", "/")
                result = conn.sql(f"SELECT COUNT(*) as cnt FROM read_parquet('{table_path}')").fetchone()
                conn.close()
                
                checks.append({
                    "check": table_file.stem,
                    "status": "pass" if result[0] > 0 else "warning",
                    "records": result[0],
                    "issues": 0,
                    "timestamp": now,
                })
            except Exception:
                checks.append({
                    "check": table_file.stem,
                    "status": "fail",
                    "records": 0,
                    "issues": 1,
                    "timestamp": now,
                })
        
        if not checks:
            return [{
                "check": "No data",
                "status": "warning",
                "records": 0,
                "issues": 0,
                "timestamp": now,
            }]
        
        return checks
    except Exception:
        return []


# ── Platform Stats (public) ─────────────────────────────

@app.get("/api/platform/stats")
def get_platform_stats():
    """Real, live platform figures for the landing page + AI source status.

    Everything is derived from the actual Gold layer — nothing is fabricated.
    Returns row counts per source plus a per-source 'live/empty' status so the
    UI never has to hardcode numbers or availability."""
    import duckdb

    def _count(rel: str) -> int:
        try:
            conn = duckdb.connect()
            n = conn.sql(f"SELECT COUNT(*) FROM {rel}").fetchone()[0]
            conn.close()
            return int(n)
        except Exception:
            return 0

    try:
        ctx = load_business_context()
        tables = discover_tables(ctx["gold_layer_path"])

        transactions = _count(tables["fact_transactions"]) if "fact_transactions" in tables else 0
        products = _count(tables["dim_products"]) if "dim_products" in tables else 0
        customers = _count(tables["dim_users"]) if "dim_users" in tables else 0
        stores = _count(tables["dim_stores"]) if "dim_stores" in tables else 0
        inventory = _count(tables["fact_inventory"]) if "fact_inventory" in tables else 0
        shipments = _count(tables["fact_shipments"]) if "fact_shipments" in tables else 0

        last_updated = None
        if "fact_transactions" in tables:
            try:
                conn = duckdb.connect()
                last_updated = conn.sql(
                    f"SELECT MAX(timestamp) FROM {tables['fact_transactions']}"
                ).fetchone()[0]
                conn.close()
                last_updated = str(last_updated) if last_updated is not None else None
            except Exception:
                last_updated = None

        # Per-source availability for the AI analyst "system status" panel.
        sources = [
            {"name": "Sales", "status": "live" if transactions > 0 else "empty", "records": transactions},
            {"name": "Customers", "status": "live" if customers > 0 else "empty", "records": customers},
            {"name": "Inventory", "status": "live" if inventory > 0 else "empty", "records": inventory},
            {"name": "Logistics", "status": "live" if shipments > 0 else "empty", "records": shipments},
        ]

        return {
            "context": ctx.get("name", "RetailNexus"),
            "transactions": transactions,
            "products": products,
            "customers": customers,
            "stores": stores,
            "inventory": inventory,
            "shipments": shipments,
            "last_updated": last_updated,
            "has_data": transactions > 0 or products > 0,
            "sources": sources,
        }
    except Exception as e:
        return {
            "context": "RetailNexus",
            "transactions": 0, "products": 0, "customers": 0, "stores": 0,
            "inventory": 0, "shipments": 0, "last_updated": None,
            "has_data": False, "sources": [], "error": str(e),
        }


# ── AI Analyst (RAG) Endpoint ───────────────────────────

class ChatAskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000, description="Natural language question to ask the AI analyst")

@app.post("/api/ask")
async def ask_analyst(request: ChatAskRequest):
    """AI Analyst: Natural Language to SQL Query Engine."""
    try:
        from src.analytics.nl_query import ask

        if not request.question or not request.question.strip():
            raise HTTPException(status_code=400, detail="Question cannot be empty")

        # Validate question length
        if len(request.question) > 1000:
            raise HTTPException(status_code=400, detail="Question must be 1000 characters or less")

        result = ask(request.question.strip())
        return result

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to process question: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to process question: {str(e)}")

@app.post("/api/chat/ask")
async def chat_ask(request: ChatAskRequest):
    """Natural language query endpoint."""
    try:
        from src.analytics.nl_query import ask
        
        if not request.question or not request.question.strip():
            raise HTTPException(status_code=400, detail="Question cannot be empty")
        
        # Validate question length
        if len(request.question) > 1000:
            raise HTTPException(status_code=400, detail="Question must be 1000 characters or less")
        
        result = ask(request.question.strip())
        return result
    
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to process question: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to process question: {str(e)}")


# ── Context Switching Endpoints ─────────────────────────

@app.get("/api/context/rules")
async def get_context_rules():
    """Return the active context's business rules (merged over defaults) so the
    frontend can stay config-driven (e.g. low-stock threshold, currency)."""
    try:
        return get_business_rules()
    except Exception as e:
        raise HTTPException(500, f"Failed to load business rules: {str(e)}")


@app.get("/api/context/current")
async def get_current_context():
    """Get the currently active business context."""
    try:
        contexts = get_business_contexts()
        active_name = contexts.get("active_context", "retail_general")
        active_context = contexts["contexts"][active_name]
        return {
            "active_context": active_name,
            "context": active_context
        }
    except Exception as e:
        raise HTTPException(500, f"Failed to load context: {str(e)}")


@app.get("/api/context/list")
async def list_contexts(x_user_role: str = Header(default="customer", alias="X-User-Role")):
    """List all available business contexts. Admin-only."""
    if x_user_role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    try:
        contexts = get_business_contexts()
        return {
            "contexts": contexts["contexts"],
            "active_context": contexts["active_context"]
        }
    except Exception as e:
        raise HTTPException(500, f"Failed to load contexts: {str(e)}")


@app.post("/api/context/switch")
async def switch_context(
    context_name: str = Query(..., min_length=1, max_length=100, description="Name of the context to switch to"),
    x_user_role: str = Header(default="customer", alias="X-User-Role"),
):
    """Switch the active business context. Admin-only."""
    if x_user_role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    
    # Validate context_name format (alphanumeric, underscore, hyphen)
    import re
    if not re.match(r'^[a-zA-Z0-9_-]+$', context_name):
        raise HTTPException(status_code=400, detail="context_name must contain only alphanumeric characters, underscores, or hyphens")
    
    try:
        contexts = get_business_contexts()
        
        if context_name not in contexts["contexts"]:
            available = list(contexts["contexts"].keys())
            raise HTTPException(
                404,
                f"Context '{context_name}' not found. Available: {available}"
            )
        
        contexts["active_context"] = context_name
        save_business_contexts(contexts)
        logger.info(f"Switched active context to: {context_name}")
        
        return {
            "status": "success",
            "active_context": context_name,
            "context": contexts["contexts"][context_name]
        }
    
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to switch context: {e}", exc_info=True)
        raise HTTPException(500, f"Failed to switch context: {str(e)}")


# ── Run with: uvicorn api.main:app --reload --port 8000 ──
if __name__ == "__main__":
    import uvicorn
    host = os.getenv("API_HOST", "0.0.0.0")
    port = int(os.getenv("API_PORT", "8000"))
    uvicorn.run(app, host=host, port=port)
