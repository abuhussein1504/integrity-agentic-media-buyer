# Threat Model - integrity-agentic-media (v1.1)

Covers the security risks for the AIO (AEO/GEO) workflow:
Onboard -> Learn -> Audit -> Plan -> Approve -> Implement -> Measure.

## Scope
- Entry points: Telegram bot, CLI/terminal, invite and auth flows, future dashboard.
- Research and crawling: `app/tools/web_search.py`, `app/tools/web_reader.py`, `app/integrations/web_fetch.py`.
- Agent core: `app/agent/core.py`, `app/agent/runner.py`, `app/agent/tool_registry.py`, memory and state.
- External services: WordPress (REST API / MCP adapter), Google Search Console, ClickUp, LLM APIs.
- Security modules: `app/security/` (`identity.py`, `access.py`, `url_safety.py`, `guards.py`, `redaction.py`, `audit.py`, `rate_limit.py`).

## What we need to protect
- Credentials and tokens: WordPress app passwords, Google/ClickUp OAuth tokens, LLM and search API keys. Keep them in the vault, not in prompts or logs.
- Client data: `tenant_id`, `client_id`, audit outputs, memory, invite tokens.
- Approval state: Gate A (internal) and Gate B (client) tied to `plan_version` and `before_hash`.
- External input: crawled HTML/text, competitor pages, search snippets, uploaded files, user messages.

## Main priorities
1. No unapproved writes: only execute changes that match the exact approved plan and `before_hash`.
2. Strict client isolation: one client must never read data, memory, or credentials belonging to another.
3. Safe integrations: WordPress, Google Search Console, and ClickUp shouldn't open a path into our system.

## Threats

### T-01: SSRF and redirect bypass
The crawler fetches URLs from user input or web pages. An attacker could point it to localhost, private IPs, cloud metadata endpoints, or redirect a public URL to an internal address.
- Fix: allow only `http`/`https`, reject embedded credentials and malformed hosts, block internal hostnames/suffixes and metadata IPs, resolve DNS and check all returned IPs (including IPv4-mapped/tunneled IPv6), disable auto-redirects, and re-check every redirect hop.

### T-02: Prompt injection (direct and indirect)
Hidden text inside crawled pages, search results, or user messages tries to override instructions, trigger unintended tools, or pull data out of context.
- Fix: keep Learn and Audit stages read-only (no write tools attached), treat crawled text strictly as data, flag/strip hidden or control payloads, and enforce approval checks in code outside the LLM.

### T-03: Unapproved, stale, or duplicate writes
A job tries to publish without both Gate A and Gate B approvals, reuses an approval from an older `plan_version`, writes over a page edited after approval (`before_hash` mismatch), or duplicates changes when retried.
- Fix: verify both approvals in the gateway before any write, check `plan_version` and `before_hash`, use idempotency keys, back up first, apply to staging before production, work in small batches, and keep a stop switch.

### T-04: Cross-tenant or cross-client data leaks
A query, job, or credential lookup returns data belonging to the wrong `tenant_id` or `client_id`, or a user accesses resources above their role.
- Fix: scope every query, job, memory lookup, and secret fetch to the authenticated `tenant_id` and `client_id`, and cover these paths with automated tests.

### T-05: Memory poisoning
Untrusted web content or unverified input gets saved into long-term memory and affects future audits or plans.
- Fix: separate temporary/untrusted data from long-term memory, enforce write policies and provenance checks, and test isolation.

### T-06: Secret and PII leaks
API keys, vault credentials, or personal/client info end up in logs, error messages, prompts, or git commits.
- Fix: keep secrets in the vault only, run redaction before logging, never inject credentials into prompts, and keep `.env` out of git.

### T-07: Abuse and cost exhaustion
Retry loops, runaway agent steps, or spammy requests burn through LLM/search budgets or slow down the service.
- Fix: enforce rate limiting, step and budget caps in `config/limits.yaml`, and auto-pause failing client jobs.

### T-08: WordPress / MCP over-privilege
Using an admin WordPress account or a wide-open MCP adapter lets the agent edit plugins, themes, users, or pages outside the approved task.
- Fix: give each client a dedicated least-privilege WordPress user and restrict the gateway to an allow-list of endpoints and fields.

