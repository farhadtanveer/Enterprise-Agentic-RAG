"""P4: row-level security on document_chunks (docs/pgvector-design.md §5
+ PART 0 amendments 0.1/0.2/0.3).

Everything here runs as the APP ROLE over raw SQL — no store, no ORM
shortcuts — against real policies. The world is seeded through the
PRIVILEGED engine (the bootstrap role; RLS never binds superusers, and
only that role may TRUNCATE). What the suite proves:

- fail closed with NO user context: the app sees ONLY org rows (PART 0 0.2
  — the org branch is user-independent, every user-dependent branch is
  NULL → invisible);
- a member of group A can NEVER read group B's chunks (the MANDATED test —
  the PART 0 0.1 parameter-shadowing bug would have made every group
  member able to read every group document);
- the identity is TRANSACTION-LOCAL (set_config is_local): a committed
  transaction leaves no setting behind — the shared pool can never leak
  one user's identity into the next checkout (§5.3);
- rag_app cannot escalate (SET ROLE to the owner) and cannot do DDL;
- the write matrix: ingest/replace/delete WORK under the right context and
  cross-audience writes produce NOTHING (INSERT/UPDATE WITH CHECK raise;
  UPDATE/DELETE whose USING doesn't match silently affect 0 rows — both
  count as fail).

RED before migration 0007: RLS is disabled, so the no-context and
cross-audience READ tests see everything (fail), and the denial tests pass
for the wrong reason (grants, not policies) — recorded in the evidence.

P4b (docs/tasks/pgvector-p4b.md): 0007 let any ACTIVE admin manage — and
via the OR in p_chunks_read, READ — chunks of ANY scope. The P4b section
pins the fixed matrix: no admin SELECT/INSERT/UPDATE/DELETE on private or
foreign-group or archived chunks; admin delete-any = the documents-row
CASCADE; archived-group editors and disabled users (owner + membership
branches) are inert. These tests were RED against 0007 (the record is in
docs/evidence/pgvector-p4b-evidence.md).
"""
import pytest
from sqlalchemy import create_engine, text

from tests.conftest import TEST_ADMIN_URL, TEST_DATABASE_URL

QVEC = "[" + ",".join(["0.1"] * 1536) + "]"


@pytest.fixture(scope="module")
def admin_conn():
    engine = create_engine(TEST_ADMIN_URL)
    with engine.connect() as conn:
        yield conn
    engine.dispose()


@pytest.fixture(scope="module")
def app_engine(pg_engine):
    engine = create_engine(TEST_DATABASE_URL)
    yield engine
    engine.dispose()


