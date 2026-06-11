"""
RetailNexus - Bronze -> Silver Cleaner
Reads raw CSVs from data/raw/, deduplicates, handles nulls, casts types,
and writes cleaned Parquet to data/silver/.
Uses union_by_name=true for schema evolution resilience.
Each cleaner is OPTIONAL — if raw files don't exist, it is skipped.
"""
import os
import sys
import glob as globmod
from pathlib import Path

import duckdb

# Add project root to path for imports
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.utils.retry_utils import retry_with_backoff

_BASE = os.path.join(os.path.dirname(__file__), "..", "..")
RAW_DIR = os.path.join(_BASE, "data", "raw")
SILVER_DIR = os.path.join(_BASE, "data", "silver")


def _ensure_dirs():
    os.makedirs(SILVER_DIR, exist_ok=True)


def _glob(pattern: str) -> str:
    """Build an absolute glob path for DuckDB's read_csv."""
    return os.path.join(RAW_DIR, pattern).replace("\\", "/")


def _has_files(pattern: str) -> bool:
    """Check if any files match the given glob pattern in the raw directory."""
    return len(globmod.glob(os.path.join(RAW_DIR, pattern))) > 0


def _describe_columns(glob_path: str) -> list:
    """Return [(lower_name, duckdb_type), ...] for every column across the CSVs.

    Uses auto_detect so each column's inferred type is captured (VARCHAR, BIGINT,
    DOUBLE, DATE, ...). This drives schema-agnostic pass-through: any column the
    canonical mapping doesn't consume is carried forward with its real type."""
    rows = duckdb.sql(
        f"DESCRIBE SELECT * FROM read_csv('{glob_path}', union_by_name=true, auto_detect=true)"
    ).fetchall()
    seen, out = set(), []
    for r in rows:
        name = r[0].lower()
        if name in seen:
            continue
        seen.add(name)
        out.append((name, r[1]))
    return out


def _extra_columns(col_types: list, consumed: set, reserved: set) -> list:
    """Columns that no canonical mapping consumed and that don't collide with a
    canonical OUTPUT name. Returned as [(lower_name, duckdb_type), ...]."""
    skip = {c.lower() for c in consumed} | {c.lower() for c in reserved}
    extras = []
    for name, dtype in col_types:
        if name in skip:
            continue
        skip.add(name)
        extras.append((name, dtype))
    return extras


def _extra_clauses(extras: list, alias: str = "") -> tuple:
    """Build (inner_select, outer_select) SQL fragments for pass-through columns.

    inner casts each extra to its inferred type from the all_varchar read; outer
    just references it by name. Both are leading-comma-prefixed (or '') so they
    can be appended to an existing SELECT list safely."""
    if not extras:
        return "", ""
    prefix = f"{alias}." if alias else ""
    inner = "".join(
        f',\n                    TRY_CAST({prefix}"{n}" AS {t}) AS "{n}"' for n, t in extras
    )
    outer = "".join(f',\n                "{n}"' for n, _ in extras)
    return inner, outer


