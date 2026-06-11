"""
RetailNexus - Silver -> Gold Star Schema Builder
Builds dimension tables (dim_products, dim_stores, dim_dates) and fact_transactions
from Silver-layer Parquet files.  dim_users is handled by scd_logic.py.
All transformations via duckdb.sql().
Each builder is OPTIONAL — if its Silver source is missing, it is skipped.
"""
import os
import sys
from pathlib import Path

import duckdb

# Add project root to path for imports
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_PROJECT_ROOT))
from src.utils.retry_utils import retry_with_backoff
from src.analytics.schema_inspector import load_business_context, get_business_rules

_BASE = os.path.join(os.path.dirname(__file__), "..", "..")
SILVER_DIR = os.path.join(_BASE, "data", "silver")

# Respect the active context's gold_layer_path so bakery/clothing contexts
# write to their own Gold directories (data/gold_bakery, data/gold_clothing).
def _safe_under_root(path: str) -> str:
    """Resolve `path` and guarantee it stays within the project root before it is
    interpolated into DuckDB SQL. A context with a malicious gold_layer_path (e.g.
    '../../etc') can't be used to read/write outside the project."""
    resolved = Path(path).resolve()
    root = _PROJECT_ROOT.resolve()
    if root != resolved and root not in resolved.parents:
        raise ValueError(f"Gold layer path escapes project root: {resolved}")
    return str(resolved)


try:
    _ctx = load_business_context()
    GOLD_DIR = _safe_under_root(_PROJECT_ROOT / _ctx.get('gold_layer_path', 'data/gold'))
except Exception:
    GOLD_DIR = os.path.join(_BASE, "data", "gold")

# 'Unknown foreign key' sentinel for rows whose dimension key didn't resolve
# (config-driven, default -1). Writers here and readers in kpi_queries/nl_query
# all reference this same value.
try:
    _FK_NULL = int(get_business_rules().get("fk_null_value", -1))
except Exception:
    _FK_NULL = -1

SILVER_TXN = os.path.join(SILVER_DIR, "transactions.parquet").replace("\\", "/")
SILVER_PRODUCTS = os.path.join(SILVER_DIR, "products.parquet").replace("\\", "/")
GOLD_DIM_PRODUCTS = os.path.join(GOLD_DIR, "dim_products.parquet").replace("\\", "/")
GOLD_DIM_STORES = os.path.join(GOLD_DIR, "dim_stores.parquet").replace("\\", "/")
GOLD_DIM_DATES = os.path.join(GOLD_DIR, "dim_dates.parquet").replace("\\", "/")
GOLD_FACT_TXN = os.path.join(GOLD_DIR, "fact_transactions.parquet").replace("\\", "/")
GOLD_DIM_USERS = os.path.join(GOLD_DIR, "dim_users.parquet").replace("\\", "/")


def _ensure_gold():
    os.makedirs(GOLD_DIR, exist_ok=True)


def _silver_exists(filename: str) -> bool:
    """Check if a Silver-layer parquet file exists."""
    return os.path.isfile(os.path.join(SILVER_DIR, filename))


def _gold_exists(filename: str) -> bool:
    """Check if a Gold-layer parquet file or directory exists."""
    path = os.path.join(GOLD_DIR, filename)
    return os.path.isfile(path) or os.path.isdir(path)


def _atomic_write(temp_table: str, dest: str) -> None:
    """Write a DuckDB temp table to `dest` atomically: COPY to a .tmp file, drop the
    temp table, remove any existing destination, then rename. The rename is instant,
    so readers never observe a half-written file (no lock/partial-read window)."""
    import shutil
    temp_file = f"{dest}.tmp"
    try:
        duckdb.sql(f"COPY {temp_table} TO '{temp_file}' (FORMAT PARQUET)")
        duckdb.sql(f"DROP TABLE IF EXISTS {temp_table}")
        if os.path.exists(dest):
            if os.path.isdir(dest):
                shutil.rmtree(dest)
            else:
                os.remove(dest)
        os.rename(temp_file, dest)
    except Exception:
        try:
            duckdb.sql(f"DROP TABLE IF EXISTS {temp_table}")
        except Exception:
            pass
        if os.path.exists(temp_file):
            try:
                os.remove(temp_file)
            except Exception:
                pass
        raise


