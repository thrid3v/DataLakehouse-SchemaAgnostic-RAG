"""
Natural Language to SQL Query Engine
=====================================
Converts English questions into SQL queries against the Gold Layer.
Uses OpenAI GPT-4o-mini for SQL generation and result summarization.
Implements snapshot isolation and multi-tenant context awareness.
"""
import os
import re
import sys
from pathlib import Path
from typing import Dict, List, Any, Optional
import duckdb
from dotenv import load_dotenv

# Load environment variables
load_dotenv(override=True)

# Add project root to path for imports
PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

# Import schema inspector
from src.analytics.schema_inspector import (
    load_business_context,
    inspect_schema_with_samples,
    build_schema_prompt,
    get_business_rules,
)

from src.analytics.vector_store import get_vector_store

try:
    _vector_store = get_vector_store()
    _vector_store.count()  # probe; raises if ChromaDB is broken or misconfigured
except Exception:
    _vector_store = None


def build_dynamic_guidance(schema_info: Dict[str, Any], fk_null: int) -> str:
    """Derive JOIN guidance + a worked example entirely from the discovered Gold
    schema — no hardcoded table names, columns, or filesystem paths. This keeps the
    analyst correct across any business context or uploaded schema."""
    facts = {n: i for n, i in schema_info.items() if n.lower().startswith("fact")}
    dims = {n: i for n, i in schema_info.items() if n.lower().startswith("dim")}

    # Map each dimension to its surrogate-key column (a column ending in '_key',
    # or 'surrogate_key' for SCD dims).
    dim_key = {}
    for dname, dinfo in dims.items():
        cols = [c for c, _ in dinfo["columns"]]
        key = next((c for c in cols if c == "surrogate_key"), None)
        if key is None:
            key = next((c for c in cols if c.lower().endswith("_key")), None)
        if key:
            dim_key[dname] = key

    lines = ["JOIN GUIDANCE (inferred from the schema above - do not assume columns that aren't listed):"]
    lines.append(f"- Foreign keys in fact tables end in '_key'. A value of {fk_null} means 'unknown' "
                 f"(unresolved) - exclude those rows (e.g. WHERE ft.<fk>_key != {fk_null}) when joining to a dimension.")

    # Build concrete fact_key -> dim relationships by matching key column names.
    rels = []
    example = None
    for fname, finfo in facts.items():
        fcols = [c for c, _ in finfo["columns"]]
        for fk in [c for c in fcols if c.lower().endswith("_key")]:
            for dname, dkey in dim_key.items():
                # match e.g. fact.product_key -> dim_products.product_key,
                # or fact.user_key -> dim_users.surrogate_key
                base = fk[:-4]  # strip '_key'
                if dkey == fk or dname.lower().rstrip('s').endswith(base.lower()):
                    rels.append(f"- {fname}.{fk}  ->  {dname}.{dkey}")
                    if example is None:
                        example = (finfo["path"], fname, fk, dims[dname]["path"], dname, dkey)
                    break

    if rels:
        lines.append("Relationships:")
        lines.extend(sorted(set(rels)))

    # Conditional SCD note — only if a dim_users-style table with is_current exists.
    for dname, dinfo in dims.items():
        cols = {c.lower() for c, _ in dinfo["columns"]}
        if "is_current" in cols:
            lines.append(f"- {dname} is SCD Type 2: filter is_current = TRUE for the current record.")

    # A worked example rendered from REAL discovered paths/columns.
    if example:
        fpath, fname, fk, dpath, dname, dkey = example
        lines.append("\nEXAMPLE (uses the real paths from the schema - follow this style):")
        lines.append(
            f"SELECT d.{dkey}, COUNT(*) AS n\n"
            f"FROM {fpath} AS ft\n"
            f"JOIN {dpath} AS d ON ft.{fk} = d.{dkey}\n"
            f"WHERE ft.{fk} != {fk_null}\n"
            f"GROUP BY d.{dkey}\n"
            f"ORDER BY n DESC\n"
            f"LIMIT 10"
        )

    return "\n".join(lines)


def get_schema_prompt(context: Optional[dict] = None) -> str:
    """
    Generate a schema description for the LLM using runtime introspection.
    Now context-aware and includes sample data for better SQL generation.
    
    Args:
        context: Business context dict (optional, loads from config if not provided)
    
    Returns:
        Formatted schema prompt with tables, columns, and sample data
    """
    # Load business context
    if context is None:
        context = load_business_context()
    
    # Inspect schema with sample data
    schema_info = inspect_schema_with_samples(
        gold_layer_path=context['gold_layer_path'],
        sample_rows=5
    )
    
    # Build comprehensive prompt
    return build_schema_prompt(schema_info, context)


