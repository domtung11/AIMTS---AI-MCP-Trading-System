import logging
import psycopg2
import sys
from psycopg2.extras import RealDictCursor
from pathlib import Path
from config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()


def register_vnstock() -> bool:
    """Register Vnstock Gold API key."""
    if not settings.vnstock_api_key:
        logger.warning("VNSTOCK_API_KEY not configured - running in Community mode")
        return False
    old_stdout = sys.stdout
    sys.stdout = sys.stderr  # redirect vnstock prints away from MCP stdio
    try:
        from vnstock import register_user
        register_user(api_key=settings.vnstock_api_key)
        logger.info("Vnstock Gold API key registered successfully")
        return True
    except Exception as e:
        logger.error(f"Failed to register Vnstock key: {e}")
        return False
    finally:
        sys.stdout = old_stdout  # always restore


def get_db_connection():
    """Return a PostgreSQL connection."""
    return psycopg2.connect(
        host=settings.postgres_host,
        port=settings.postgres_port,
        dbname=settings.postgres_db,
        user=settings.postgres_user,
        password=settings.postgres_password,
        cursor_factory=RealDictCursor,
    )


def init_db() -> None:
    """Run all SQL migrations on server startup (idempotent)."""
    migrations_dir = Path(__file__).parent.parent / "migrations"
    sql_files = sorted(migrations_dir.glob("*.sql"))
    if not sql_files:
        logger.warning("No migration files found in migrations/")
        return
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            for sql_path in sql_files:
                sql = sql_path.read_text(encoding="utf-8")
                cur.execute(sql)
                logger.info(f"Migration applied: {sql_path.name}")
        conn.commit()
    logger.info(f"Database migrations complete ({len(sql_files)} file(s))")


def startup() -> None:
    """Called when MCP server starts."""
    register_vnstock()
    init_db()
    logger.info("Auth + DB init complete")