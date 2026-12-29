import json
import os
from uuid import UUID

import psycopg
import pytest
from psycopg import sql

from scripts.verify_schema import apply_reference, check_catalog, scan_line, scan_repository

COACH_A, COACH_B, CLIENT_A, CLIENT_B, CLIENT_UNASSIGNED = (UUID(int=n) for n in range(1, 6))
PROGRAM_A, PROGRAM_B = (UUID(int=n) for n in (11, 12))


@pytest.fixture(scope="session")
def _seeded_db():
    with (
        psycopg.connect(os.environ["COACHOS_TEST_DSN"]) as conn,
        conn.transaction(force_rollback=True),
    ):
        apply_reference(conn)
        for account in (COACH_A, COACH_B, CLIENT_A, CLIENT_B, CLIENT_UNASSIGNED):
            conn.execute("INSERT INTO auth.users (id) VALUES (%s)", (account,))
        for coach in (COACH_A, COACH_B):
            conn.execute("INSERT INTO profiles (id, account_role) VALUES (%s, 'coach')", (coach,))
        for client, coach in ((CLIENT_A, COACH_A), (CLIENT_B, COACH_B)):
            conn.execute(
                "INSERT INTO profiles (id, account_role, coach_id) VALUES (%s, 'client', %s)",
                (client, coach),
            )
        for program, client in ((PROGRAM_A, CLIENT_A), (PROGRAM_B, CLIENT_B)):
            conn.execute(
                "INSERT INTO client_programs (id, client_id, title, starts_on) "
                "VALUES (%s, %s, 'Demo program', '2030-01-07')",
                (program, client),
            )
            insert_checkin(conn, client, program)
            insert_event(conn, client, f"evt_demo{client.int}")
        yield conn


@pytest.fixture
def db(_seeded_db):
    with _seeded_db.transaction(force_rollback=True):
        yield _seeded_db


def signed_in_as(db, account):
    db.execute("SELECT set_config('request.jwt.claims', %s, true)", (json.dumps({"sub": str(account)}),))
    db.execute("SET LOCAL ROLE authenticated")


def insert_checkin(db, client, program, week="2030-01-07", completion=50):
    return db.execute(
        "INSERT INTO weekly_checkins (client_id, program_id, week_start, completion_percent) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (client, program, week, completion),
    ).fetchone()


def insert_event(db, client, event_id, *, ignore_duplicate=False):
    conflict = " ON CONFLICT (stripe_event_id) DO NOTHING" if ignore_duplicate else ""
    return db.execute(
        "INSERT INTO billing_events (client_id, stripe_event_id, event_type, occurred_at) "
        "VALUES (%s, %s, 'invoice.paid', '2030-01-07T00:00:00Z')" + conflict + " RETURNING id",
        (client, event_id),
    ).fetchone()


def test_schema_loads_with_expected_catalog(db):
    check_catalog(db)


@pytest.mark.parametrize(
    ("table", "owner_column"),
    [("profiles", "id"), ("client_programs", "client_id"),
     ("weekly_checkins", "client_id"), ("billing_events", "client_id")],
)
def test_clients_and_coaches_only_see_their_scope(db, table, owner_column):
    query = sql.SQL("SELECT {} FROM {}").format(
        sql.Identifier(owner_column), sql.Identifier(table)
    )
    for account, client in ((CLIENT_A, CLIENT_A), (CLIENT_B, CLIENT_B),
                            (COACH_A, CLIENT_A), (COACH_B, CLIENT_B)):
        signed_in_as(db, account)
        expected = {client, account} if table == "profiles" else {client}
        assert {row[0] for row in db.execute(query)} == expected


def test_client_can_write_own_checkins_and_cannot_write_another_clients_checkins(db):
    signed_in_as(db, CLIENT_A)
    assert insert_checkin(db, CLIENT_A, PROGRAM_A, "2030-01-14")
    assert db.execute(
        "UPDATE weekly_checkins SET completion_percent = 75 WHERE program_id = %s", (PROGRAM_A,)
    ).rowcount == 2
    assert db.execute(
        "UPDATE weekly_checkins SET completion_percent = 75 WHERE program_id = %s", (PROGRAM_B,)
    ).rowcount == 0
    assert db.execute("DELETE FROM weekly_checkins").rowcount == 0
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        insert_checkin(db, CLIENT_B, PROGRAM_B, "2030-01-14")
    with pytest.raises(psycopg.errors.ForeignKeyViolation), db.transaction():
        insert_checkin(db, CLIENT_A, PROGRAM_B, "2030-01-14")
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute("UPDATE weekly_checkins SET client_id = %s", (CLIENT_B,))


def test_clients_cannot_edit_programs(db):
    signed_in_as(db, CLIENT_A)
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute(
            "INSERT INTO client_programs (client_id, title, starts_on) VALUES (%s, 'Demo', '2030-01-07')",
            (CLIENT_A,),
        )
    assert db.execute("UPDATE client_programs SET status = 'ended'").rowcount == 0
    assert db.execute("DELETE FROM client_programs").rowcount == 0