@pytest.fixture()
def rls_world(admin_conn):
    """org + alice-private + bob-private + GA-group + GB-group + GA2-ARCHIVED
    documents, one chunk each; alice is a MEMBER of GA only, bob of GB only;
    frank EDITS the archived GA2 (P4b case 6); carol is an ACTIVE admin,
    dave an admin whose account was DISABLED, eve a DISABLED user owning a
    private document (P4b case 7), gina a DISABLED member of GA. All writes
    bypass RLS (privileged bootstrap of the world)."""
    ids = {}
    def one(sql, params=None):
        return admin_conn.execute(text(sql), params or {}).scalar_one()
    # a clean chunk slate per test: the suite's own earlier writes must never
    # leak into a later test's set-equality reads (documents/users/groups
    # accumulate harmlessly — names and checksums are unique per test)
    admin_conn.execute(text("DELETE FROM document_chunks"))
    admin_conn.commit()
    ids["alice"] = one(
        "INSERT INTO users (username, password_hash, role, is_active, must_change_password)"
        " VALUES (:u, 'x', 'user', true, false) RETURNING id", {"u": f"rls-alice-{uuid_hex()}"})
    ids["bob"] = one(
        "INSERT INTO users (username, password_hash, role, is_active, must_change_password)"
        " VALUES (:u, 'x', 'user', true, false) RETURNING id", {"u": f"rls-bob-{uuid_hex()}"})
    ids["carol"] = one(
        "INSERT INTO users (username, password_hash, role, is_active, must_change_password)"
        " VALUES (:u, 'x', 'admin', true, false) RETURNING id", {"u": f"rls-carol-{uuid_hex()}"})
    ids["dave"] = one(
        "INSERT INTO users (username, password_hash, role, is_active, must_change_password)"
        " VALUES (:u, 'x', 'admin', false, false) RETURNING id", {"u": f"rls-dave-{uuid_hex()}"})
    ids["eve"] = one(
        "INSERT INTO users (username, password_hash, role, is_active, must_change_password)"
        " VALUES (:u, 'x', 'user', false, false) RETURNING id", {"u": f"rls-eve-{uuid_hex()}"})
    ids["gina"] = one(
        "INSERT INTO users (username, password_hash, role, is_active, must_change_password)"
        " VALUES (:u, 'x', 'user', false, false) RETURNING id", {"u": f"rls-gina-{uuid_hex()}"})
    ids["frank"] = one(
        "INSERT INTO users (username, password_hash, role, is_active, must_change_password)"
        " VALUES (:u, 'x', 'user', true, false) RETURNING id", {"u": f"rls-frank-{uuid_hex()}"})
    ids["ga"] = one("INSERT INTO groups (name, kind, is_active)"
                    " VALUES (:n, 'department', true) RETURNING id", {"n": f"ga-{uuid_hex()}"})
    ids["gb"] = one("INSERT INTO groups (name, kind, is_active)"
                    " VALUES (:n, 'department', true) RETURNING id", {"n": f"gb-{uuid_hex()}"})
    ids["ga2"] = one("INSERT INTO groups (name, kind, is_active)"
                     " VALUES (:n, 'department', false) RETURNING id", {"n": f"ga2-{uuid_hex()}"})
    admin_conn.execute(text(
        "INSERT INTO group_memberships (group_id, user_id, role)"
        " VALUES (:g, :u, 'member'), (:g2, :u2, 'member'), (:g3, :u3, 'member'),"
        " (:g4, :u4, 'member'), (:g5, :u5, 'editor')"),
        {"g": ids["ga"], "u": ids["alice"], "g2": ids["gb"], "u2": ids["bob"],
         "g3": ids["ga"], "u3": ids["gina"], "g4": ids["ga2"], "u4": ids["alice"],
         "g5": ids["ga2"], "u5": ids["frank"]})
    owners = {"alice_priv": ids["alice"], "bob_priv": ids["bob"], "eve_priv": ids["eve"]}
    groups = {"ga_doc": ids["ga"], "gb_doc": ids["gb"], "ga2_doc": ids["ga2"]}
    for key, sql in {
        "org": "INSERT INTO documents (scope, display_name, storage_path, checksum, size_bytes, status)"
               " VALUES ('org', 'rls-org.md', 'x', :c, 1, 'indexed') RETURNING id",
        "alice_priv": "INSERT INTO documents (scope, owner_id, display_name, storage_path, checksum, size_bytes, status)"
                      " VALUES ('private', :o, 'rls-alice.md', 'x', :c, 1, 'indexed') RETURNING id",
        "bob_priv": "INSERT INTO documents (scope, owner_id, display_name, storage_path, checksum, size_bytes, status)"
                    " VALUES ('private', :o, 'rls-bob.md', 'x', :c, 1, 'indexed') RETURNING id",
        "eve_priv": "INSERT INTO documents (scope, owner_id, display_name, storage_path, checksum, size_bytes, status)"
                    " VALUES ('private', :o, 'rls-eve.md', 'x', :c, 1, 'indexed') RETURNING id",
        "ga_doc": "INSERT INTO documents (scope, group_id, display_name, storage_path, checksum, size_bytes, status)"
                  " VALUES ('group', :g, 'rls-ga.md', 'x', :c, 1, 'indexed') RETURNING id",
        "gb_doc": "INSERT INTO documents (scope, group_id, display_name, storage_path, checksum, size_bytes, status)"
                  " VALUES ('group', :g, 'rls-gb.md', 'x', :c, 1, 'indexed') RETURNING id",
        "ga2_doc": "INSERT INTO documents (scope, group_id, display_name, storage_path, checksum, size_bytes, status)"
                   " VALUES ('group', :g, 'rls-ga2.md', 'x', :c, 1, 'indexed') RETURNING id",
    }.items():
        ids[key] = one(sql, {"o": owners.get(key), "g": groups.get(key),
                             "c": uuid_hex()})
    chunk_scope = {"org": "org", "alice_priv": "private", "bob_priv": "private",
                   "eve_priv": "private", "ga_doc": "group", "gb_doc": "group",
                   "ga2_doc": "group"}
    texts = {"org": "the org chunk", "alice_priv": "alice secret",
             "bob_priv": "bob secret", "eve_priv": "eve secret",
             "ga_doc": "GA chunk", "gb_doc": "GB chunk",
             "ga2_doc": "GA2 archived chunk"}
    for key, text_body in texts.items():
        admin_conn.execute(text(
            "INSERT INTO document_chunks (document_id, chunk_index, content, embedding, embedding_model)"
            " VALUES (:d, 0, :c, CAST(:v AS vector), 'text-embedding-3-small')"),
            {"d": ids[key], "c": text_body, "v": QVEC})
    admin_conn.commit()
    ids["texts"] = texts
    return ids


