import os, psycopg2
from contextlib import contextmanager
from psycopg2.extras import RealDictCursor
def get_conn():
    url=os.getenv("DATABASE_URL")
    if not url: raise RuntimeError("DATABASE_URL missing; configure .env")
    return psycopg2.connect(url, cursor_factory=RealDictCursor)
@contextmanager
def db_cursor():
    conn=get_conn()
    try:
        with conn:
            with conn.cursor() as cur: yield cur
    finally: conn.close()
