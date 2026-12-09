# Threat Model — Integrity Agentic Media Buyer (v1)

**Status:** Draft v1  
**Owner:** Security Engineering  
**Scope:** MVP (Telegram/Terminal channels, web search/fetch, multi-tenant memory/DB, human approval gates)

---

## 1. System Boundary & Attack Surface

- **Core Runtime:** `app/agent/core.py`, `runner.py`, `tool_registry.py`
- **External Integrations & Tools:** `app/tools/web_search.py`, `web_reader.py`, `app/integrations/web_fetch.py`
- **State & Storage:** Tenant-scoped DB records (`tenant_id`), memory store governed by `config/memory_policy.yaml`
- **Security Controls:** `app/security/` (`identity.py`, `access.py`, `guards.py`, `url_safety.py`, `redaction.py`, `audit.py`, `rate_limit.py`)

---

## 2. Assets to Protect

1. **Tenant & Client Data:** Campaign briefs, ad copy, budgets, client records, and per-tenant memory (`tenant_id` isolation).
2. **Credentials & Sensitive Data:** API keys, bot tokens, invite secrets, and PII across prompts, outputs, and logs.
3. **Execution Integrity:** Tool invocation boundaries, memory write integrity, and mandatory human approval before external/state-changing actions.
4. **Compute & Network Boundaries:** Outbound network access from fetch/search tools and token/API rate budgets (`config/limits.yaml`).

---

## 3. Threat Actors

- **Authenticated Internal User (Staff / Manager):** Attempts privilege escalation beyond `role.yaml` or cross-tenant data access.
- **External End-User (Customer Chat, if enabled):** Attempts prompt injection, cross-client data extraction, or memory poisoning.
- **Untrusted External Content (Web Pages / Search Results / Uploads):** Delivers indirect prompt injection payloads or malicious URLs/redirects.
- **External / Supply Chain Attacker:** Targets exposed gateways, misconfigurations, or vulnerable dependencies.

---

## 4. Threat Scenarios & Mitigations

| ID | Threat | Vector | Impact | Required Control & Verification |
| --- | --- | --- | --- | --- |
| **T-01** | **Prompt Injection (Direct & Indirect)** | Chat inputs, search snippets, fetched web content, uploaded files | Instruction override, sensitive context leak, unauthorized tool calls | Delimit untrusted content from system instructions (`guards.py`), enforce strict tool schemas/allow-lists. Verify via `tests/security/test_prompt_injection.py`. |
| **T-02** | **SSRF & Malicious URL Fetch** | `web_search.py`, `web_reader.py`, `web_fetch.py` | Internal network scanning, localhost/metadata access, redirect/DNS rebinding bypass | Enforce scheme/host/resolved-IP checks (`url_safety.py`), block loopback/private/link-local ranges, disable unsafe redirects, set timeouts/size caps. Verify via `tests/security/test_url_safety.py`. |
| **T-03** | **Cross-Tenant / Broken Access Control** | DB queries, memory lookups, tool calls, invite flows | Unauthorized read/write across `tenant_id` or client boundaries | Enforce `tenant_id` scoping and RBAC (`identity.py`, `access.py`, `role.yaml`) at code/DB layer—never rely on LLM prompts. Verify via `test_tenant_isolation.py`, `test_client_isolation.py`, `test_permissions.py`, `test_invites.py`. |
| **T-04** | **Memory Poisoning** | Untrusted web content or user chat persisted to memory | Corrupted long-term context affecting future outputs/decisions | Filter/validate inputs before persistence, enforce `config/memory_policy.yaml` and user/tenant isolation. Verify via `tests/security/test_memory_isolation.py`. |
| **T-05** | **Human Approval Bypass** | State-changing or external-facing tool execution | Unapproved external messages, imports, or data mutations | Block execution in `tool_registry.py` / `core.py` until explicit user confirmation is recorded. |
| **T-06** | **PII & Secret Leakage** | Application logs, audit logs, LLM traces/outputs | Exposure of API keys, tokens, or user/client PII | Run `redaction.py` on logs and external payloads; audit `audit.py` output during testing and pilot. |
| **T-07** | **Resource / Token Abuse** | High-frequency requests, large page fetches, tool loops | Cost spikes or service degradation | Enforce `rate_limit.py`, fetch size/timeout caps, and `config/limits.yaml` execution bounds. |

---

## 5. Non-Negotiable Release Gates

- Strict `tenant_id` and client data isolation enforced in data/access layers.
- Role-based permission checks (`role.yaml` / `access.py`) active on all protected actions.
- Explicit human approval required for high-impact or external actions.
- User consent and privacy requirements validated prior to production/pilot data usage.