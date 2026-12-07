# Threat Model v1 — Integrity Agentic Media Buyer

**Version:** 1.0  
**Owner:** Cybersecurity Engineer  
**Reviewers:** AI Engineer (Lead), DevOps Engineer  
**Project:** Integrity Agentic Media Buyer (Python)

---

## 1. Scope & Architecture Overview
- **System Purpose:** Internal AI Media Buyer Agent for market/competitor research, ad copy & campaign planning, tenant/client memory management, and reporting with human-in-the-loop approval gates.
- **Core Components & Repo Mapping:**
  - **Agent Core:** `app/agent/core.py`, `app/agent/runner.py`, `app/agent/tool_registry.py`
  - **Gateways & Ingestion:** Messaging channels (e.g., Telegram), invite flows, and file uploads
  - **Search & Web Fetching:** `app/tools/web_search.py`, `app/tools/web_reader.py`, `app/integrations/web_fetch.py`
  - **Memory & Persistence:** PostgreSQL multi-tenant storage (`tenant_id`), `config/memory_policy.yaml`
  - **Security Controls:** `app/security/` (`identity.py`, `access.py`, `guards.py`, `url_safety.py`, `redaction.py`, `audit.py`, `rate_limit.py`)
  - **Limits & Policies:** `config/limits.yaml`, `personas/` / `role.yaml`

---

## 2. Critical Assets
1. **Tenant & Client Business Data:** Campaign strategies, budgets, client profiles, and isolated memory records scoped by `tenant_id`.
2. **Credentials, Tokens & PII:** API keys, bot tokens, invite tokens, and personally identifiable information (PII) across prompts, outputs, logs, and audit trails.
3. **Agent Behavioral & Execution Integrity:** Protection against prompt hijacking, memory poisoning, unauthorized tool invocation, and bypassing human approval gates.
4. **Service Availability & Network Boundary:** Protection against token/API exhaustion and outbound/internal network abuse (SSRF).

---

## 3. Threat Actors
| Actor | Profile & Capability | Primary Goals |
| :--- | :--- | :--- |
| **Internal User / Manager** | Authenticated user with a specific role in `role.yaml` | Cross-tenant data access, privilege escalation, or triggering external actions without approval |
| **External Client** *(if Customer Chat is enabled)* | External user interacting through a customer-facing chat flow | Extracting internal/other tenants' data, prompt injection, or poisoning shared context |
| **Malicious Web Content / File** | Untrusted search result, external webpage, or uploaded file | Indirect prompt injection, memory poisoning, or triggering SSRF via URL fetching |
| **Network / Supply Chain Attacker** | External attacker targeting exposed endpoints or dependencies | Exploiting misconfigurations, leaked secrets, or vulnerable third-party packages |

---

## 4. Trust Boundaries & Entry Points
- **Boundary 1 (External Channels → Gateway):** Chat messages, invite links/codes, and uploaded files.
- **Boundary 2 (Agent Tools → External Web):** Search queries, fetched URLs, and external webpage content.
- **Boundary 3 (Agent Core → Memory & DB):** Read/write queries across tenants, clients, and users.
- **Boundary 4 (System → Logs & External LLM APIs):** Outbound prompts, responses, application logs, and audit logs.

---

## 5. Threat Matrix & Mitigations

| ID | Threat | Entry Point / Component | Impact | Required Controls & Security Tests |
| :--- | :--- | :--- | :--- | :--- |
| **T-01** | **Direct & Indirect Prompt Injection** | User chat messages, `web_search.py`, `web_reader.py`, `web_fetch.py`, file uploads | Overriding system instructions, leaking sensitive context, or invoking unintended tools | • Treat all user and external web/file text as untrusted data<br>• Separate system instructions from retrieved content (`guards.py`)<br>• Enforce tool permissions in code, not prompts<br>• **Test:** `tests/security/test_prompt_injection.py` |
| **T-02** | **SSRF & Unsafe Web Fetching** | `web_search.py`, `web_reader.py`, `web_fetch.py` | Internal network scanning, accessing `localhost`, private IPs, cloud metadata, or DNS/redirect bypasses | • Validate URL scheme (`http`/`https` only) and resolved IP in `app/security/url_safety.py`<br>• Block loopback, private, link-local, and metadata IP ranges<br>• Restrict redirects, response size, and timeouts<br>• **Test:** `tests/security/test_url_safety.py` |
| **T-03** | **Cross-Tenant & Broken Access Control** | DB queries, memory retrieval, tools, invite flows | Unauthorized access or modification of another tenant's/client's data or restricted actions | • Enforce `tenant_id` filtering on every DB/memory query<br>• Enforce `role.yaml` checks in `app/security/access.py` and `identity.py`<br>• Validate invite scope & expiration<br>• **Tests:** `test_tenant_isolation.py`, `test_client_isolation.py`, `test_permissions.py`, `test_invites.py` |
| **T-04** | **Memory Poisoning** | External web content, user chats, memory write paths | Corrupting long-term memory and skewing future campaign outputs or decisions | • Never write raw untrusted web content directly into long-term memory<br>• Enforce `config/memory_policy.yaml` and strict user/tenant isolation<br>• **Test:** `tests/security/test_memory_isolation.py` |
| **T-05** | **Human Approval Gate Bypass** | External communication or state-changing tools (`tool_registry.py`) | Sending unapproved messages/reports or modifying critical records | • Require explicit human approval confirmation in `Agent Core` before executing external/high-impact tools<br>• Log approval decisions in `audit.py` |
| **T-06** | **PII & Secret Leakage** | Prompts, LLM responses, application logs, `audit.py` | Exposure of API keys, tokens, or personal user/client data | • Apply `app/security/redaction.py` before logging or sending sensitive payloads<br>• Strict secrets management (no hardcoded secrets or real data in dev/tests) |
| **T-07** | **Resource & Cost Exhaustion** | Messaging channels, search/fetch tools, LLM loops | Excessive API/token spend or denial of service | • Enforce per-user/tenant limits via `app/security/rate_limit.py` and `config/limits.yaml` |

---

## 6. Non-Negotiable Security Guardrails (Never Cut)
1. **Strict Authorization:** Role and permission checks (`access.py`) enforced in code before any data access or tool execution.
2. **Multi-Tenant & Client Isolation:** Mandatory `tenant_id` (and client scope) isolation at the data and memory layer.
3. **Human-in-the-Loop Gate:** No external or high-impact action executes without explicit human approval.
4. **Privacy & Consent Compliance:** PII redaction in logs and adherence to legal consent/retention requirements before production/pilot real data.