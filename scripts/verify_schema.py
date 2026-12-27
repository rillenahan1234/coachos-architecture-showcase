"""Check the public files and apply the reference SQL on disposable PostgreSQL."""

import os
import re
import subprocess
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[1]
SQL_FILES = ("schema.sql", "rls_policies.sql")
POLICIES = {
    "profiles": {"SELECT"},
    "client_programs": {"SELECT", "INSERT", "UPDATE", "DELETE"},
    "weekly_checkins": {"SELECT", "INSERT", "UPDATE", "DELETE"},
    "billing_events": {"SELECT"},
}
FOREIGN_KEYS = {
    ("profiles", "auth", "users"),
    ("profiles", "public", "profiles"),
    ("client_programs", "public", "profiles"),
    ("weekly_checkins", "public", "client_programs"),
    ("billing_events", "public", "profiles"),
}
SENSITIVE_PATTERNS = {
    "email address": re.compile(r"[\w.+%'-]+@[\w-]+(?:\.[\w-]+)+"),
    "phone number": re.compile(
        r"(?<![\w-])(?:\+1[ .-]?)?(?:\([2-9]\d{2}\)[ .-]?|[2-9]\d{2}[ .-])"
        r"\d{3}[ .-]\d{4}(?![\w-])|(?<!\w)\+[2-9]\d{0,2}[ -]\d[\d -]{6,14}\d\b"
    ),
    "US Social Security number": re.compile(r"(?<![\d-])\d{3}-\d{2}-\d{4}(?![\d-])"),
    "private key": re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    "provider credential": re.compile(
        r"\b(?:[sr]k_(?:test|live)_[A-Za-z0-9]{12,}|whsec_[A-Za-z0-9]{12,}|"
        r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
        r"xox[baprs]-[A-Za-z0-9-]{12,}|(?:AKIA|ASIA)[A-Z0-9]{16})\b"
    ),
    "JSON web token": re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    "credential in connection URL": re.compile(r"\b(?:postgres(?:ql)?|https?)://[^\s:/]+:[^\s/@]+@"),
    "credential literal": re.compile(
        r"""\b(?:api[_-]?key|access[_-]?key|secret[_-]?key|password|token)\s*[:=]\s*["'][A-Za-z0-9_.+/=-]{8,}["']""",
        re.IGNORECASE,
    ),
    "local user directory": re.compile(r"(?:/Users/|/home/|[A-Za-z]:\\Users\\)[\w.-]+"),
    "em dash": re.compile("\u2014"),
}


def scan_line(line: str) -> list[str]:
    return [label for label, pattern in SENSITIVE_PATTERNS.items() if pattern.search(line)]


def scan_repository() -> list[str]:
    paths = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
    )
    findings = []
    for filename in sorted(set(os.fsdecode(paths).split("\0")) - {""}):
        path = ROOT / filename
        if path.is_symlink() or not path.is_file():
            findings.append(f"{filename}: expected a regular file")
            continue
        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            findings.append(f"{filename}: expected UTF-8 text")
            continue
        for number, line in enumerate(content.splitlines(), start=1):
            findings.extend(f"{filename}:{number}: {label}" for label in scan_line(line))
    return findings


def apply_reference(db: psycopg.Connection) -> None:
    # Model the Supabase roles and JWT subject in the same transaction as the DDL.
    db.execute("""
        CREATE ROLE anon NOLOGIN;
        CREATE ROLE authenticated NOLOGIN;
        CREATE ROLE service_role NOLOGIN BYPASSRLS;
        CREATE SCHEMA auth;
        CREATE TABLE auth.users (id uuid PRIMARY KEY);
        CREATE FUNCTION auth.uid() RETURNS uuid LANGUAGE sql STABLE
            AS $$
                SELECT (nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'sub')::uuid
            $$;
        GRANT USAGE ON SCHEMA auth TO authenticated;
    """)
    for filename in SQL_FILES:
        db.execute((ROOT / "sql" / filename).read_text(encoding="utf-8"))


def check_catalog(db: psycopg.Connection) -> None:
    tables = db.execute("""
        SELECT class.relname, class.relrowsecurity
        FROM pg_class AS class JOIN pg_namespace AS namespace ON namespace.oid = class.relnamespace
        WHERE namespace.nspname = 'public' AND class.relkind = 'r'
    """)
    if dict(tables) != dict.fromkeys(POLICIES, True):
        raise ValueError("Expected four public tables with row-level security enabled")

    policies = db.execute("""
        SELECT tablename, array_agg(cmd), bool_and(roles = ARRAY['authenticated']::name[])
        FROM pg_policies
        WHERE schemaname = 'public'
        GROUP BY tablename
    """)
    commands = {}
    for table, actions, authenticated_only in policies:
        if not authenticated_only or len(actions) != len(set(actions)):
            raise ValueError(f"{table}: expected one policy per command for authenticated users")
        commands[table] = set(actions)
    if commands != POLICIES:
        raise ValueError("Public table policy coverage differs from the access rules")

    foreign_keys = db.execute("""
        SELECT source.relname, target_schema.nspname, target.relname
        FROM pg_constraint AS fk
        JOIN pg_class AS source ON source.oid = fk.conrelid
        JOIN pg_class AS target ON target.oid = fk.confrelid
        JOIN pg_namespace AS target_schema ON target_schema.oid = target.relnamespace
        WHERE fk.contype = 'f' AND source.relnamespace = 'public'::regnamespace
    """)
    if set(foreign_keys) != FOREIGN_KEYS:
        raise ValueError("Public table foreign keys differ from the reference")

    stripe_key = db.execute("""
        SELECT attribute.attname
        FROM pg_constraint AS constraint_info
        JOIN pg_attribute AS attribute
            ON attribute.attrelid = constraint_info.conrelid
            AND attribute.attnum = constraint_info.conkey[1]
        WHERE constraint_info.conrelid = 'public.billing_events'::regclass
            AND constraint_info.contype = 'u' AND cardinality(constraint_info.conkey) = 1
            AND attribute.attnotnull
    """)
    if stripe_key.fetchall() != [("stripe_event_id",)]:
        raise ValueError("Stripe event IDs must have a standalone unique constraint and be required")


def main() -> None:
    findings = scan_repository()
    if findings:
        raise SystemExit("\n".join(findings))
    dsn = os.environ.get("COACHOS_TEST_DSN")
    if not dsn:
        raise SystemExit("Set COACHOS_TEST_DSN to a fresh, disposable PostgreSQL database.")
    with psycopg.connect(dsn) as db, db.transaction(force_rollback=True):
        apply_reference(db)
        check_catalog(db)
    print("Verified four tables, foreign keys, Stripe event uniqueness, RLS coverage, and public content.")


if __name__ == "__main__":
    main()