def uuid_hex() -> str:
    import uuid
    return uuid.uuid4().hex


def app_connect(app_engine):
    return app_engine.connect()


def as_user(conn, uid):
    """The §5.3 identity: transaction-local, FIRST in the transaction."""
    conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(uid)})


def visible_contents(conn) -> set[str]:
    rows = conn.execute(text("SELECT content FROM document_chunks")).scalars().all()
    return set(rows)


# --- reads -------------------------------------------------------------------


def test_no_user_context_reads_only_org(app_engine, rls_world):
    """PART 0 0.2: fail closed means ORG-ONLY, not nothing (the org branch
    is user-independent) — and NEVER anyone's private/group chunk."""
    with app_connect(app_engine) as conn:
        assert visible_contents(conn) == {"the org chunk"}


def test_user_context_reads_org_own_and_active_group(app_engine, rls_world):
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["alice"])
        assert visible_contents(conn) == {"the org chunk", "alice secret", "GA chunk"}


def test_member_of_group_a_cannot_read_group_b_chunks(app_engine, rls_world):
    """THE MANDATED test (PART 0 0.2): the 0.1 shadowing bug
    (``m.group_id = group_id`` — column shadows parameter) would have made
    ANY group member able to read EVERY group document. Alice must never
    see GB's chunk; Bob never GA's."""
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["alice"])
        assert "GB chunk" not in visible_contents(conn)
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["bob"])
        assert "GA chunk" not in visible_contents(conn)


def test_second_users_context_cannot_read_first_users_rows(app_engine, rls_world):
    """§5.5 #7: one user's chunk rows are invisible to another user's
    SET LOCAL context — bob's exact visible set pins the per-user isolation
    beyond the group-boundary test above."""
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["bob"])
        visible = visible_contents(conn)
        assert visible == {"the org chunk", "bob secret", "GB chunk"}
        assert "alice secret" not in visible


def test_identity_is_transaction_local_never_leaks(app_engine, rls_world):
    """§5.3: set_config(is_local=true) dies at COMMIT — a pooled connection
    returns WITHOUT the previous user's identity (the pool-leak class)."""
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["alice"])
        assert "alice secret" in visible_contents(conn)
        conn.commit()  # the identity dies HERE
        assert visible_contents(conn) == {"the org chunk"}  # back to org-only
    # a fresh checkout never inherits the setting either
    with app_connect(app_engine) as conn:
        assert visible_contents(conn) == {"the org chunk"}