@retry_with_backoff(max_attempts=3, exceptions=(duckdb.IOException, OSError))
def clean_transactions():
    """Deduplicate, drop null PKs, validate positive amounts, cast types.
    Handles multiple column naming conventions via COALESCE fallbacks.
    When union_by_name=true merges CSVs with different schemas, both column
    names exist but only one will be non-NULL per row."""
    if not _has_files("transactions_*.csv"):
        print("[Cleaner] No transactions CSVs found - skipping")
        return False
    glob_path = _glob("transactions_*.csv")
    
    # Discover all columns (with inferred types) across all CSV files
    try:
        col_types = _describe_columns(glob_path)
    except Exception as e:
        print(f"[Cleaner] Cannot read transactions CSVs: {e}")
        return False
    cols = [name for name, _ in col_types]

    print(f"[Cleaner] Detected columns: {cols}")
    
    # Build COALESCE expressions — cast each part to target type BEFORE coalescing
    # to avoid type mismatches (e.g., TIMESTAMP vs VARCHAR)
    
    # transaction_id (all cast to VARCHAR) — skip entirely if no known column exists
    tid_parts = [f'TRY_CAST("{c}" AS VARCHAR)' for c in ['transaction_id', 'invoice', 'order_id', 'invoice_no'] if c in cols]
    if not tid_parts:
        print("[Cleaner] WARNING: No transaction_id-equivalent column found. Skipping transactions.")
        return False
    tid_expr = f"COALESCE({', '.join(tid_parts)})"

    # product_id (all cast to VARCHAR). product_id is part of the fact grain, so a
    # row without one is dropped (WHERE prod_id IS NOT NULL) rather than collapsed
    # into a single fake 'UNKNOWN' product.
    pid_parts = [f'TRY_CAST("{c}" AS VARCHAR)' for c in ['product_id', 'stockcode', 'sku', 'item_id', 'product_code'] if c in cols]
    pid_expr = f"COALESCE({', '.join(pid_parts)})" if pid_parts else "CAST(NULL AS VARCHAR)"

    # user_id (all cast to VARCHAR — handles numeric user IDs like 17850.0).
    # No synthetic fallback: a missing/NULL user_id stays NULL and resolves to the
    # "unknown customer" sentinel (user_key = fk_null_value) at fact-join time.
    # Collapsing them into one fake "U000" would create a bogus mega-customer.
    uid_parts = [f'TRY_CAST("{c}" AS VARCHAR)' for c in ['user_id', 'customer_id', 'client_id', 'customerid'] if c in cols]
    uid_expr = f"COALESCE({', '.join(uid_parts)})" if uid_parts else "CAST(NULL AS VARCHAR)"
    
    # timestamp — try ISO cast first, then common slash-separated formats (MM/DD/YYYY, DD/MM/YYYY)
    # all_varchar=true in the read means the column arrives as a string, so TRY_CAST handles
    # ISO strings while TRY_STRPTIME handles date-only formats like "08/11/2017"
    ts_parts = []
    for c in ['timestamp', 'invoicedate', 'date', 'order_date', 'invoice_date']:
        if c in cols:
            ts_parts += [
                f'TRY_CAST("{c}" AS TIMESTAMP)',
                f'TRY_STRPTIME("{c}", \'%m/%d/%Y\')',
                f'TRY_STRPTIME("{c}", \'%d/%m/%Y\')',
                f'TRY_STRPTIME("{c}", \'%Y-%m-%d\')',
            ]
    ts_expr = f"COALESCE({', '.join(ts_parts)})" if ts_parts else "CURRENT_TIMESTAMP"
    
    # amount (try amount, price*quantity, price — all cast to DOUBLE)
    amt_candidates = []
    if 'amount' in cols:
        amt_candidates.append('TRY_CAST("amount" AS DOUBLE)')
    if 'price' in cols and 'quantity' in cols:
        amt_candidates.append('TRY_CAST("price" AS DOUBLE) * TRY_CAST("quantity" AS DOUBLE)')
    if 'price' in cols:
        amt_candidates.append('TRY_CAST("price" AS DOUBLE)')
    if 'total' in cols:
        amt_candidates.append('TRY_CAST("total" AS DOUBLE)')
    amt_expr = f"COALESCE({', '.join(amt_candidates)}, 0)" if amt_candidates else "0"
    
    # store_id (all cast to VARCHAR). No synthetic fallback — a missing store_id
    # stays NULL and resolves to store_key = fk_null_value at fact-join time.
    sid_parts = [f'TRY_CAST("{c}" AS VARCHAR)' for c in ['store_id', 'country', 'location', 'branch'] if c in cols]
    sid_expr = f"COALESCE({', '.join(sid_parts)})" if sid_parts else "CAST(NULL AS VARCHAR)"

    # region — prefer the explicit Region/region column; normalise Kaggle's "United States"
    # store_id by replacing any store_id that contains a space with the region value
    reg_parts = [f'TRY_CAST("{c}" AS VARCHAR)' for c in ['region'] if c in cols]
    reg_expr = f"COALESCE({', '.join(reg_parts)}, 'Unknown')" if reg_parts else "'Unknown'"
    # If store_id contains a space it's a country/place name, not a real store code — use region instead
    norm_sid_expr = f"CASE WHEN POSITION(' ' IN COALESCE({sid_expr}, '')) > 0 THEN {reg_expr} ELSE {sid_expr} END"

    # Schema-agnostic pass-through: every column not consumed by a canonical mapping
    # is carried forward with its inferred type so the AI analyst can query it.
    consumed = {c for c in [
        'transaction_id', 'invoice', 'order_id', 'invoice_no',
        'product_id', 'stockcode', 'sku', 'item_id', 'product_code',
        'user_id', 'customer_id', 'client_id', 'customerid',
        'timestamp', 'invoicedate', 'date', 'order_date', 'invoice_date',
        'amount', 'price', 'quantity', 'total',
        'store_id', 'country', 'location', 'branch', 'region',
    ] if c in cols}
    reserved = {'transaction_id', 'user_id', 'product_id', 'timestamp', 'amount', 'store_id', 'region'}
    extras = _extra_columns(col_types, consumed, reserved)
    extra_inner, extra_outer = _extra_clauses(extras)

    out_path = os.path.join(SILVER_DIR, "transactions.parquet").replace(chr(92), "/")

    # Use aliases in DISTINCT ON to avoid expression repetition
    duckdb.sql(f"""
        COPY (
            SELECT DISTINCT ON (txn_id, prod_id)
                txn_id   AS transaction_id,
                uid      AS user_id,
                prod_id  AS product_id,
                ts       AS timestamp,
                amt      AS amount,
                sid      AS store_id,
                reg      AS region{extra_outer}
            FROM (
                SELECT
                    {tid_expr}       AS txn_id,
                    {uid_expr}       AS uid,
                    {pid_expr}       AS prod_id,
                    {ts_expr}        AS ts,
                    {amt_expr}       AS amt,
                    {norm_sid_expr}  AS sid,
                    {reg_expr}       AS reg{extra_inner}
                FROM read_csv('{glob_path}', union_by_name=true, all_varchar=true)
            ) sub
            WHERE txn_id IS NOT NULL
              AND prod_id IS NOT NULL
              AND amt > 0
            ORDER BY txn_id, prod_id, ts
        ) TO '{out_path}' (FORMAT PARQUET)
    """)
    cnt = duckdb.sql(f"SELECT COUNT(*) FROM '{out_path}'").fetchone()[0]
    print(f"[Cleaner] Silver transactions: {cnt} rows")
    return True