@retry_with_backoff(max_attempts=3, exceptions=(duckdb.IOException, OSError))
def build_dim_products():
    """Straight copy from Silver with a surrogate key."""
    if not _silver_exists("products.parquet"):
        print("[StarSchema] No Silver products - skipping dim_products")
        return False
    # p.* carries product_id, product_name, category, price AND any extra product
    # attributes preserved by the cleaner (size, color, shelf_life_hours, ...).
    duckdb.sql(f"""
        COPY (
            SELECT
                ROW_NUMBER() OVER (ORDER BY p.product_id)::INTEGER AS product_key,
                p.*
            FROM '{SILVER_PRODUCTS}' p
        ) TO '{GOLD_DIM_PRODUCTS}' (FORMAT PARQUET)
    """)
    cnt = duckdb.sql(f"SELECT COUNT(*) FROM '{GOLD_DIM_PRODUCTS}'").fetchone()[0]
    print(f"[StarSchema] dim_products: {cnt} rows")
    return True


@retry_with_backoff(max_attempts=3, exceptions=(duckdb.IOException, OSError))
def build_dim_stores():
    """Extract distinct stores with their actual region from silver transactions."""
    if not _silver_exists("transactions.parquet"):
        print("[StarSchema] No Silver transactions - skipping dim_stores")
        return False

    # Check whether silver transactions has a region column (added by cleaner after fix)
    cols = [r[0].lower() for r in duckdb.sql(f"DESCRIBE SELECT * FROM '{SILVER_TXN}'").fetchall()]
    if 'region' in cols:
        region_expr = "MAX(region)"  # MAX ignores NULLs; same region per store, so any non-null wins
    else:
        # Fallback for silver built before the region column was added
        region_expr = "'Unknown'"

    duckdb.sql(f"""
        COPY (
            SELECT
                ROW_NUMBER() OVER (ORDER BY store_id)::INTEGER AS store_key,
                store_id,
                COALESCE({region_expr}, 'Unknown') AS region
            FROM '{SILVER_TXN}'
            WHERE store_id IS NOT NULL
            GROUP BY store_id
            ORDER BY store_id
        ) TO '{GOLD_DIM_STORES}' (FORMAT PARQUET)
    """)
    cnt = duckdb.sql(f"SELECT COUNT(*) FROM '{GOLD_DIM_STORES}'").fetchone()[0]
    print(f"[StarSchema] dim_stores: {cnt} rows")
    return True


@retry_with_backoff(max_attempts=3, exceptions=(duckdb.IOException, OSError))
def build_dim_dates():
    """Generate a date dimension from the range of transaction timestamps."""
    if not _silver_exists("transactions.parquet"):
        print("[StarSchema] No Silver transactions - skipping dim_dates")
        return False
    duckdb.sql(f"""
        COPY (
            SELECT
                CAST(STRFTIME(d.date_val, '%Y%m%d') AS INTEGER) AS date_key,
                d.date_val::DATE                                AS full_date,
                EXTRACT(YEAR FROM d.date_val)::INTEGER          AS year,
                EXTRACT(QUARTER FROM d.date_val)::INTEGER       AS quarter,
                EXTRACT(MONTH FROM d.date_val)::INTEGER         AS month,
                DAYNAME(d.date_val)                             AS day_of_week,
                CASE WHEN DAYOFWEEK(d.date_val) IN (0, 6) THEN TRUE ELSE FALSE END AS is_weekend
            FROM (
                SELECT UNNEST(
                    GENERATE_SERIES(
                        (SELECT MIN(timestamp)::DATE FROM '{SILVER_TXN}'),
                        (SELECT MAX(timestamp)::DATE FROM '{SILVER_TXN}'),
                        INTERVAL 1 DAY
                    )
                ) AS date_val
            ) d
        ) TO '{GOLD_DIM_DATES}' (FORMAT PARQUET)
    """)
    cnt = duckdb.sql(f"SELECT COUNT(*) FROM '{GOLD_DIM_DATES}'").fetchone()[0]
    print(f"[StarSchema] dim_dates: {cnt} rows")
    return True