def test_reset_user_id_mid_transaction_returns_to_org_only(app_engine, rls_world):
    """§5.5 #2: RESET app.user_id inside the SAME transaction drops the
    identity immediately — the very next query in that transaction is back
    to org-only (a context cannot outlive its SET even without a commit)."""
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["alice"])
        assert "alice secret" in visible_contents(conn)
        conn.execute(text("RESET app.user_id"))
        assert visible_contents(conn) == {"the org chunk"}


def test_empty_setting_is_org_only_not_error(app_engine, rls_world):
    """PART 0 0.1: NULLIF('' )::uuid — an EMPTY string context is NULL, a
    clean fail-closed (not a cast error 500ing the query)."""
    with app_connect(app_engine) as conn:
        conn.execute(text("SELECT set_config('app.user_id', '', true)"))
        assert visible_contents(conn) == {"the org chunk"}


def test_disabled_admin_reads_as_nobody_special(app_engine, rls_world):
    """A DISABLED admin's context is just a uuid — reads follow the normal
    audience rules (their old private docs would still be theirs; nothing
    admin-flavored about reads). Writes are where the active check bites."""
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["dave"])
        assert visible_contents(conn) == {"the org chunk"}


# --- escalation attempts (must FAIL) -----------------------------------------


def test_app_role_cannot_set_role_to_owner(app_engine):
    with app_connect(app_engine) as conn:
        with pytest.raises(Exception):
            conn.execute(text("SET ROLE rag_owner"))
        conn.rollback()


def test_app_role_cannot_create_tables(app_engine):
    with app_connect(app_engine) as conn:
        with pytest.raises(Exception):
            conn.execute(text("CREATE TABLE rls_escalation_probe (id int)"))
        conn.rollback()


def test_app_role_cannot_truncate(app_engine, rls_world):
    """TRUNCATE bypasses row security entirely — it is deliberately NOT
    granted to the app role (§5.2/§5.3; the truncate lives on the
    privileged TEST_ADMIN_URL engine only)."""
    with app_connect(app_engine) as conn:
        with pytest.raises(Exception):
            conn.execute(text("TRUNCATE TABLE document_chunks"))
        conn.rollback()


def test_app_role_cannot_bypass_rls_via_row_security_toggle(app_engine, rls_world):
    """Attempting `SET row_security = off` as rag_app does NOT bypass RLS."""
    with app_connect(app_engine) as conn:
        conn.execute(text("SET row_security = off"))
        as_user(conn, rls_world["alice"])
        with pytest.raises(Exception, match="row-level security"):
            visible_contents(conn)
        conn.rollback()


def test_table_has_enable_rls_without_force(admin_conn):
    """Farhad's DECISION #2: ENABLE RLS without FORCE ROW LEVEL SECURITY (§5.3).
    relrowsecurity is true, relforcerowsecurity is false."""
    row = admin_conn.execute(text(
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = 'document_chunks'"
    )).one()
    assert row[0] is True, "ENABLE ROW LEVEL SECURITY must be active"
    assert row[1] is False, "FORCE ROW LEVEL SECURITY must NOT be set (owner bypass for maintenance/sweeps)"


def test_owner_role_bypasses_rls_without_force(rls_world):
    """Proving DECISION #2: rag_owner (table owner) bypasses RLS because FORCE is
    not enabled, allowing operator backfill/maintenance/re-embed jobs to touch all chunks."""
    from tests.conftest import ALEMBIC_URL
    owner_engine = create_engine(ALEMBIC_URL)
    with owner_engine.connect() as conn:
        rows = conn.execute(text("SELECT content FROM document_chunks")).scalars().all()
        assert set(rows) == set(rls_world["texts"].values())
    owner_engine.dispose()


# --- writes: the §5.5 matrix (PART 0 0.3) ------------------------------------


def _insert_chunk(conn, doc_id, content="probe chunk") -> None:
    conn.execute(text(
        "INSERT INTO document_chunks (document_id, chunk_index, content, embedding, embedding_model)"
        " VALUES (:d, 99, :c, CAST(:v AS vector), 'text-embedding-3-small')"),
        {"d": doc_id, "c": content, "v": QVEC})


