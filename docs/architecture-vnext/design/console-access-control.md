# Console Access Control — Logins, Roles, and Delegated Visibility

Status: design sketch
Scope: DSX-Connect v2 operator console and its UI-facing APIs

## Problem

Today the v2 console has no user authentication. `/api/v1/ui/*`,
`/api/v1/execution/*`, and `/api/v1/control-plane/*` are open inside the
cluster; the only gate is the network (Caddy `remote_ip` allowlist on 443).
Machine callers (connectors, workers) authenticate with enrollment tokens and
HMAC — there is no concept of a *human* principal.

Goal: real logins plus RBAC-style scoping — e.g., a user delegated to specific
connectors/integrations sees only those, not the whole fleet.

## Guiding Constraint: Two Caller Types, One API Surface

`/execution` and `/control-plane` are called by both humans (via console JS)
and machines (connectors, workers, CLI). Auth must be **additive**:

- Machine routes keep enrollment-token / HMAC auth unchanged.
- Human auth applies to `/ui/*` and to dual-auth read paths the console
  needs. Where the console consumes execution/control-plane data directly,
  those endpoints accept *either* a console session *or* machine credentials.

## AuthN — Local Users, Cookie Sessions

Self-contained in Postgres; no external IdP dependency in v1.

```sql
cp_console_users (
  user_id        TEXT PRIMARY KEY,
  username       TEXT UNIQUE NOT NULL,
  pass_hash      TEXT NOT NULL,          -- argon2id
  role           TEXT NOT NULL,          -- admin | operator | viewer
  enabled        BOOLEAN NOT NULL DEFAULT TRUE,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
  last_login_at  TIMESTAMPTZ
)

cp_console_sessions (
  session_id     TEXT PRIMARY KEY,       -- random 256-bit
  user_id        TEXT NOT NULL REFERENCES cp_console_users,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
  expires_at     TIMESTAMPTZ NOT NULL,
  revoked_at     TIMESTAMPTZ,
  ip             TEXT,
  user_agent     TEXT
)
```

- `POST /ui/auth/login` → sets `dsx_session` cookie
  (HttpOnly, Secure, SameSite=Lax, ~12h expiry, sliding renewal).
- `POST /ui/auth/logout` → revokes session row.
- Server-side sessions (not JWTs) because they are revocable and need no
  signing-key management. OIDC/Google SSO can replace authN later without
  changing authZ.
- Login endpoint is rate-limited; argon2id via `argon2-cffi`.

## AuthZ — Roles + Delegations + Postgres RLS

The "only view connectors delegated to you" requirement is enforced at the
database layer using Row-Level Security, following the Supabase pattern but
self-hosted.

```sql
cp_console_delegations (
  delegation_id  TEXT PRIMARY KEY,
  user_id        TEXT NOT NULL REFERENCES cp_console_users,
  resource_type  TEXT NOT NULL,   -- 'integration' | 'connector' | 'scope'
  resource_id    TEXT NOT NULL,
  actions        TEXT[] NOT NULL, -- {'read'} | {'read','operate'}
  granted_by     TEXT NOT NULL,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
  UNIQUE (user_id, resource_type, resource_id)
)
```

### Roles

| Role | Sees | Can do |
| --- | --- | --- |
| `admin` | everything | user/delegation management, all operations |
| `operator` | delegated integrations/connectors/scopes | read + operate (enqueue scans, actions) on delegations |
| `viewer` | delegated resources | read-only |

`admin` bypasses RLS via a separate DB role or `BYPASSRLS`; console users map
to a single Postgres role `dsx_console` that is subject to RLS, with the
session's user identity passed per-transaction.

### RLS wiring

Postgres RLS needs the user identity inside the transaction. Two workable
mechanisms:

1. **`SET LOCAL app.user_id`** per transaction — the request handler sets it
   after authenticating; policies read `current_setting('app.user_id')`.
   Simple, no extra infra.
2. **JWT claims** (`request.jwt.claims`) — only if we later move to real
   JWTs/OIDC; skip for v1.

Example policy shape on `cp_integrations`:

```sql
CREATE POLICY console_integration_visibility ON cp_integrations
  FOR SELECT TO dsx_console
  USING (
    current_setting('app.console_role', true) = 'admin'
    OR EXISTS (
      SELECT 1 FROM cp_console_delegations d
      WHERE d.user_id = current_setting('app.user_id', true)
        AND d.resource_type = 'integration'
        AND d.resource_id = cp_integrations.integration_id
    )
  );
```

Equivalent policies on `cp_scopes`, `cp_connector_instances`, and (the hard
one) `cp_jobs`/`cp_job_items` — visibility inherits through
`job.integration_id`/`scope_id`.

### Why RLS over app-level filtering

- Filtering in `ui.py` is the pragmatic v1 fallback, but every new query is a
  chance to forget the filter. RLS makes "can't see it" a database guarantee.
- Aggregates (`cp_daily_scan_aggregates`) are keyed by `integration_id` — a
  single RLS policy on that table covers the dashboard too.
- Delegation changes take effect immediately, no cache invalidation.

## Enforcement Layers

1. **Edge (existing):** Caddy `remote_ip` allowlist stays — coarse network
   gate, unchanged.
2. **Session:** `require_console_principal` FastAPI dependency on `/ui/*`;
   resolves cookie → session → user → role. 401 unauthenticated, 403
   authenticated-but-unauthorized.
3. **Database:** RLS policies enforce row visibility for the `dsx_console`
   role on console-facing queries.
4. **Writes:** mutating endpoints check `actions` grants
   (`read` vs `operate`) in addition to RLS — RLS alone can't express "may
   read but not enqueue."

## Console UI Changes

- Login page served by `/ui/auth` when no session; existing
  `operator_console.html` bootstraps only after auth.
- 401/403 handling in `assets/*.js`: redirect to login, hide/disable
  unauthorized resources rather than erroring.
- Admin surface (user/delegation management) behind `role=admin`.

## Machine-Caller Compatibility

- `/execution`, `/control-plane`, `/files` remain machine-auth; console read
  paths that need them go through `/ui/*` proxies that run under the
  `dsx_console` DB role, or those routes accept dual auth (session *or*
  enrollment token/HMAC).
- Workers never touch console tables; `cp_console_*` tables are invisible to
  them by role grants.

## Migration Path

1. **Phase 1:** users + sessions + `require_console_principal` on `/ui/*`;
   admin sees everything (RLS policies exist but only `admin` role in use).
   Login page ships. *(Delivers logins; delegation still manual.)*
2. **Phase 2:** delegations table + RLS policies + `dsx_console` DB role;
   flip console queries to the restricted role. *(Delivers "see only what's
   delegated to you.")*
3. **Phase 3:** OIDC/Google SSO as alternate authN; operator self-service
   delegation requests.

Phase 1 alone is already a large improvement over today's open console.

## Open Questions

- Single `dsx_connect` deployment = single tenant of users; multi-tenant
  delegation (customer A's users vs customer B's) is a later concern — the
  schema leaves room (`tenant_id` on delegations) but v1 assumes one tenant.
- Audit logging of console actions (who viewed/operated on what) — likely
  wanted; `cp_console_sessions` + a `cp_console_audit` table is the obvious
  shape but adds write volume.
- Whether `viewer` needs any operate rights at all (e.g., "request rescan"
  is arguably a viewer-safe action) — product decision.
