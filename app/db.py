import os

import psycopg
from psycopg.rows import dict_row

DATABASE_URL = os.environ.get("DATABASE_URL", "")
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL environment variable is required")


def connect() -> psycopg.Connection:
    """New connection; `with connect() as conn:` commits on success, rolls back on error."""
    # shortcut: one connection per request, no pool; fine for n8n's low call volume, add psycopg_pool if latency matters.
    # prepare_threshold=None keeps it working through Supabase's transaction pooler.
    return psycopg.connect(DATABASE_URL, row_factory=dict_row, prepare_threshold=None, connect_timeout=5)