@retry_with_backoff(max_attempts=3, exceptions=(duckdb.IOException, OSError))
def build_fact_transactions():
    """
    Join Silver transactions with Gold dim tables to produce the fact table.
    Handles missing dims by using LEFT JOINs with fallback values.
    """
    if not _silver_exists("transactions.parquet"):
        print("[StarSchema] No Silver transactions - skipping fact_transactions")
        return False

    # Build the query dynamically based on available dims
    select_parts = [
        "t.transaction_id",
        "CAST(STRFTIME(t.timestamp, '%Y%m%d') AS INTEGER) AS date_key",
        "t.timestamp",
        "t.amount",
    ]
    join_parts = []

    if _gold_exists("dim_users.parquet"):
        select_parts.append(f"COALESCE(du.surrogate_key, {_FK_NULL}) AS user_key")
        join_parts.append(f"LEFT JOIN '{GOLD_DIM_USERS}' du ON t.user_id = du.user_id AND du.is_current = TRUE")
    else:
        select_parts.append(f"{_FK_NULL} AS user_key")

    if _gold_exists("dim_products.parquet"):
        select_parts.append(f"COALESCE(dp.product_key, {_FK_NULL}) AS product_key")
        join_parts.append(f"LEFT JOIN '{GOLD_DIM_PRODUCTS}' dp ON t.product_id = dp.product_id")
    else:
        select_parts.append(f"{_FK_NULL} AS product_key")

    if _gold_exists("dim_stores.parquet"):
        select_parts.append(f"COALESCE(ds.store_key, {_FK_NULL}) AS store_key")
        select_parts.append("COALESCE(ds.region, 'Unknown') AS region")
        join_parts.append(f"LEFT JOIN '{GOLD_DIM_STORES}' ds ON t.store_id = ds.store_id")
    else:
        select_parts.append(f"{_FK_NULL} AS store_key")
        select_parts.append("'Unknown' AS region")

    # Schema-agnostic pass-through: carry every extra Silver column into the fact
    # table so the AI analyst can query it (schema_inspector discovers Gold at runtime).
    # Exclude both the canonical Silver columns and the derived key/output aliases
    # so an uploaded column can never collide with a generated one.
    _txn_canonical = {'transaction_id', 'user_id', 'product_id', 'timestamp', 'amount', 'store_id', 'region'}
    _txn_derived = {'date_key', 'user_key', 'product_key', 'store_key'}
    _silver_cols = [r[0].lower() for r in duckdb.sql(f"DESCRIBE SELECT * FROM '{SILVER_TXN}'").fetchall()]
    for _c in _silver_cols:
        if _c not in _txn_canonical and _c not in _txn_derived:
            select_parts.append(f't."{_c}"')

    select_clause = ",\n            ".join(select_parts)
    join_clause = "\n        ".join(join_parts)

    duckdb.sql(f"""
        CREATE OR REPLACE TABLE fact_transactions_temp AS
        SELECT
            {select_clause}
        FROM '{SILVER_TXN}' t
        {join_clause}
    """)

    # Temp-file + atomic rename so the backend always reads a complete, valid file.
    _atomic_write("fact_transactions_temp", GOLD_FACT_TXN)

    cnt = duckdb.sql(f"SELECT COUNT(*) FROM '{GOLD_FACT_TXN}'").fetchone()[0]
    print(f"[StarSchema] fact_transactions: {cnt} rows")
    return True


@retry_with_backoff(max_attempts=3, exceptions=(duckdb.IOException, OSError))
def build_fact_inventory():
    """Build inventory fact table from Silver inventory data."""
    SILVER_INVENTORY = os.path.join(SILVER_DIR, "inventory.parquet").replace("\\", "/")
    GOLD_FACT_INVENTORY = os.path.join(GOLD_DIR, "fact_inventory.parquet").replace("\\", "/")
    
    if not _silver_exists("inventory.parquet"):
        print("[StarSchema] No Silver inventory - skipping fact_inventory")
        return False

    # Forward-carry any extra Silver inventory columns into the fact table.
    _inv_canonical = {'product_id', 'store_id', 'stock_level', 'reorder_point', 'last_restock_date', 'stock_status'}
    _inv_derived = {'product_key', 'store_key', 'region', 'date_key', 'needs_reorder', 'days_since_restock'}
    _inv_cols = [r[0].lower() for r in duckdb.sql(f"DESCRIBE SELECT * FROM '{SILVER_INVENTORY}'").fetchall()]
    _inv_extra = "".join(f',\n            i."{c}"' for c in _inv_cols if c not in _inv_canonical and c not in _inv_derived)

    duckdb.sql(f"""
        CREATE OR REPLACE TABLE fact_inventory_temp AS
        SELECT
            COALESCE(dp.product_key, {_FK_NULL})                      AS product_key,
            COALESCE(ds.store_key, {_FK_NULL})                        AS store_key,
            COALESCE(ds.region, 'Unknown')                            AS region,
            CAST(STRFTIME(i.last_restock_date, '%Y%m%d') AS INTEGER)  AS date_key,
            i.stock_level,
            i.reorder_point,
            i.last_restock_date,
            i.stock_status,
            CASE WHEN i.stock_level <= i.reorder_point THEN TRUE ELSE FALSE END AS needs_reorder,
            DATEDIFF('day', i.last_restock_date, CURRENT_DATE)        AS days_since_restock{_inv_extra}
        FROM '{SILVER_INVENTORY}' i
        LEFT JOIN '{GOLD_DIM_PRODUCTS}' dp ON i.product_id = dp.product_id
        LEFT JOIN '{GOLD_DIM_STORES}'   ds ON i.store_id   = ds.store_id
    """)

    _atomic_write("fact_inventory_temp", GOLD_FACT_INVENTORY)
    cnt = duckdb.sql(f"SELECT COUNT(*) FROM '{GOLD_FACT_INVENTORY}'").fetchone()[0]
    print(f"[StarSchema] fact_inventory: {cnt} rows")
    return True