@retry_with_backoff(max_attempts=3, exceptions=(duckdb.IOException, OSError))
def clean_users():
    """Deduplicate on user_id, keeping the LATEST record."""
    if not _has_files("users_*.csv"):
        print("[Cleaner] No users CSVs found - skipping")
        return False
    glob_path = _glob("users_*.csv")
    duckdb.sql(f"""
        COPY (
            SELECT DISTINCT ON (user_id)
                TRY_CAST(user_id    AS VARCHAR)                 AS user_id,
                TRY_CAST(name       AS VARCHAR)                 AS name,
                TRY_CAST(email      AS VARCHAR)                 AS email,
                COALESCE(TRY_CAST(city AS VARCHAR), 'Unknown') AS city,
                TRY_CAST(signup_date AS DATE)                   AS signup_date
            FROM read_csv('{glob_path}', union_by_name=true, all_varchar=true, filename=true)
            WHERE TRY_CAST(user_id AS VARCHAR) IS NOT NULL
            ORDER BY user_id, filename DESC, TRY_CAST(signup_date AS DATE) DESC NULLS LAST
        ) TO '{os.path.join(SILVER_DIR, "users.parquet").replace(chr(92), "/")}' (FORMAT PARQUET)
    """)
    cnt = duckdb.sql(f"""
        SELECT COUNT(*) FROM '{os.path.join(SILVER_DIR, "users.parquet").replace(chr(92), "/")}'
    """).fetchone()[0]
    print(f"[Cleaner] Silver users: {cnt} rows")
    return True