def test_owner_inserts_own_private_chunk(app_engine, rls_world, admin_conn):
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["alice"])
        _insert_chunk(conn, rls_world["alice_priv"], "alice adds a chunk")
        conn.commit()
    # verify outside the identity (privileged engine bypasses RLS)
    n = admin_conn.execute(text(
        "SELECT count(*) FROM document_chunks WHERE document_id = :d"),
        {"d": rls_world["alice_priv"]}).scalar_one()
    assert n == 2


def test_insert_into_another_users_private_doc_denied(app_engine, rls_world):
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["alice"])
        with pytest.raises(Exception, match="row-level security"):
            _insert_chunk(conn, rls_world["bob_priv"])
        conn.rollback()


def test_plain_member_cannot_write_group_chunks(app_engine, rls_world):
    """C1: editor-ness is per-membership-role — alice is a member of GA, so
    GA's chunk rows are beyond her write policy even though she can READ
    them."""
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["alice"])
        with pytest.raises(Exception, match="row-level security"):
            _insert_chunk(conn, rls_world["ga_doc"])
        conn.rollback()


def test_editor_inserts_group_chunks(app_engine, rls_world, admin_conn):
    """PART 0 0.3: ingest/replace work as the app role WITH the right
    context — editor-ness (the membership role), not identity, decides.
    Promote alice to GA's editor momentarily, prove the write, revert."""
    admin_conn.execute(text(
        "UPDATE group_memberships SET role = 'editor'"
        " WHERE group_id = :g AND user_id = :u"),
        {"g": rls_world["ga"], "u": rls_world["alice"]})
    admin_conn.commit()
    try:
        with app_connect(app_engine) as conn:
            as_user(conn, rls_world["alice"])
            _insert_chunk(conn, rls_world["ga_doc"], "editor adds to GA")
            conn.commit()
    finally:
        admin_conn.execute(text(
            "UPDATE group_memberships SET role = 'member'"
            " WHERE group_id = :g AND user_id = :u"),
            {"g": rls_world["ga"], "u": rls_world["alice"]})
        admin_conn.commit()


def test_active_admin_inserts_org_chunks(app_engine, rls_world):
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["carol"])
        _insert_chunk(conn, rls_world["org"], "admin org chunk")
        conn.commit()


def test_disabled_admin_cannot_write_org_chunks(app_engine, rls_world):
    """The manage predicate requires an ACTIVE admin — a disabled admin's
    identity grants no write powers."""
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["dave"])
        with pytest.raises(Exception, match="row-level security"):
            _insert_chunk(conn, rls_world["org"])
        conn.rollback()


def test_no_context_write_denied(app_engine, rls_world):
    """Fail closed on writes: without an identity NOTHING is writable —
    not even org (the manage matrix needs an actor to blame)."""
    with app_connect(app_engine) as conn:
        with pytest.raises(Exception, match="row-level security"):
            _insert_chunk(conn, rls_world["org"])
        conn.rollback()


def test_owner_deletes_own_chunks(app_engine, rls_world):
    """The OWNER half of the old C3 pin (P4b): alice deletes ALL of her own
    chunks in one statement. The admin half was REWRITTEN — the 0007 pin
    let the admin touch chunk rows directly (the hole Farhad's review
    caught); admin delete-any is the documents-row CASCADE below."""
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["alice"])
        before = conn.execute(text(
            "SELECT count(*) FROM document_chunks WHERE document_id = :d"),
            {"d": rls_world["alice_priv"]}).scalar_one()
        _insert_chunk(conn, rls_world["alice_priv"], "doomed by owner")
        result = conn.execute(text(
            "DELETE FROM document_chunks WHERE document_id = :d"),
            {"d": rls_world["alice_priv"]})
        conn.commit()
        assert result.rowcount == before + 1  # owner deletes ALL of their chunks