@retry_with_backoff(max_attempts=3, exceptions=(duckdb.IOException, OSError))
def build_fact_shipments():
    """Build shipments fact table from Silver shipment data."""
    SILVER_SHIPMENTS = os.path.join(SILVER_DIR, "shipments.parquet").replace("\\", "/")
    GOLD_FACT_SHIPMENTS = os.path.join(GOLD_DIR, "fact_shipments.parquet").replace("\\", "/")
    
    if not _silver_exists("shipments.parquet"):
        print("[StarSchema] No Silver shipments - skipping fact_shipments")
        return False

    # Delivery SLA thresholds are config-driven (business_rules.delivery_sla).
    _rules = get_business_rules()
    _sla = _rules.get("delivery_sla", {})
    _fast = int(_sla.get("fast_max_days", 3))
    _normal = int(_sla.get("normal_max_days", 7))

    # Forward-carry any extra Silver shipment columns into the fact table.
    _ship_canonical = {
        'shipment_id', 'transaction_id', 'origin_store_id', 'dest_store_id',
        'shipped_date', 'delivered_date', 'delivery_days', 'carrier',
        'tracking_number', 'status', 'shipping_cost',
    }
    _ship_derived = {'origin_store_key', 'dest_store_key', 'origin_region', 'dest_region', 'date_key', 'delivery_category'}
    _ship_cols = [r[0].lower() for r in duckdb.sql(f"DESCRIBE SELECT * FROM '{SILVER_SHIPMENTS}'").fetchall()]
    _ship_extra = "".join(f',\n            s."{c}"' for c in _ship_cols if c not in _ship_canonical and c not in _ship_derived)

    duckdb.sql(f"""
        CREATE OR REPLACE TABLE fact_shipments_temp AS
        SELECT
            s.shipment_id,
            s.transaction_id,
            COALESCE(ds_origin.store_key, {_FK_NULL})                  AS origin_store_key,
            COALESCE(ds_dest.store_key, {_FK_NULL})                    AS dest_store_key,
            COALESCE(ds_origin.region, 'Unknown')                      AS origin_region,
            COALESCE(ds_dest.region, 'Unknown')                        AS dest_region,
            CAST(STRFTIME(s.shipped_date, '%Y%m%d') AS INTEGER)        AS date_key,
            s.shipped_date,
            s.delivered_date,
            s.delivery_days,
            s.carrier,
            s.tracking_number,
            s.status,
            s.shipping_cost,
            CASE
                WHEN s.status = 'delivered' AND s.delivery_days <= {_fast}   THEN 'fast'
                WHEN s.status = 'delivered' AND s.delivery_days <= {_normal} THEN 'normal'
                WHEN s.status = 'delivered' THEN 'slow'
                WHEN s.status = 'delayed'   THEN 'delayed'
                ELSE 'pending'
            END AS delivery_category{_ship_extra}
        FROM '{SILVER_SHIPMENTS}' s
        LEFT JOIN '{GOLD_DIM_STORES}' ds_origin ON s.origin_store_id = ds_origin.store_id
        LEFT JOIN '{GOLD_DIM_STORES}' ds_dest   ON s.dest_store_id   = ds_dest.store_id
    """)

    _atomic_write("fact_shipments_temp", GOLD_FACT_SHIPMENTS)
    cnt = duckdb.sql(f"SELECT COUNT(*) FROM '{GOLD_FACT_SHIPMENTS}'").fetchone()[0]
    print(f"[StarSchema] fact_shipments: {cnt} rows")
    return True


def build_star_schema():
    """Build all Gold-layer tables (excluding dim_users, handled by SCD).
    Each builder is independent — missing Silver files are skipped."""
    _ensure_gold()
    results = {}
    
    for name, func in [
        ("dim_products", build_dim_products),
        ("dim_stores", build_dim_stores),
        ("dim_dates", build_dim_dates),
        ("fact_transactions", build_fact_transactions),
        ("fact_inventory", build_fact_inventory),
        ("fact_shipments", build_fact_shipments),
    ]:
        try:
            results[name] = func()
        except Exception as e:
            print(f"[StarSchema] {name} failed: {e}")
            results[name] = False
    
    built = [k for k, v in results.items() if v]
    if built:
        print(f"[StarSchema] Silver -> Gold complete. Built: {', '.join(built)}")
    else:
        print("[StarSchema] No Silver data available to build Gold layer.")
    
    return results


if __name__ == "__main__":
    build_star_schema()