### T-09: Google Search Console and ClickUp integration abuse
Over-scoped or mismatched OAuth tokens expose another client's data, or forged/unverified webhooks (for example, ClickUp status changes) trigger jobs or fake approvals.
- Fix: request minimal OAuth scopes, store tokens per `client_id`, verify webhook signatures, and never treat an unverified external task status as Gate A/B approval.

### T-10: Approval replay, forgery, or role bypass
Someone without the right role approves Gate A or Gate B, approves their own request where separation is needed, or replays an old approval payload on another target.
- Fix: store approver identity, role, timestamp, `client_id`, `plan_version`, and `before_hash` on the server side, and make approvals single-use inside the write gateway.

### T-11: Telegram and invite abuse
Unauthorized Telegram accounts send commands to the bot, or invite tokens are guessed, reused, logged, or tied to the wrong `tenant_id` or role.
- Fix: enforce a Telegram allow-list in the gateway; use high-entropy, expiring, single-use invite tokens bound to a specific `tenant_id` and role, and redact tokens from logs.

### T-12: Missing backup, staging bypass, or broken rollback
Writing straight to production or skipping backups leaves a client site broken with no clean way to restore it.
- Fix: take a backup before any write, push to staging first, and test rollback on non-production pages.

### T-13: Audit log gaps and dependency risks
Missing or editable logs make it hard to trace who approved or changed what, and outdated packages or misconfigured containers introduce known vulnerabilities.
- Fix: write append-only audit logs (actor, approvals, target, `plan_version`, `before_hash`, model, cost, errors) and review dependencies/config with DevOps before release.

## Mapping to code and tests

| ID | Threat | Code / Config | Tests | Status |
|---|---|---|---|---|
| T-01 | SSRF and redirects | `app/security/url_safety.py`, `app/integrations/web_fetch.py`, `app/tools/web_reader.py`, `app/tools/web_search.py` | `tests/security/test_url_safety.py` | Done |
| T-02 | Prompt injection | `app/security/guards.py`, `app/agent/tool_registry.py`, `app/tools/web_reader.py` | `tests/security/test_prompt_injection.py` | Planned |
| T-03 | Unapproved/stale/duplicate writes | `app/agent/core.py`, `app/agent/tool_registry.py` (+ future WP/MCP gateway) | To add (Gate A/B, `plan_version`, `before_hash`, idempotency) | Planned |
| T-04 | Tenant/client leaks | `app/security/identity.py`, `app/security/access.py` | `tests/security/test_tenant_isolation.py`, `tests/security/test_client_isolation.py`, `tests/security/test_permissions.py` | Planned |
| T-05 | Memory poisoning | `app/security/guards.py`, `config/memory_policy.yaml` | `tests/security/test_memory_isolation.py` | Planned |
| T-06 | Secret/PII leaks | `app/security/redaction.py`, `app/security/audit.py` | To add | Done (wiring pending) |
| T-07 | Abuse/cost exhaustion | `app/security/rate_limit.py`, `config/limits.yaml` | To add | Done (wiring pending) |
| T-08 | WordPress / MCP over-privilege | Future WP/MCP adapter | To add before Implement stage | Planned |
| T-09 | Google / ClickUp abuse | Future GSC / ClickUp modules | To add | Planned |
| T-10 | Approval replay/forgery | `app/security/access.py`, `app/agent/core.py` | To add | Planned |
| T-11 | Telegram and invite abuse | `app/security/identity.py`, `app/security/access.py` | `tests/security/test_invites.py` | Planned |
| T-12 | Backup/staging/rollback | Future WP/MCP gateway | To add before live writes | Planned |
| T-13 | Audit logs and dependencies | `app/security/audit.py`, CI / deps | Audit review and dependency scan | Planned |

## Before shipping
- Security tests under `tests/security/` pass before merging to `main`.
- Audit-only phase: confirm no write tools are registered during Learn/Audit (T-01, T-02).
- Plan and Approve phase: confirm Gate A/B checks, roles, `plan_version`, and `before_hash` invalidation (T-03, T-10).
- Before live client writes: check audit logs, test backup/staging rollback (T-12), review dependencies (T-13), and list any open risks.