def test_cross_audience_delete_and_update_affect_nothing(app_engine, rls_world, admin_conn):
    """UPDATE/DELETE whose USING doesn't match are SILENTLY skipped (0 rows)
    — the honest SQL semantics of 'fails': nothing changes, nothing leaks."""
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["alice"])
        result = conn.execute(text(
            "DELETE FROM document_chunks WHERE document_id = :d"),
            {"d": rls_world["bob_priv"]})
        assert result.rowcount == 0
        result = conn.execute(text(
            "UPDATE document_chunks SET content = 'tampered'"
            " WHERE document_id = :d"),
            {"d": rls_world["bob_priv"]})
        assert result.rowcount == 0
        conn.rollback()
    content = admin_conn.execute(text(
        "SELECT content FROM document_chunks WHERE document_id = :d"),
        {"d": rls_world["bob_priv"]}).scalar_one()
    assert content == "bob secret", "cross-audience tampering must not stick"


def test_owner_replaces_via_delete_insert_cycle(app_engine, rls_world, admin_conn):
    """PART 0 0.3: 'replace' (the store's add_chunks = delete + insert in
    one transaction) works as the app role under the owner's context."""
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["alice"])
        conn.execute(text(
            "DELETE FROM document_chunks WHERE document_id = :d"),
            {"d": rls_world["alice_priv"]})
        _insert_chunk(conn, rls_world["alice_priv"], "replacement version")
        conn.commit()
    contents = admin_conn.execute(text(
        "SELECT content FROM document_chunks WHERE document_id = :d"),
        {"d": rls_world["alice_priv"]}).scalars().all()
    assert contents == ["replacement version"]


# --- P4b: the admin-overreach hole (docs/tasks/pgvector-p4b.md) --------------
# 0007 let ANY active admin manage (and, via the OR in p_chunks_read, READ)
# chunks of ANY scope — private and foreign-group included, violating C4
# ("admins never see content of private documents") and the no-implicit-
# group rule. RED against 0007, GREEN against 0008. Migration 0008:
# app_can_manage_chunk loses the any-scope admin branch (private = the
# ACTIVE owner, group = an ACTIVE-group editor, org = an active admin);
# p_chunks_read becomes app_can_read_chunk ONLY (manage ⊆ read).


def test_active_admin_cannot_select_private_chunks(app_engine, rls_world):
    """C4 at the RLS layer: carol (active admin, owns nothing, no groups)
    sees ONLY org chunks — never alice's or bob's private content."""
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["carol"])
        assert visible_contents(conn) == {"the org chunk"}


def test_active_admin_cannot_select_foreign_group_chunks(app_engine, rls_world):
    """No implicit group access at the RLS layer: carol is in NO group, so
    GA's and GB's chunks are invisible to her."""
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["carol"])
        visible = visible_contents(conn)
        assert visible == {"the org chunk"}
        assert "GA chunk" not in visible and "GB chunk" not in visible


def test_active_admin_cannot_select_archived_group_chunks(app_engine, rls_world):
    """The archived GA2's chunk is in NO audience — admins included."""
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["carol"])
        assert "GA2 archived chunk" not in visible_contents(conn)


def test_admin_update_and_delete_returning_touch_nothing(app_engine, rls_world,
                                                         admin_conn):
    """UPDATE ... RETURNING / DELETE ... RETURNING as the admin on private
    and foreign-group chunks: 0 rows affected, nothing returned — and the
    tamper provably does not stick (verified through the privileged engine)."""
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["carol"])
        upd = conn.execute(text(
            "UPDATE document_chunks SET content = 'tampered'"
            " WHERE content IN ('alice secret', 'GA chunk') RETURNING content"))
        assert upd.rowcount == 0 and upd.fetchall() == []
        dele = conn.execute(text(
            "DELETE FROM document_chunks"
            " WHERE content IN ('alice secret', 'GA chunk') RETURNING content"))
        assert dele.rowcount == 0 and dele.fetchall() == []
        conn.rollback()
    contents = {r for r in admin_conn.execute(text(
        "SELECT content FROM document_chunks"
        " WHERE content IN ('alice secret', 'GA chunk')")).scalars()}
    assert contents == {"alice secret", "GA chunk"}, "nothing changed"


