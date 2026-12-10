"""Test bootstrap: force offline, keyless settings before any app import."""
import os

# --- H8 hermetic pins (docs/tasks/g2.md) ---------------------------------------
# Env vars beat the project .env in pydantic-settings, so these make the
# suite immune to whatever the developer's .env or the CI runner carries.
# Empty keys mean any accidental real network call raises instead of
# reaching out. The two INFRA vars (TEST_DATABASE_URL / ALEMBIC_DATABASE_URL
# — where the database lives) are deliberately NOT pinned: they are the
# runner's provision and fail fast when missing (pg_engine below). Every
# other setting a test could lean on is pinned to its code default here.
os.environ["OPENAI_API_KEY"] = ""
os.environ["TAVILY_API_KEY"] = ""
os.environ["PINECONE_API_KEY"] = ""
# The test client speaks plain http to TestClient's http://testserver; the
# cookie jar would refuse to SEND Secure cookies back over http, breaking
# every session test. Cookie-flag VALUES are asserted from raw Set-Cookie
# headers, not from the jar (see tests/test_auth_api.py).
os.environ["COOKIE_SECURE"] = "false"
os.environ["APP_ENV"] = "development"  # production validators must never fire from a dev .env
os.environ["RUN_MIGRATIONS_ON_STARTUP"] = "false"  # importing app.main must never migrate ANY db
os.environ["ENABLE_WEB_FALLBACK"] = "false"  # amended D6 default; web-path tests opt IN explicitly
os.environ["ADMIN_API_KEY"] = "change-me"  # code default; key tests monkeypatch per scenario
os.environ["CHAT_API_KEY"] = ""  # code default; unauthenticated legacy chat in tests
os.environ["LOGIN_THROTTLE_PEPPER"] = ""  # deterministic dev-fallback hashing
os.environ["DATABASE_URL"] = (  # any accidental production-DB use fails loudly, never silently hits a real DB
    "postgresql+psycopg://tests@hermetic.invalid/test"
)
# Belt over the namespace rule (CLAUDE.md): an offline test can never write
# to rag-v2 or enterprise-agentic-rag even through a bug — only multi-user-test.
os.environ["PINECONE_NAMESPACE"] = "multi-user-test"
# The caps the chat/upload tests lean on implicitly (found by the H8
# poisoned-env run: MAX_MESSAGE_LENGTH=7 / MAX_UPLOAD_MB=1 /
# MAX_CONVERSATIONS_PER_USER=1 broke 20 tests). Pinned to their CODE
# defaults; tests that exercise a cap override it explicitly.
os.environ["MAX_UPLOAD_MB"] = "25"
os.environ["MAX_MESSAGE_LENGTH"] = "3000"
os.environ["MAX_MESSAGES_PER_CONVERSATION"] = "200"
os.environ["MAX_CONVERSATIONS_PER_USER"] = "100"
# pgvector pins: the column dimension (migration 0006's literal) and —
# since the P7 cutover flip — the backend selector's shipped default
# (pinecone stays selectable as the §8.3 rollback window until P10, but
# the SUITE runs what production runs). The contract suite asserts BOTH,
# so a developer .env must never move them.
os.environ["VECTOR_STORE"] = "pgvector"
os.environ["EMBEDDING_DIMENSIONS"] = "1536"
# P6.3: the golden-gate tests lean on top_k (the DECISION #10 pass rule is
# "expected doc IN top-k"; their deterministic worlds seed ≤ top_k visible
# documents) — pinned to the code default like every other relied-on setting.
os.environ["TOP_K"] = "4"

import pytest
from pathlib import Path
from sqlalchemy import text
from sqlalchemy.orm import Session


@pytest.fixture(autouse=True)
def _hermetic_upload_dir(monkeypatch, tmp_path):
    """P6 (CI-replica find, 2026-12-07): ANY test that let storage write
    through the settings default dropped real files into the repo-relative
    uploads/ — operator data on dev machines, and on CI the dir existed
    only because EARLIER tests had polluted it, which broke the
    golden-corpus gates (they must see uploads/ absent in a clean
    checkout). Pin the default to tmp_path for EVERY test; tests that
    need their own location overwrite this afterwards (autouse fixtures
    instantiate before explicitly requested ones, so the later
    monkeypatch wins), and their pins stay authoritative."""
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "upload_dir", str(tmp_path / "uploads"))

from app.core.db import Base

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
# P4 (docs/pgvector-design.md §5.1): the two-role split reaches the suite —
# tests run as the APP ROLE (rag_app: row-level security applies, exactly as
# in production), the schema is brought up / migrated as the OWNER role
# (rag_owner — it must own the tables to migrate them and attach policies),
# and the TRUNCATE fixture uses the privileged bootstrap role (TRUNCATE is
# deliberately NOT granted to rag_app: it bypasses row security entirely).
ALEMBIC_URL = os.environ.get("ALEMBIC_DATABASE_URL", "")
TEST_ADMIN_URL = os.environ.get("TEST_ADMIN_URL", "")