@retry_with_backoff(max_attempts=3, exceptions=(duckdb.IOException, OSError))
def clean_products():
    """Deduplicate on product_id, derive price from silver transactions when missing.
    Normalises the product display-name from any context-specific column
    (product_name, pastry_name, item_name, drink_name…) into a single
    'product_name' column so downstream Gold builders always find it."""
    if not _has_files("products_*.csv"):
        print("[Cleaner] No products CSVs found - skipping")
        return False
    glob_path = _glob("products_*.csv")

    try:
        col_types = _describe_columns(glob_path)
    except Exception as e:
        print(f"[Cleaner] Cannot read products CSVs: {e}")
        return False
    cols = [name for name, _ in col_types]

    # Normalise display name from whichever context-specific column is present
    name_candidates = ['product_name', 'pastry_name', 'item_name', 'drink_name', 'name', 'title']
    name_parts = [f'TRY_CAST("{c}" AS VARCHAR)' for c in name_candidates if c in cols]
    name_expr = f"COALESCE({', '.join(name_parts)})" if name_parts else "'Unknown'"

    # Schema-agnostic pass-through: carry every extra product attribute forward
    # (e.g. bake_time_minutes, shelf_life_hours, size, color, season).
    p_consumed = {c for c in (name_candidates + ['product_id', 'category', 'price']) if c in cols}
    p_reserved = {'product_id', 'product_name', 'category', 'price'}
    p_extras = _extra_columns(col_types, p_consumed, p_reserved)
    extra_inner, _ = _extra_clauses(p_extras)
    extra_outer = "".join(f',\n                p."{n}"' for n, _ in p_extras)

    out_path = os.path.join(SILVER_DIR, "products.parquet").replace(chr(92), "/")
    silver_txn = os.path.join(SILVER_DIR, "transactions.parquet").replace(chr(92), "/")

    # Derive prices from silver transactions when the products CSV has no price.
    # clean_transactions always runs first, so the parquet is already up to date.
    txn_clause = ""
    price_expr = "COALESCE(TRY_CAST(p.price AS DOUBLE), 0)"
    if os.path.exists(os.path.join(SILVER_DIR, "transactions.parquet")):
        txn_clause = f"""
            LEFT JOIN (
                SELECT product_id, ROUND(AVG(amount), 2) AS avg_price
                FROM '{silver_txn}'
                GROUP BY product_id
            ) t ON p.product_id = t.product_id"""
        # Use the CSV price if non-zero, otherwise fall back to average transaction amount
        price_expr = "COALESCE(NULLIF(TRY_CAST(p.price AS DOUBLE), 0), t.avg_price, 0)"

    duckdb.sql(f"""
        COPY (
            SELECT DISTINCT ON (p.product_id)
                p.product_id                              AS product_id,
                p.product_name                            AS product_name,
                COALESCE(p.category, 'General')::VARCHAR  AS category,
                {price_expr}                              AS price{extra_outer}
            FROM (
                SELECT
                    TRY_CAST(product_id AS VARCHAR)  AS product_id,
                    {name_expr}                      AS product_name,
                    TRY_CAST(category AS VARCHAR)    AS category,
                    TRY_CAST(price AS DOUBLE)        AS price{extra_inner}
                FROM read_csv('{glob_path}', union_by_name=true, all_varchar=true)
                WHERE product_id IS NOT NULL
            ) p{txn_clause}
            ORDER BY p.product_id, {price_expr} DESC NULLS LAST
        ) TO '{out_path}' (FORMAT PARQUET)
    """)
    cnt = duckdb.sql(f"SELECT COUNT(*) FROM '{out_path}'").fetchone()[0]
    print(f"[Cleaner] Silver products: {cnt} rows")
    return True


