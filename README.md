# CoachOS architecture showcase

Riley Lenahan built CoachOS to replace a fragile four-tab Google Sheets workbook. The coach depended on VLOOKUP, SUMIF, and manual copy-paste to track programs, check-ins, and billing across 20 clients. CoachOS moved those records into relational PostgreSQL tables. Coaches work across their assigned clients, and each client sees their own program, check-ins, and billing history.

This public case study includes a sanitized architecture diagram, schema, Supabase row-level security policies, and a release checklist. The production repository stays private to protect client data. The SQL and tests use synthetic accounts and events.

## Architecture

```mermaid
flowchart LR
    Browser["Browser<br/>React + TypeScript"] --> Vercel["Vercel<br/>Web app and server endpoints"]
    Browser --> Auth["Supabase Auth"]
    Browser --> Database["Supabase PostgreSQL<br/>Row-level security"]
    Auth -->|"Session identity"| Database
    Stripe["Stripe"] -->|"Signed webhook"| Vercel
    Vercel -->|"Accepted billing events"| Database
    Vercel -->|"Presign upload"| R2["Cloudflare R2"]
    Browser -->|"Presigned PUT"| R2
```

The browser uses the signed-in Supabase identity for database access. PostgreSQL grants coaches access through the client assignment on `profiles`. Clients can submit and update their own check-ins. Coaches can manage programs and check-ins for their assigned clients. A trusted provisioning path owns role and assignment changes. [Supabase RLS documentation](https://supabase.com/docs/guides/database/postgres/row-level-security)

The webhook handler verifies the Stripe signature against the raw request body. It records accepted events using `ON CONFLICT (stripe_event_id) DO NOTHING RETURNING id`. A returned row marks the first accepted delivery. If the handler adds another database update, it should gate that update on the returned row and commit both writes in the same transaction. [Stripe webhook documentation](https://docs.stripe.com/webhooks)

The upload endpoint checks access before issuing a short-lived R2 URL for one object key. A client can request a fresh URL after expiry and retry the same upload. [Cloudflare R2 presigned URL documentation](https://developers.cloudflare.com/r2/api/s3/presigned-urls/)

## Workbook to database

These labels describe the four workbook tabs by purpose.

| Workbook tab | PostgreSQL table | Record and relationship |
| --- | --- | --- |
| Client roster | `profiles` | One profile per Supabase Auth account. A client points to their coach. |
| Programs | `client_programs` | One program per row, linked to its client profile. |
| Weekly check-ins | `weekly_checkins` | One check-in per program per week. A composite foreign key ties the program to its client. |
| Billing | `billing_events` | One row per accepted Stripe event. The Stripe event ID is unique across clients. |

## Run the checks

Use Python 3.12 and a fresh PostgreSQL 16 instance. The verifier creates test roles and a minimal Supabase Auth shim inside a transaction and rolls it back. It needs a PostgreSQL role that can create roles with `BYPASSRLS`, such as the owner of a disposable local instance.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt

test_dir=$(mktemp -d /tmp/coachos-check.XXXXXX)
initdb -D "$test_dir/data" -U postgres --auth-local=trust --auth-host=reject
pg_ctl -D "$test_dir/data" -l "$test_dir/postgres.log" -o "-h '' -k $test_dir" -w start

export COACHOS_TEST_DSN="host=$test_dir dbname=postgres user=postgres"
python scripts/verify_schema.py
pytest -v

pg_ctl -D "$test_dir/data" -w stop
```

For a Supabase test project, apply `sql/schema.sql` followed by `sql/rls_policies.sql` as the same migration owner in one transaction. The local verifier supplies the Auth shim for plain PostgreSQL.

The checks run the SQL on PostgreSQL, inspect constraints and policy coverage, and exercise reads and writes as distinct users. The content scan flags common contact and credential patterns. Use the [regression checklist](docs/REGRESSION_CHECKLIST.md) for browser, Stripe test mode, and R2 staging checks.

[Riley Lenahan](https://rillenahan1234.github.io/lenahan-systems/) · [GitHub](https://github.com/rillenahan1234)