def _alembic_upgrade_head(url: str) -> None:
    """Idempotent: brings the test DB to the current migration head."""
    from alembic import command
    from alembic.config import Config

    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")


@pytest.fixture(scope="session")
def admin_engine():
    """Privileged engine (the bootstrap role): the ONLY truncate writer.
    Row-level security does not bind superusers, and TRUNCATE is a
    table-level wipe that ignores row policies — by design it is never
    granted to rag_app, so cleanup must use this engine (§5.2/§5.3)."""
    if not TEST_ADMIN_URL:
        pytest.fail(
            "TEST_ADMIN_URL is not set (the bootstrap role's URL — the role "
            "compose names POSTGRES_USER). The suite truncates via it "
            "because rag_app must never hold TRUNCATE (P4, RLS bypasses). "
            "docker compose --profile test run --rm test sets it."
        )
    from app.core.db import get_engine

    return get_engine(TEST_ADMIN_URL)


@pytest.fixture(scope="session")
def pg_engine():
    """Schema-at-head engine for the whole test session (§A11 fixture plan) —
    the APP role's engine: everything below it runs under row-level security
    exactly as production does (P4)."""
    if not TEST_DATABASE_URL:
        pytest.fail(
            "TEST_DATABASE_URL is not set. DB tests run inside the compose "
            "network (the dev DB has no host port by design): "
            "docker compose --profile test run --rm test  "
            "(see docs/dev-testing.md)"
        )
    if not ALEMBIC_URL:
        pytest.fail(
            "ALEMBIC_DATABASE_URL is not set (the OWNER role's URL — from "
            "P4 migrations run as rag_owner, never as the app role: only "
            "the owner can migrate and attach RLS policies). "
            "docker compose --profile test run --rm test sets it."
        )
    from app.core.db import get_engine

    _alembic_upgrade_head(ALEMBIC_URL)
    return get_engine(TEST_DATABASE_URL)


@pytest.fixture()
def db_session(pg_engine, admin_engine):
    """One test = one clean database (§A11): TRUNCATE all tables up front,
    then run against REAL commits — production session semantics.

    Why not the classic savepoint fixture: under SQLAlchemy 2.1.4 a
    session.commit() can end the session's ROOT transaction; the next
    autobegin then takes over the connection's real transaction, so a
    later ``db.rollback()`` (4xx handlers roll back!) wiped the whole
    outer transaction and everything committed before it. Found by the
    B6 admin tests (a revoked-sessions sequence went invisibly empty).
    Truncate-per-test is statement-type agnostic: Core ``update``/
    ``delete`` (throttle, revoke, conversation delete) behave exactly as
    in production. Isolation comes from the truncate, not from rollback.

    P4: the truncate runs on the PRIVILEGED engine (superuser — TRUNCATE
    bypasses RLS by design and is never granted to the app role); the
    session itself stays on the APP-role engine, so every test runs under
    row-level security exactly as production does."""
    import app.models  # noqa: F401 — register every table on Base.metadata

    admin_conn = admin_engine.connect()
    tables = ", ".join(
        f'"{t.name}"' for t in reversed(Base.metadata.sorted_tables)
    )
    admin_conn.execute(text(f"TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE"))
    # commit the truncate: without this it stays an open connection-level
    # transaction that every session then JOINS — route-level rollback()
    # would wipe the whole test's data (exactly what the B6 tests caught)
    admin_conn.commit()
    admin_conn.close()
    connection = pg_engine.connect()
    session = Session(bind=connection, expire_on_commit=False)

    yield session

    session.close()
    connection.rollback()  # discard any uncommitted leftovers
    connection.close()


@pytest.fixture()
def joined_session_factory(db_session):
    """Factory for code that builds its own sessions (CLIs).

    B6: plain sessions on the test connection — truncate-per-test makes the
    old savepoint-join tricks unnecessary; CLI commits are real and the
    next test's truncate wipes them."""
    from sqlalchemy.orm import Session as _Session

    connection = db_session.get_bind()

    def factory() -> Session:
        return _Session(bind=connection, expire_on_commit=False)

    return factory


@pytest.fixture()
def admin_session(db_session, admin_engine):
    """Privileged ORM session (the bootstrap role — RLS never binds it)
    FOR TESTS WHOSE SUBJECT IS DDL BEHAVIOR of an RLS-bound table — column
    defaults, the dimension lock, FK constraints, cascades — and for any
    seeding that must bypass row security (the RLS suite seeds its world
    with raw SQL through its own privileged connection).

    P4 (tests/test_pgvector_schema.py): those schema tests pin DDL
    semantics, not access control — as rag_app with no actor identity the
    INSERT would be refused by the write policy for the wrong reason.
    Access tests never use this fixture: under row security, the app role
    is the only honest actor."""
    connection = admin_engine.connect()
    session = Session(bind=connection, expire_on_commit=False)

    yield session

    session.close()
    connection.rollback()  # discard any uncommitted leftovers
    connection.close()