def test_coach_manages_assigned_programs_and_checkins(db):
    signed_in_as(db, COACH_A)
    (program_id,) = db.execute(
        "INSERT INTO client_programs (client_id, title, starts_on) VALUES (%s, 'Demo', '2030-01-07') "
        "RETURNING id",
        (CLIENT_A,),
    ).fetchone()
    assert db.execute(
        "UPDATE client_programs SET status = 'active' WHERE id = %s", (program_id,)
    ).rowcount == 1
    assert insert_checkin(db, CLIENT_A, program_id)
    assert db.execute(
        "UPDATE weekly_checkins SET completion_percent = 60 WHERE program_id = %s", (program_id,)
    ).rowcount == 1
    assert db.execute("DELETE FROM weekly_checkins WHERE program_id = %s", (program_id,)).rowcount == 1
    assert db.execute("DELETE FROM client_programs WHERE id = %s", (program_id,)).rowcount == 1
    assert db.execute(
        "UPDATE client_programs SET status = 'ended' WHERE id = %s", (PROGRAM_B,)
    ).rowcount == 0
    assert db.execute("DELETE FROM weekly_checkins WHERE program_id = %s", (PROGRAM_B,)).rowcount == 0
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        insert_checkin(db, CLIENT_B, PROGRAM_B, "2030-01-14")
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute(
            "INSERT INTO client_programs (client_id, title, starts_on) VALUES (%s, 'Demo', '2030-01-07')",
            (CLIENT_B,),
        )


@pytest.mark.parametrize("account", [CLIENT_A, COACH_A])
def test_browser_roles_cannot_promote_or_assign_accounts_or_write_billing(db, account):
    signed_in_as(db, account)
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute("UPDATE profiles SET account_role = 'coach', coach_id = NULL")
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute("UPDATE profiles SET coach_id = %s", (COACH_B,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        insert_event(db, CLIENT_A, "evt_denied")
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute("DELETE FROM billing_events")


def test_anonymous_access_is_denied(db):
    db.execute("SET LOCAL ROLE anon")
    for table in ("profiles", "client_programs", "weekly_checkins", "billing_events"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute(sql.SQL("SELECT * FROM {}").format(sql.Identifier(table)))


@pytest.mark.parametrize(("title", "status", "ends_on"), [
    ("   ", "active", "2030-01-14"),
    ("Demo", "unknown", "2030-01-14"),
    ("Demo", "active", "2030-01-06"),
], ids=["blank-title", "unknown-status", "inverted-dates"])
def test_program_constraints(db, title, status, ends_on):
    signed_in_as(db, COACH_A)
    with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
        db.execute(
            "INSERT INTO client_programs (client_id, title, status, starts_on, ends_on) "
            "VALUES (%s, %s, %s, '2030-01-07', %s)",
            (CLIENT_A, title, status, ends_on),
        )


def test_profile_assignment_requires_a_coach_account(db):
    with pytest.raises(psycopg.errors.ForeignKeyViolation), db.transaction():
        db.execute(
            "INSERT INTO profiles (id, account_role, coach_id) VALUES (%s, 'client', %s)",
            (CLIENT_UNASSIGNED, CLIENT_A),
        )


@pytest.mark.parametrize(("week", "completion", "error"), [
    ("2030-01-08", 50, psycopg.errors.CheckViolation),
    ("2030-01-14", -1, psycopg.errors.CheckViolation),
    ("2030-01-14", 101, psycopg.errors.CheckViolation),
    ("2030-01-07", 50, psycopg.errors.UniqueViolation),
])
def test_invalid_or_duplicate_checkins_are_rejected(db, week, completion, error):
    signed_in_as(db, CLIENT_A)
    with pytest.raises(error), db.transaction():
        insert_checkin(db, CLIENT_A, PROGRAM_A, week, completion)


def test_replayed_stripe_id_records_one_event_even_if_the_client_changes(db):
    db.execute("SET LOCAL ROLE service_role")
    event_id = "evt_demoreplay"
    assert insert_event(db, CLIENT_A, event_id, ignore_duplicate=True)
    assert insert_event(db, CLIENT_A, event_id, ignore_duplicate=True) is None
    assert insert_event(db, CLIENT_B, event_id, ignore_duplicate=True) is None
    with pytest.raises(psycopg.errors.UniqueViolation), db.transaction():
        insert_event(db, CLIENT_B, event_id)
    assert db.execute(
        "SELECT client_id FROM billing_events WHERE stripe_event_id = %s", (event_id,)
    ).fetchall() == [(CLIENT_A,)]


def test_public_files_match_content_rules():
    assert scan_repository() == []


@pytest.mark.parametrize(("sample", "label"), [
    ("sample" + "@" + "example.invalid", "email address"),
    ("602" + "-555-" + "0100", "phone number"),
    ("sk_" + "test_" + "a" * 20, "provider credential"),
    ("-----BEGIN " + "PRIVATE KEY-----", "private key"),
    ("\u2014", "em dash"),
], ids=["email", "phone", "provider-credential", "private-key", "em-dash"])
def test_content_rules_detect_common_leaks(sample, label):
    assert label in scan_line(sample)