@retry_with_backoff(max_attempts=3, exceptions=(duckdb.IOException, OSError))
def clean_inventory():
    """Clean inventory data, validate stock levels.
    Resilient to missing optional columns (store_id, reorder_point, etc.)."""
    if not _has_files("inventory_*.csv"):
        print("[Cleaner] No inventory CSVs found - skipping")
        return False
    glob_path = _glob("inventory_*.csv")

    try:
        col_types = _describe_columns(glob_path)
    except Exception as e:
        print(f"[Cleaner] Cannot read inventory CSVs: {e}")
        return False
    cols = [name for name, _ in col_types]

    # Detect product_id column (required)
    pid_parts = [f'TRY_CAST("{c}" AS VARCHAR)' for c in ['product_id', 'product_code', 'sku', 'item_id'] if c in cols]
    if not pid_parts:
        print("[Cleaner] WARNING: No product_id column found in inventory CSVs. Skipping.")
        return False
    pid_expr = f"COALESCE({', '.join(pid_parts)})"

    # store_id: no synthetic fallback — a missing store resolves to store_key =
    # fk_null_value at fact-join time rather than a fabricated 'S001' store.
    sid_parts = [f'TRY_CAST("{c}" AS VARCHAR)' for c in ['store_id', 'location_id', 'branch_id', 'store'] if c in cols]
    sid_expr = f"COALESCE({', '.join(sid_parts)})" if sid_parts else "CAST(NULL AS VARCHAR)"

    stock_parts = [f'TRY_CAST("{c}" AS INTEGER)' for c in ['stock_level', 'stock', 'qty_on_hand', 'on_hand', 'quantity'] if c in cols]
    stock_expr = f"COALESCE({', '.join(stock_parts)}, 0)" if stock_parts else "0"

    reorder_parts = [f'TRY_CAST("{c}" AS INTEGER)' for c in ['reorder_point', 'reorder_level', 'min_stock', 'safety_stock'] if c in cols]
    reorder_expr = f"COALESCE({', '.join(reorder_parts)}, 10)" if reorder_parts else "10"

    date_parts = [f'TRY_CAST("{c}" AS DATE)' for c in ['last_restock_date', 'restock_date', 'replenish_date', 'last_updated'] if c in cols]
    date_expr = f"COALESCE({', '.join(date_parts)}, CURRENT_DATE)" if date_parts else "CURRENT_DATE"

    status_parts = [f'TRY_CAST("{c}" AS VARCHAR)' for c in ['stock_status', 'availability', 'status'] if c in cols]
    status_expr = f"COALESCE({', '.join(status_parts)}, CASE WHEN ({stock_expr}) = 0 THEN 'out_of_stock' WHEN ({stock_expr}) <= ({reorder_expr}) THEN 'low_stock' ELSE 'in_stock' END)" if status_parts else f"CASE WHEN ({stock_expr}) = 0 THEN 'out_of_stock' WHEN ({stock_expr}) <= ({reorder_expr}) THEN 'low_stock' ELSE 'in_stock' END"

    # Schema-agnostic pass-through for any extra inventory attributes.
    inv_consumed = {c for c in [
        'product_id', 'product_code', 'sku', 'item_id',
        'store_id', 'location_id', 'branch_id', 'store',
        'stock_level', 'stock', 'qty_on_hand', 'on_hand', 'quantity',
        'reorder_point', 'reorder_level', 'min_stock', 'safety_stock',
        'last_restock_date', 'restock_date', 'replenish_date', 'last_updated',
        'stock_status', 'availability', 'status',
    ] if c in cols}
    inv_reserved = {'product_id', 'store_id', 'stock_level', 'reorder_point', 'last_restock_date', 'stock_status'}
    inv_extras = _extra_columns(col_types, inv_consumed, inv_reserved)
    extra_inner, _ = _extra_clauses(inv_extras)

    out_path = os.path.join(SILVER_DIR, "inventory.parquet").replace(chr(92), "/")
    duckdb.sql(f"""
        COPY (
            SELECT DISTINCT ON (product_id, store_id)
                {pid_expr}    AS product_id,
                {sid_expr}    AS store_id,
                {stock_expr}  AS stock_level,
                {reorder_expr} AS reorder_point,
                {date_expr}   AS last_restock_date,
                {status_expr} AS stock_status{extra_inner}
            FROM read_csv('{glob_path}', union_by_name=true, all_varchar=true)
            WHERE ({pid_expr}) IS NOT NULL
              AND ({stock_expr}) >= 0
            ORDER BY product_id, store_id
        ) TO '{out_path}' (FORMAT PARQUET)
    """)
    cnt = duckdb.sql(f"""
        SELECT COUNT(*) FROM '{os.path.join(SILVER_DIR, "inventory.parquet").replace(chr(92), "/")}'
    """).fetchone()[0]
    print(f"[Cleaner] Silver inventory: {cnt} rows")
    return True