def test_admin_insert_into_private_and_group_documents_refused(app_engine, rls_world):
    """No admin WITH CHECK on private or group scopes — not even for an
    archived group's document."""
    for key in ("bob_priv", "ga_doc", "ga2_doc"):
        with app_connect(app_engine) as conn:
            as_user(conn, rls_world["carol"])
            with pytest.raises(Exception, match="row-level security"):
                _insert_chunk(conn, rls_world[key])
            conn.rollback()


def test_archived_group_editor_can_neither_read_nor_write(app_engine, rls_world):
    """P4b case 6: frank EDITS the archived GA2 — the group is INACTIVE, so
    the editor-ness is dead until reactivation (H13 at write granularity)."""
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["frank"])
        assert visible_contents(conn) == {"the org chunk"}
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["frank"])
        with pytest.raises(Exception, match="row-level security"):
            _insert_chunk(conn, rls_world["ga2_doc"])
        conn.rollback()


def test_disabled_owner_can_neither_read_nor_write_own_chunks(app_engine, rls_world):
    """P4b case 7 (owner branch): eve is DISABLED — her identity grants no
    read and no write on her OWN private chunks (the account cannot hold a
    session; a stale/leaked context must not resurrect access either)."""
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["eve"])
        assert visible_contents(conn) == {"the org chunk"}
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["eve"])
        with pytest.raises(Exception, match="row-level security"):
            _insert_chunk(conn, rls_world["eve_priv"])
        conn.rollback()


def test_disabled_member_cannot_read_group_chunks(app_engine, rls_world):
    """P4b case 7 (membership branch): gina is a DISABLED member of the
    ACTIVE group GA — her membership grants nothing while she is disabled."""
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["gina"])
        assert visible_contents(conn) == {"the org chunk"}


def test_active_admin_still_manages_org_chunks(app_engine, rls_world, admin_conn):
    """The org branch keeps its active-admin manager (P4b case 8): carol
    inserts, updates and deletes ORG chunks — and nothing else changed for
    her: the foreign content above stays invisible throughout."""
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["carol"])
        _insert_chunk(conn, rls_world["org"], "admin org chunk")
        upd = conn.execute(text(
            "UPDATE document_chunks SET content = 'admin org chunk v2'"
            " WHERE content = 'admin org chunk' RETURNING content"))
        assert upd.rowcount == 1
        dele = conn.execute(text(
            "DELETE FROM document_chunks WHERE content = 'admin org chunk v2'"
            " RETURNING content"))
        assert dele.rowcount == 1
        conn.commit()


def test_admin_delete_any_is_the_documents_row_cascade(
        app_engine, rls_world, admin_conn):
    """P4b case 9 — the REWRITTEN C3 pin (DECLARED contract change): admin
    delete-any works THROUGH the documents row (no RLS on documents at P4,
    PART 0 0.3 — the app layer's can_manage governs it), and the FK CASCADE
    (running as the table owner, bypassing row security) removes the
    chunks. The admin never SELECTs the private chunks, before or after."""
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["carol"])
        assert "alice secret" not in visible_contents(conn)
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["carol"])
        result = conn.execute(text(
            "DELETE FROM documents WHERE id = :d"), {"d": rls_world["alice_priv"]})
        conn.commit()
        assert result.rowcount == 1
    n = admin_conn.execute(text(
        "SELECT count(*) FROM document_chunks WHERE document_id = :d"),
        {"d": rls_world["alice_priv"]}).scalar_one()
    assert n == 0, "the cascade must have removed the chunks"
    with app_connect(app_engine) as conn:
        as_user(conn, rls_world["carol"])
        assert "alice secret" not in visible_contents(conn)  # gone — and never visible