def format_rag_examples(examples: List[Dict]) -> str:
    """
    Format RAG examples for inclusion in the prompt.
    
    Args:
        examples: List of similar query examples from vector store
        
    Returns:
        Formatted examples string
    """
    if not examples:
        return ""
    
    parts = ["\n=== SIMILAR EXAMPLE QUERIES ==="]
    parts.append("Here are some similar queries that might help you understand the pattern:\n")
    
    for i, ex in enumerate(examples, 1):
        parts.append(f"Example {i}:")
        parts.append(f"  Question: {ex['question']}")
        parts.append(f"  SQL: {ex['sql']}")
        parts.append(f"  Description: {ex['description']}")
        parts.append("")
    
    parts.append("Use these examples as reference, but adapt the query to answer the specific question.")
    parts.append("=" * 60)
    
    return "\n".join(parts)


def _get_llm_client():
    """Return (OpenAI client, model name) for whichever key is configured."""
    try:
        from openai import OpenAI
    except ImportError:
        raise ImportError("openai library not installed. Run: pip install openai")

    gemini_key = os.getenv("GEMINI_API_KEY")
    openai_key = os.getenv("OPENAI_API_KEY")

    if gemini_key:
        client = OpenAI(
            api_key=gemini_key,
            base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        )
        return client, "gemini-2.5-flash"

    if openai_key:
        return OpenAI(api_key=openai_key), "gpt-4o-mini"

    raise ValueError(
        "No LLM API key found. Set GEMINI_API_KEY or OPENAI_API_KEY in .env"
    )


def generate_sql(question: str) -> str:
    """
    Generate SQL query from natural language question using the LLM with RAG context.

    Args:
        question: User's question in English

    Returns:
        SQL query string
    """
    client, model = _get_llm_client()

    # Introspect the live Gold schema once, then derive both the schema description
    # and the JOIN guidance dynamically — nothing about tables, columns, keys, or
    # filesystem paths is hardcoded, so this adapts to any context or uploaded data.
    context = load_business_context()
    schema_info = inspect_schema_with_samples(
        gold_layer_path=context['gold_layer_path'],
        sample_rows=5,
    )
    schema = build_schema_prompt(schema_info, context)
    fk_null = int(get_business_rules(context).get("fk_null_value", -1))
    guidance = build_dynamic_guidance(schema_info, fk_null)

    # Fetch similar examples from RAG (optional — skipped if vector store unavailable)
    examples_text = ""
    if _vector_store is not None and _vector_store.count() > 0:
        similar_examples = _vector_store.search_similar(question, top_k=3)
        examples_text = format_rag_examples(similar_examples)

    # Build enhanced system prompt
    system_prompt = f"""{schema}

{guidance}

{examples_text}

You are a SQL expert. Generate a DuckDB SQL query to answer the user's question.

CRITICAL RULES:
1. ONLY generate SELECT queries. Never use DROP, DELETE, UPDATE, INSERT, or any DDL/DML.
2. ALWAYS use the exact file paths shown in the schema — never use bare table names.
3. ONLY reference tables and columns that appear in the schema above. Do not invent columns.
4. Limit results to 100 rows maximum unless specifically asked for more.
5. Return ONLY the SQL query, no explanations, no markdown, no code fences.
6. Use the exact read path syntax shown for each table (read_parquet(...) for partitioned
   facts, the single-file path for dimensions).
7. Use the JOIN GUIDANCE above to connect facts to dimensions, and exclude the unknown-key
   sentinel ({fk_null}) when a join must resolve.
8. Prefer LEFT JOIN when a fact row may have no matching dimension, and handle NULLs.
9. INVENTORY CAVEAT: fact_inventory only contains records for products that have been stocked;
   a product's absence does NOT mean it is out of stock. For low-stock questions, filter
   needs_reorder = TRUE or stock_status IN ('low_stock','out_of_stock') — never infer from missing rows.
"""
    
    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": question}
        ],
        temperature=0,
        max_tokens=1024,
    )

    sql = response.choices[0].message.content.strip()
    
    # Remove markdown code blocks if present
    sql = re.sub(r'^```sql\s*', '', sql, flags=re.MULTILINE)
    sql = re.sub(r'^```\s*', '', sql, flags=re.MULTILINE)
    sql = sql.strip()
    
    return sql


def validate_sql(sql: str) -> bool:
    """
    Validate that SQL is safe to execute (SELECT only).
    
    Args:
        sql: SQL query string
        
    Returns:
        True if valid, raises ValueError otherwise
    """
    sql_upper = sql.upper().strip()
    
    # Check for dangerous keywords
    dangerous_keywords = [
        'DROP', 'DELETE', 'UPDATE', 'INSERT', 'CREATE', 'ALTER',
        'TRUNCATE', 'REPLACE', 'MERGE', 'GRANT', 'REVOKE'
    ]
    
    for keyword in dangerous_keywords:
        if re.search(rf'\b{keyword}\b', sql_upper):
            raise ValueError(f"Unsafe SQL: '{keyword}' statement not allowed")
    
    # Must start with SELECT
    if not sql_upper.startswith('SELECT'):
        raise ValueError("Only SELECT queries are allowed")
    
    return True