@retry_with_backoff(max_attempts=3, exceptions=(duckdb.IOException, OSError))
def clean_shipments():
    """Clean shipment data, validate dates and costs."""
    if not _has_files("shipments_*.csv"):
        print("[Cleaner] No shipments CSVs found - skipping")
        return False
    glob_path = _glob("shipments_*.csv")

    try:
        col_types = _describe_columns(glob_path)
    except Exception as e:
        print(f"[Cleaner] Cannot read shipments CSVs: {e}")
        return False

    # Schema-agnostic pass-through for any extra shipment attributes.
    ship_canonical = {
        'shipment_id', 'transaction_id', 'origin_store_id', 'dest_store_id',
        'shipped_date', 'delivered_date', 'delivery_days', 'carrier',
        'tracking_number', 'status', 'shipping_cost',
    }
    ship_extras = _extra_columns(col_types, ship_canonical, ship_canonical)
    extra_inner, _ = _extra_clauses(ship_extras)

    duckdb.sql(f"""
        COPY (
            SELECT DISTINCT ON (shipment_id)
                TRY_CAST(shipment_id    AS VARCHAR) AS shipment_id,
                TRY_CAST(transaction_id AS VARCHAR) AS transaction_id,
                TRY_CAST(origin_store_id AS VARCHAR) AS origin_store_id,
                TRY_CAST(dest_store_id  AS VARCHAR) AS dest_store_id,
                TRY_CAST(shipped_date   AS DATE)    AS shipped_date,
                TRY_CAST(delivered_date AS DATE)    AS delivered_date,
                TRY_CAST(delivery_days  AS INTEGER) AS delivery_days,
                TRY_CAST(carrier        AS VARCHAR) AS carrier,
                TRY_CAST(tracking_number AS VARCHAR) AS tracking_number,
                TRY_CAST(status         AS VARCHAR) AS status,
                TRY_CAST(shipping_cost  AS DOUBLE)  AS shipping_cost{extra_inner}
            FROM read_csv('{glob_path}', union_by_name=true, all_varchar=true)
            WHERE TRY_CAST(shipment_id AS VARCHAR) IS NOT NULL
              AND COALESCE(TRY_CAST(shipping_cost AS DOUBLE), 0) >= 0
            ORDER BY shipment_id
        ) TO '{os.path.join(SILVER_DIR, "shipments.parquet").replace(chr(92), "/")}' (FORMAT PARQUET)
    """)
    cnt = duckdb.sql(f"""
        SELECT COUNT(*) FROM '{os.path.join(SILVER_DIR, "shipments.parquet").replace(chr(92), "/")}'
    """).fetchone()[0]
    print(f"[Cleaner] Silver shipments: {cnt} rows")
    return True


def clean_all():
    """Run all cleaners: Bronze -> Silver. Each is independent and optional."""
    _ensure_dirs()
    results = {}
    
    for name, func in [
        ("transactions", clean_transactions),
        ("users", clean_users),
        ("products", clean_products),
        ("inventory", clean_inventory),
        ("shipments", clean_shipments),
    ]:
        try:
            results[name] = func()
        except Exception as e:
            print(f"[Cleaner] {name} failed: {e}")
            results[name] = False
    
    cleaned = [k for k, v in results.items() if v]
    if cleaned:
        print(f"[Cleaner] Bronze -> Silver complete. Cleaned: {', '.join(cleaned)}")
    else:
        print("[Cleaner] No raw data files found to clean.")
    
    return results


if __name__ == "__main__":
    clean_all()