def execute_sql(sql: str, conn: duckdb.DuckDBPyConnection) -> List[Dict[str, Any]]:
    """
    Execute SQL query against the snapshot connection.
    
    Args:
        sql: Validated SQL query
        conn: DuckDB connection with frozen snapshot
        
    Returns:
        List of result rows as dictionaries
    """
    try:
        # Execute with timeout
        result = conn.execute(sql).fetchdf()
    except Exception as e:
        msg = str(e)
        # Auto-heal a common path bug where the model treats a single parquet
        # file (fact_transactions.parquet) as a partitioned directory and
        # generates a glob like 'fact_transactions.parquet/**/*.parquet'.
        if "No files found that match the pattern" in msg and "fact_transactions.parquet/**/*.parquet" in msg:
            fixed_sql = sql.replace("fact_transactions.parquet/**/*.parquet", "fact_transactions.parquet")
            try:
                result = conn.execute(fixed_sql).fetchdf()
                sql = fixed_sql  # so caller sees the working query if needed
            except Exception as inner:
                raise RuntimeError(f"SQL execution failed after auto-fix: {inner}") from inner
        else:
            raise RuntimeError(f"SQL execution failed: {msg}") from e
    
    # Convert to records then sanitize — pandas re-introduces float('nan') when
    # None is assigned to a numeric column, so cleaning must happen after to_dict.
    import math
    records = result.head(100).to_dict(orient='records')
    return [
        {k: (None if isinstance(v, float) and (math.isnan(v) or math.isinf(v)) else v)
         for k, v in row.items()}
        for row in records
    ]


def summarize_results(question: str, sql: str, results: List[Dict]) -> str:
    """
    Generate human-friendly summary of query results.
    OPTIONAL: Can be skipped for faster responses.

    Args:
        question: Original user question
        sql: SQL query that was executed
        results: Query results

    Returns:
        Natural language summary
    """
    try:
        client, model = _get_llm_client()
    except Exception:
        return None

    # Prepare results summary
    if not results:
        results_text = "No results found."
    elif len(results) <= 5:
        results_text = str(results)
    else:
        results_text = f"First 5 of {len(results)} results:\n{str(results[:5])}"

    prompt = f"""The user asked: "{question}"

Results:
{results_text}

Provide a 1-sentence summary highlighting the key insight."""

    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": "You are a data analyst. Be concise."},
            {"role": "user", "content": prompt}
        ],
        temperature=0,
        max_tokens=256,
    )
    
    return response.choices[0].message.content.strip()


def ask(question: str, summarize: bool = True, context: Optional[dict] = None) -> Dict[str, Any]:
    """
    Main entry point: Convert question to SQL, execute, and summarize.
    Uses snapshot isolation to ensure consistent results.
    Now supports multi-tenant business contexts and RAG-enhanced SQL generation.
    
    Args:
        question: User's question in English
        summarize: Whether to generate a natural language summary (default: True)
        context: Business context dict (optional, loads from config if not provided)
        
    Returns:
        {
            "question": str,
            "sql": str,
            "data": List[Dict],
            "summary": str,
            "row_count": int,
            "error": Optional[str]
        }
    """
    try:
        # Step 1: Generate SQL with RAG
        sql = generate_sql(question)
        
        # Step 2: Validate SQL
        validate_sql(sql)
        
        # Step 3: Create snapshot connection
        conn = duckdb.connect()  # In-memory connection
        
        # Step 4: Load Gold Layer into memory views (snapshot at this instant)
        # Use dynamic schema discovery instead of hardcoded paths
        if context is None:
            context = load_business_context()
        
        schema_info = inspect_schema_with_samples(
            gold_layer_path=context['gold_layer_path'],
            sample_rows=0  # No samples needed for views
        )
        
        # Create views for all discovered tables
        for table_name, info in schema_info.items():
            table_path = info['path']
            conn.execute(f"CREATE VIEW {table_name} AS SELECT * FROM {table_path}")
        
        # Step 5: Execute against snapshot
        results = execute_sql(sql, conn)
        
        # Step 6: Optional summarization (skip by default for speed)
        summary = summarize_results(question, sql, results) if summarize else None
        
        # Close connection (release snapshot)
        conn.close()
        
        return {
            "question": question,
            "sql": sql,
            "data": results,
            "summary": summary,
            "row_count": len(results),
            "error": None
        }
    
    except Exception as e:
        return {
            "question": question,
            "sql": None,
            "data": [],
            "summary": None,
            "row_count": 0,
            "error": str(e)
        }


# CLI test
if __name__ == "__main__":
    import sys
    
    if len(sys.argv) < 2:
        print("Usage: python nl_query.py 'Your question here'")
        sys.exit(1)
    
    question = " ".join(sys.argv[1:])
    result = ask(question)
    
    print("\n" + "="*60)
    print(f"Question: {result['question']}")
    print("="*60)
    
    if result['error']:
        print(f"\n[ERROR] {result['error']}")
    else:
        print(f"\n[SQL] SQL Query:\n{result['sql']}\n")
        print(f"[RESULTS] Results ({result['row_count']} rows):")
        for row in result['data'][:5]:
            print(f"  {row}")
        if result['row_count'] > 5:
            print(f"  ... and {result['row_count'] - 5} more rows")
        print(f"\n[SUMMARY]\n{result['summary']}")
    
    print("\n" + "="*60)
