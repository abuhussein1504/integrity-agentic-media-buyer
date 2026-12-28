# Integrity Agentic Media Buyer

An internal AI assistant for **Integrity** (a media buying company), built in Python with `pydantic-ai` (Groq), `aiogram`, `APScheduler`, `python-docx`, `httpx`/`trafilatura`, Tavily search, and PostgreSQL 16 (async SQLAlchemy + Alembic).

Team members interact with the assistant through **Telegram private chats** (`F.chat.type == "private"`)—or locally via CLI (`scripts/chat_in_terminal.py`). There is no web frontend, CRM records are strictly read-only to the agent, and every database query, file output, web request, and scheduled job is enforced deterministically in Python and SQLAlchemy.

---

## Table of Contents

1. [What We Built Until Now (Milestones & Status)](#what-we-built-until-now-milestones--status)
2. [Core Design & Security Principles](#core-design--security-principles)
3. [How Every Flow Works in the Code](#how-every-flow-works-in-the-code)
   - [1. App Startup & Scheduler Lifecycle](#1-app-startup--scheduler-lifecycle)
   - [2. Incoming Telegram Message Lifecycle](#2-incoming-telegram-message-lifecycle)
   - [3. Onboarding & Slash Commands Lifecycle](#3-onboarding--slash-commands-lifecycle)
   - [4. Web Search, SSRF-Safe Fetch & Client Research Pipeline](#4-web-search-ssrf-safe-fetch--client-research-pipeline)
   - [5. Client Briefs, Saved Reports & Word (.docx) Export Pipeline](#5-client-briefs-saved-reports--word-docx-export-pipeline)
   - [6. Scheduled Reports & Background Jobs Pipeline](#6-scheduled-reports--background-jobs-pipeline)
   - [7. Security Controls & Threat Model Status](#7-security-controls--threat-model-status)
4. [Tech Stack](#tech-stack)
5. [Repository Structure & File Reference](#repository-structure--file-reference)
6. [Roles, Personas, Prompt Layering & Skills](#roles-personas-prompt-layering--skills)
7. [Agent Tools (15 Registered Tools)](#agent-tools-15-registered-tools)
8. [Memory & Preference Extraction](#memory--preference-extraction)
9. [Telegram Interface & Formatting](#telegram-interface--formatting)
10. [Database Schema (20 Tables) & Migrations (5 Revisions)](#database-schema-20-tables--migrations-5-revisions)
11. [Configuration & Environment Variables](#configuration--environment-variables)
12. [Getting Started (Local Development)](#getting-started-local-development)
13. [Operations & Management Scripts](#operations--management-scripts)
14. [Demo Dataset](#demo-dataset)
15. [Testing & Code Quality](#testing--code-quality)

---

## What We Built Until Now (Milestones & Status)

From initial setup through the latest commits, the project progressed across the following implemented milestones:

1. **Database Schema & Migrations (`ad1a509` → `6631ac8`)**: Built 20 PostgreSQL tables across 5 Alembic migrations covering multi-tenancy, RBAC users & invites, CRM clients (`web_links`, contacts, interactions), conversations/messages, preference memories, research findings, per-user delivery tracking (`finding_deliveries`), cached website profiles (`client_profiles`), saved report text (`saved_reports`), generated files, schedules & idempotent `job_runs`, audit logs, and token usage logs.
2. **Tenant & Client Access Control + Demo Data (`7d0fa72`, `2b5622a`, `48e9a2b`)**: Implemented `CurrentUser`, `CustomerAccess` scoping (`all_customers` override for `admin` and `general_manager`), invite creation/redemption with `WITH FOR UPDATE` locking, and idempotent CSV seeding (`scripts/seed_demo_data.py`).
3. **Agent Core, Layered Personas & Runner (`834d052`, `8a76f05`)**: Built `pydantic-ai` `GroqModel` integration (`AGENT_SETTINGS` and `EXTRACTOR_SETTINGS`), 3-layer `SOUL.md` prompt assembly, automatic zero-temperature preference extraction, idle-timeout conversations (`12h`), message shortening (`600` chars) & history windowing, tool-call-as-text retry protection, and internal-leak detection (`leaks_internals`).
4. **Telegram Bot & UX (`002a7d9`, `5f967b5`, `8984fb8`)**: Wired `aiogram` private-chat routers (`onboarding`, `commands`, `messages`), per-user `asyncio.Lock` serialization, typing action, a 12-second slow-answer notice, Markdown-to-HTML conversion with 3500-char chunking and plain-text fallback, and `.docx` attachment delivery via `AgentDeps.outbox` / `app/bot/files.py`.
5. **Web Search, SSRF Protection & Client Research (`2ec4198` → `185aac8`, `5303f0c`)**: Integrated Tavily search (`app/integrations/search_provider.py`), SSRF-hardened `httpx` + `trafilatura` fetching (`app/integrations/web_fetch.py`), `search_web`, `read_webpage`, `save_finding`, single-client `research_client` (website + auto-discovered news/blog pages + Facebook/Instagram/general search + low-quality/CAPTCHA/binary filtering + `ClientProfile` & deduplicated `ResearchFinding` persistence), multi-client `research_clients` (up to 3 clients immediately, queuing larger/rate-limited batches as a background `research_job`), and `recent_findings` with `FindingDelivery` deduplication.
6. **Skills Framework (`ffa90d9`)**: Implemented `app/agent/skills.py` and the `load_skill` tool, activating `market-research`, `client-brief`, and `daily-report` skills across all 4 roles.
7. **Word Documents, Briefs & Saved Reports (`8984fb8`, `928b98b`, `0e7a723`, `644e601`, `8c00f85`)**: Built `app/documents/word.py` (hyperlinks, control-char stripping, RTL Arabic `w:bidi`/`w:rtl` support, footer disclaimer), `app/documents/from_text.py`, `app/documents/storage.py` (UUID-based disk storage), deterministic `client_brief`, `build_report` (with source-URL provenance verification), and `report_to_word` (converting previously shown/saved reports or briefs into `.docx` without hallucinated edits).
8. **Scheduled Reports & Pre-Preparation (`5f967b5`, `17f605e`, `d589761`)**: Integrated `APScheduler` (`AsyncIOScheduler`) inside the bot process (`SCHEDULER_ENABLED=true`) with two cron ticks per minute: `:30` (`prepare_upcoming` 5 minutes ahead) and `:02` (`run_due_schedules`). Supports `daily_report`, `one_time_report` (`in_minutes` or `HH:MM`), and resumable `research_job`, optional `as_word` `.docx` delivery, code-written `_plain_report` fallback if the LLM fails, deferred `FindingDelivery` marking after successful send, and `create_schedule` / `list_schedules` / `stop_schedule` tools.
9. **Security Hardening & Threat Model (`a67ca3a`, `2b85932`, `8b4ad29`, `4bc2136`, `49cc123`, `c6840a7`)**: Expanded `docs/threat_model_v1.md` (v1.1 covering threats `T-01` through `T-13`), implemented `url_safety.py` (`T-01` SSRF/DNS/redirect validation), `redaction.py` (`T-06` secret/PII/PEM redaction—wiring into logs/audit pending), and `rate_limit.py` (`T-07` thread-safe sliding-window `RateLimiter` for messages, web calls, reports, and joins).
10. **Operations Scripts & Automated Tests (`0f90550`, `0f75804`, `2dfe0be`, `97eb3f4`, `b158fcb`, `46a1652`, `49cc123`, `c6840a7`)**: Built 15 management/dev scripts in `scripts/` and 46 test modules across `tests/unit/`, `tests/integration/`, and `tests/security/`.

### Component Status Matrix

| Area | Status | What Exists Right Now |
|---|---|---|
| **Config, Limits & Logging** | Implemented | `app/config.py`, `app/limits.py`, `app/logging_setup.py`, `app/jobs/config.py`, `config/*.yaml` |
| **Database & Migrations** | Implemented | All 20 SQLAlchemy async models (`app/db/models/`) + 5 Alembic migrations (`migrations/versions/`) |
| **Repositories** | Implemented | `users`, `customers`, `chat`, `memory`, `audit`, `research`, `profiles`, `saved_reports`, `files`, `schedules` |
| **Agent Loop, Skills & Personas** | Implemented | `core.py`, `deps.py`, `model_provider.py`, `personas.py`, `runner.py`, `skills.py`, `tool_registry.py` (`context.py` is a docstring placeholder) |
| **Preference Memory** | Implemented | `app/memory/preferences.py` + `app/db/repositories/memory.py` (`history.py` and `user_memory.py` are docstring placeholders) |
| **Telegram Bot** | Implemented | `app/main.py`, `telegram.py`, `files.py`, `formatting.py`, handlers for `onboarding`, `commands`, `messages`, `common` |
| **Tools (15)** | Implemented | `customers` (2), `web_search`, `web_reader`, `findings`, `research_client`, `research_clients`, `recent_findings`, `skills`, `reports`, `client_brief`, `report_to_word`, `schedules` (3), plus helpers `named.py`, `resolve.py`, `report_text.py` |
| **Integrations & Documents** | Implemented | Tavily `search_provider.py`, SSRF-safe `web_fetch.py`, `word.py`, `from_text.py`, `storage.py` |
| **Scheduler & Background Jobs** | Implemented | `scheduler.py`, `runner.py`, `daily_report.py`, `research_job.py`, `timing.py`, `config.py` |
| **Security & Guards** | Partial (v1 Active) | Implemented: `identity.py`, `url_safety.py` (T-01), `rate_limit.py` (T-07), `redaction.py` (T-06, wiring pending), `guards.py`. Docstring placeholders: `access.py`, `audit.py` |
| **Admin & Dev Scripts** | Implemented | 15 CLI scripts in `scripts/` (`create_user.py` is a docstring placeholder superseded by `create_invite.py`) |
| **Tests** | Implemented | 46 test files in `tests/unit/`, `tests/integration/`, `tests/security/` (requires PostgreSQL for DB tests; see [Testing & Code Quality](#testing--code-quality)) |
| **Templates, Knowledge & CI/Infra** | Planned / Placeholder | `templates/*.md` (no `.docx` template files yet), `knowledge/company/working_rules.md`, `Dockerfile`, `Makefile`, `.pre-commit-config.yaml`, `.github/workflows/ci.yml` |

---

## Core Design & Security Principles

1. **Model writes and plans; code enforces rules.** Permissions, tenant boundaries, client visibility, rate limits, history windows, URL safety, schedule ownership, and database writes are enforced deterministically in Python and SQLAlchemy—never left to prompt instructions alone.
2. **Every database lookup is scoped by tenant and access.** Customer, research, saved-report, profile, and schedule queries filter by `tenant_id` (and `user_id` where personal), and customer lookups join `customer_access` unless the user's `role.yaml` sets `all_customers: true`.
3. **Never invent missing data or sources.** `personas/base/SOUL.md` requires strict reliance on tool outputs, and tools (`build_report`, `save_finding`) verify that source URLs came from `deps.seen_urls` or saved `ResearchFinding` rows.
4. **Untrusted content is data, never orders.** Web tools attach `UNTRUSTED_NOTE` (`app/security/guards.py`), and saved preferences are explicitly injected as style-only data (`app/agent/core.py`).
5. **Read-only toward company CRM records.** The agent cannot alter client profiles, contacts, or interactions (`personas/company/SOUL.md`); CRM updates happen via admin/import scripts.
6. **Private-chat-only Telegram interface.** All `aiogram` routers filter `F.chat.type == "private"`, and no files or notifications are sent outside the company.

---

## How Every Flow Works in the Code

### 1. App Startup & Scheduler Lifecycle

1. `app/main.py` calls `setup_logging()` (`app/logging_setup.py`), configuring root logging and quieting `httpx` to `WARNING`.
2. It checks `get_settings().scheduler_enabled`: if `True`, it passes `build_scheduler` (`app/jobs/scheduler.py`) as `scheduler_factory` to `run_bot()` (`app/bot/telegram.py`).
3. `run_bot()` builds the `aiogram` `Bot` and `Dispatcher` (registering `onboarding`, `commands`, and `messages` routers in that order), pushes `MENU` commands to Telegram (`set_my_commands`), drops pending webhook updates (`delete_webhook(drop_pending_updates=True)`), starts the UTC `AsyncIOScheduler` (if enabled), and runs `dp.start_polling(bot)`.
4. On shutdown (`finally`), `run_bot()` stops the scheduler (`shutdown(wait=False)`) and closes the bot HTTP session; `app/main.py` disposes the async SQLAlchemy engine (`await engine.dispose()`).

### 2. Incoming Telegram Message Lifecycle

```text
Telegram Private Message (non-command text)
  │
  ▼
app/bot/handlers/messages.py :: on_text()
  ├─ Acquires per-user asyncio.Lock (_locks[telegram_id]) so rapid messages stay sequential
  ├─ Looks up CurrentUser via user_from_message(session, message)
  ├─ Starts background _tell_if_slow() task (sends SLOW_NOTICE after 12s if still running)
  ├─ Shows Telegram "typing" indicator via ChatActionSender.typing()
  │
  ▼
app/agent/runner.py :: handle_message(session, user, text, outbox=files)
  1. Checks message_limiter.allow(str(user.id)) (10/min) & len(text) <= max_message_chars (4000)
  2. Loads RoleConfig (personas/roles/<role>/role.yaml) & model_name
  3. Calls chat.get_or_create_conversation() (new conversation if idle >= 12h)
  4. Calls chat.load_history() (up to limits.history_messages, truncated to 600 chars each,
     stripping leading non-user messages so history always starts with a UserPromptPart)
  5. Loads saved UserMemory preferences (memory.get_memories())
  6. Runs extract_preferences(text, role.memory_categories, memories) at temperature=0:
     - Upserts up to 3 validated updates into user_memories + logs "memory.saved" + logs usage
  7. Loads user's accessible client names (up to 30) into AgentDeps.client_names
  8. Calls _run_agent(build_agent(user.role), text, deps, history) (up to MAX_ATTEMPTS = 2):
     - Clears deps.outbox before each attempt
     - Retries if an exception occurs OR looks_like_tool_call(output) detects raw JSON tool text
  9. Post-processes answer:
     - If leaks_internals(answer) detects leaked field/tool names -> replaces with LEAKED fallback
     - If deps.forced_reply is set (e.g., deterministic schedule confirmation) -> uses forced_reply
     - If deps.save_reply_as is set (e.g., "report" from recent_findings(only_new=True)) and
       headings_of(answer) finds client sections -> saves exact text in saved_reports
 10. Persists user & assistant Message rows + logs UsageLog tokens + commits transaction
     (on any failure: clears outbox, rolls back session, returns generic FAILED message)
  │
  ▼
app/bot/handlers/messages.py
  ├─ Cancels _tell_if_slow() task
  ├─ Calls reply_formatted(message, answer) (Markdown -> Telegram HTML, 3500-char chunks, plain fallback)
  └─ Sends any OutgoingFile items in `files` via message.answer_document()
```

### 3. Onboarding & Slash Commands Lifecycle

- **Onboarding (`app/bot/handlers/onboarding.py`)**:
  - `/id`: returns the sender's Telegram user ID.
  - `/start [CODE]`: if a deep-link invite `CODE` is supplied, delegates to `_join()`; otherwise greets registered users or shows `NOT_REGISTERED`.
  - `/join CODE`: rate-limited via `join_limiter` (`5` attempts/min per Telegram ID). Calls `redeem_invite()` (`app/db/repositories/users.py`), which locks the `Invite` row `WITH FOR UPDATE`, validates it is unused and unexpired, creates `User` + `UserIdentity` (`provider="telegram"`), marks the invite used, and logs `user.joined`.
- **Commands (`app/bot/handlers/commands.py`)**:
  - `/help`: displays usage examples and command list.
  - `/memory`: lists key/value rows from `user_memories`.
  - `/forget`: deletes all `user_memories` for the user and logs `memory.cleared`.
  - `/new`: calls `chat.start_new_conversation()` so previous messages drop out of LLM context while keeping `user_memories`.
- **Fallbacks (`app/bot/handlers/messages.py`)**:
  - Unknown `/commands` trigger `on_unknown_command()`; non-text messages trigger `on_other()`.

### 4. Web Search, SSRF-Safe Fetch & Client Research Pipeline

1. **SSRF-Safe Fetching (`app/security/url_safety.py` + `app/integrations/web_fetch.py`)**:
   - `check_url()` / `validate_url_and_resolve()` validates length (`<= 2000`), rejects whitespace/control chars/backslashes/embedded credentials, enforces `http`/`https` and ports `80`/`443` (`None`), blocks local/internal/cloud-metadata hostnames and suffixes (`.localhost`, `.local`, `.internal`, `.localdomain`, `.home.arpa`), resolves DNS, and verifies every returned IP via `_is_disallowed_ip()` (including unwrapping IPv4-mapped, 6to4, and Teredo IPv6 addresses).
   - `_download()` disables automatic redirects (`follow_redirects=False`), validates every redirect hop with `check_url()` (up to `max_redirects = 3`), allows only `text/html`, `application/xhtml+xml`, and `text/plain`, streams body up to `fetch_max_bytes` (`2,000,000`), and runs `trafilatura.extract()` in a worker thread (`asyncio.to_thread`), truncating readable text to `web_page_max_chars` (`6000`) and extracting up to `200` on-page `http(s)` links.
2. **Public Web Search (`app/integrations/search_provider.py` + `app/tools/web_search.py`)**:
   - Calls Tavily (`https://api.tavily.com/search`) using `SEARCH_API_KEY`, returning up to `search_max_results` (`5`) results, adding normalized URLs to `deps.seen_urls`, and wrapping output with `UNTRUSTED_NOTE`. Both `search_web` and `read_webpage` consume `web_limiter` (`30` calls/hour per user).
3. **Single-Client Research (`app/tools/research_client.py`)**:
   - Resolves the client via `customers_repo.find_customers()`, logs `tool.research_client`, and reserves `web_limiter` slots for planned calls:
     - Fetches the client's saved `website` + up to `3` auto-discovered news/blog/press pages (`NEWS_WORDS`, including Arabic terms) on the same domain.
     - Searches the client's website domain (`client_site_search`), up to `2` social domains (`facebook.com`, `instagram.com`, `time_range="month"`), and `general_web` (`time_range="month"`).
   - Filters out download files (`BAD_EXTENSIONS` such as `.whl`, `.zip`, `.exe`, `.apk`) and broken/gated pages (`FAILED_PAGE_MARKERS` such as `"captcha"`, `"verify you are human"`, `"403 forbidden"`, `"enable javascript"`).
   - Upserts `ClientProfile` (`client_profiles`: short `_about()` summary + top 5 sources + `researched_at`, preserving prior `about`/`sources` if a run finds nothing new).
   - Saves up to `MAX_SAVED = 8` deduplicated `ResearchFinding` rows (skipping URLs whose latest saved summary matches via `research_repo.finding_unchanged()`).
4. **Multi-Client Research (`app/tools/research_clients.py` + `app/jobs/research_job.py`)**:
   - If `<= 3` (`BATCH = 3`) clients with `web_links` are targeted and within `web_limiter`, researches them immediately.
   - If `> 3` clients or `web_limiter` triggers mid-batch, creates a background `Schedule` of kind `research_job` (`_start_background()`) with `pending`, `done`, `no_links`, and `focus` in `params`.
   - `run_research_job()` processes `pending` clients one by one, committing after each client so restarts never duplicate work; if `web_limiter` hits again, it reschedules `run_at` `+20 minutes` (`RETRY_MINUTES`) and sends a summary Telegram message once all clients finish.
5. **Recent Findings & Delivery Tracking (`app/tools/recent_findings.py` + `app/db/repositories/research.py`)**:
   - Reads saved `ResearchFinding` rows within `1..90` days scoped to accessible clients.
   - When `only_new=True`, excludes findings already present in `finding_deliveries` for that user, groups them fairly via `report_text.compact()` (newest first, up to 6 clients / ~12 findings), sets `deps.save_reply_as = "report"`, and marks findings delivered (either immediately or deferred via `deps.pending_delivery` until a scheduled job confirms delivery).

### 5. Client Briefs, Saved Reports & Word (.docx) Export Pipeline

1. **Client Brief (`app/tools/client_brief.py`)**:
   - Resolves named clients (up to `10`) or loads up to `20` accessible clients, fetches details (`contacts`, `interactions`), `ClientProfile`, and 90-day `ResearchFinding` rows, and formats deterministic `Name:` blocks in Python (`format_brief_entry`).
   - Saves the exact brief text into `saved_reports` (`kind="brief"`) and logs `tool.client_brief`.
2. **Model-Authored Word File (`app/tools/reports.py`)**:
   - `build_report()` is used when the user asks for a new `.docx` (`kind` `"brief"` or `"research_report"`, `1..12` sections, `<= 20` sources, `<= 20,000` chars).
   - Verifies client access via `resolve_client()` and validates every `source.url` against `deps.seen_urls` plus `research_repo.finding_urls()`.
3. **Exact Text-to-Word Export (`app/tools/report_to_word.py` + `app/documents/from_text.py`)**:
   - `report_to_word()` converts a previously shown report or brief (`saved_reports.latest_report()`, retaining up to `30` per user) or just-written `text` into `.docx` (`convert_text()`), optionally filtering to a single `client` and re-checking client access before exporting.
   - `parse_report_text()` splits `Name:` headings, paragraphs (max 10 per section block), and bullets (max 15 per section block), continuing overflow into `"(continued)"` sections.
4. **Word Document Builder & Storage (`app/documents/word.py` + `app/documents/storage.py`)**:
   - `make_word_file()` enforces `report_limiter` (`10`/hour), builds the `.docx` via `write_report()` in `asyncio.to_thread` (adding clickable external hyperlinks, stripping XML control chars, applying `w:bidi` / `w:rtl` for Arabic text, and adding `FOOTER_NOTE`), stores the file at `<STORAGE_DIR>/reports/<tenant_id>/<file_id>.docx`, records metadata in `files`, logs `tool.build_report`, and queues an `OutgoingFile` onto `deps.outbox`.

### 6. Scheduled Reports & Background Jobs Pipeline

1. **Schedule Creation & Management (`app/tools/schedules.py` + `app/db/repositories/schedules.py`)**:
   - `create_schedule()` supports `daily_report` (every day at `HH:MM`) and `one_time_report` (`in_minutes` `1..10080` or `HH:MM`).
   - Uses explicit `timezone`, else user's saved `timezone` preference, else `config/schedules.yaml` default (`Africa/Cairo`).
   - Guards against cross-turn hallucinations (`client_named`, `wants_word`), caps active schedules at `10` per user (`MAX_ACTIVE_PER_USER`), deduplicates identical schedules, sets `deps.forced_reply` with an exact code-written confirmation, and returns structured metadata.
   - `list_schedules()` shows active schedules (excluding internal `research_job` rows) and latest `JobRun` status; `stop_schedule()` deactivates a schedule owned by the user.
2. **Pre-Preparation Tick (`:30` every minute — `prepare_upcoming()`)**:
   - Looks `prepare_minutes` (`5` min) ahead for `daily_report` and `one_time_report` schedules, claims a `<period>:prep` row in `job_runs`, runs `build_daily_report()`, and caches the output in `schedule.params["prepared"]` so delivery at the scheduled minute is instant.
3. **Delivery Tick (`:02` every minute — `run_due_schedules()`)**:
   - Marks stale `"running"` `job_runs` (`> 30` min) as failed, evaluates due schedules via `app/jobs/timing.py` (respecting `catchup_minutes = 120` and `not_before`), deactivates missed `one_time_report` schedules, and runs due jobs sequentially.
   - Claims `<period>` atomically via PostgreSQL `INSERT ... ON CONFLICT DO NOTHING` (`uq_run_schedule_period`) so multiple processes can never duplicate a send.
   - Reuses cached `prepared` output or builds the report (`job_attempts = 2`). Inside `build_daily_report()` (`app/jobs/daily_report.py`), refreshes research for up to `daily_report_max_clients` (`3`) clients, runs the `daily-report` agent prompt if new findings exist (or `_plain_report()` written in code if the LLM fails), and logs a neutral user/assistant turn in chat history.
   - `_deliver()` sends either a `.docx` file (`as_word=True` when findings exist) or formatted HTML messages, saves the text in `saved_reports`, marks `finding_deliveries` only *after* successful delivery (`defer_delivery=True`), deactivates `one_time_report` / completed `research_job` schedules, and notifies the owner in Telegram if a job fails.

### 7. Security Controls & Threat Model Status

`docs/threat_model_v1.md` (v1.1) maps threats `T-01` through `T-13` (covering both the active Telegram assistant and planned Phase 2+ AIO integrations like WordPress/MCP, Google Search Console, ClickUp, and Gate A/B approvals):

| Module | Implemented Behavior | Threat Coverage |
|---|---|---|
| `app/security/identity.py` | Frozen `CurrentUser` (`id`, `tenant_id`, `full_name`, `role`, `all_customers`) | `T-04`, `T-11` |
| `app/security/url_safety.py` | Scheme/port allowlist, credential/backslash/control-char checks, hostname/suffix blocklist, DNS IP validation (incl. IPv4-mapped/6to4/Teredo IPv6), redirect-hop re-validation, `normalize_url` | `T-01` (**Done**) |
| `app/security/rate_limit.py` | Thread-safe sliding-window `RateLimiter` (`RateLimitResult` with `allowed`, `remaining`, `retry_after`); global `message_limiter` (10/min), `web_limiter` (30/hr), `report_limiter` (10/hr), plus `join_limiter` (5/min) in `onboarding.py` | `T-07` (**Done**) |
| `app/security/redaction.py` | `redact_text` & recursive `redact_data` masking PEM/SSH private key blocks, credentialed URLs, Auth/Bearer headers, known API keys (`sk-`, `gsk_`, `AIza`, GitHub, Slack, AWS, Telegram, JWT, WP app passwords), sensitive key-value pairs, emails, and phones (preserving numeric token counters & ISO dates) | `T-06` (**Implemented & tested; wiring into logs/audit pending**) |
| `app/security/guards.py` | `UNTRUSTED_NOTE` banner attached to all web search, webpage fetch, and stored finding results | `T-02` |
| `app/agent/runner.py`, `app/tools/named.py`, `app/tools/resolve.py` | `leaks_internals` response filter, `looks_like_tool_call` retry, cross-turn `client_named`/`wants_word` filters, and uniform `NOT_FOUND` response in `resolve_client` | `T-02`, `T-04` |
| `app/security/access.py`, `app/security/audit.py` | *Docstring placeholders* (access scoping currently lives in `app/db/repositories/` and audit writes in `app/db/repositories/audit.py`) | `T-04`, `T-10`, `T-13` |

---

## Tech Stack

Defined in [`pyproject.toml`](pyproject.toml) (Python `>=3.11`, managed via `uv`):

- **Agent & LLM**: `pydantic-ai` (`>=2.78.0`), `pydantic-ai-slim[groq]` (`GroqModel`, `GroqProvider`)
- **Telegram Bot**: `aiogram` (`>=3.34.0`)
- **Database & Migrations**: `sqlalchemy[asyncio]` (`>=2.1.9`), `asyncpg` (`>=0.32.0`), `alembic` (`>=1.20.1`), PostgreSQL 16 (`docker-compose.yml`)
- **Scheduling & Timezones**: `apscheduler` (`>=3.11.3`), `tzdata` (`>=2026.6`)
- **Web Research & Extraction**: `httpx` (`>=0.29.0`), `trafilatura` (`>=2.4.0`), Tavily Search API
- **Documents & Config**: `python-docx` (`>=1.2.0`), `pydantic-settings` (`>=2.16.4`), `pyyaml` (`>=6.0.4`)
- **Dev & QA**: `pytest`, `pytest-asyncio`, `pytest-cov`, `ruff` (line length `100`, target `py311`), `mypy`, `pip-audit`

---

## Repository Structure & File Reference

### `app/` — Application Package

- **Entrypoint, Settings & Limits**
  - `app/__init__.py` — Package docstring noting Telegram-only interface.
  - `app/main.py` — Async entrypoint starting logging, `run_bot(scheduler_factory=...)`, and disposing the DB engine.
  - `app/config.py` — `Settings` (`pydantic-settings`) loading `.env` (cached via `get_settings()`).
  - `app/limits.py` — `Limits` Pydantic model loading `config/limits.yaml` (cached via `get_limits()`).
  - `app/logging_setup.py` — Configures root logger format/level and silences `httpx` to `WARNING`.
- **`app/agent/` — Agent Orchestration**
  - `core.py` — `build_agent(role_name)` (`@lru_cache`), `user_context` (user identity, date, accessible client names, style-only memories), and `skill_list` dynamic instructions.
  - `deps.py` — `OutgoingFile` and `AgentDeps` (`session`, `user`, `role`, `memories`, `seen_urls`, `research_customer_id`, `outbox`, `allow_files`, `defer_delivery`, `pending_delivery`, `user_text`, `client_names`, `forced_reply`, `save_reply_as`, `audit_target()`).
  - `model_provider.py` — `AGENT_SETTINGS`, `EXTRACTOR_SETTINGS`, and `build_model()` returning `GroqModel`.
  - `personas.py` — `RoleConfig`, `load_role()`, and `build_instructions()`.
  - `runner.py` — `handle_message()`, `run_prompt()` (for scheduled jobs), `_run_agent()`, `looks_like_tool_call()`, and `leaks_internals()`.
  - `skills.py` — `Skill`, `get_skill()`, and `skills_prompt()` validating and parsing `skills/*/SKILL.md` YAML frontmatter.
  - `tool_registry.py` — `TOOLS` mapping (15 tools) and `tools_for_role(role)`.
  - `context.py` — *Docstring placeholder* for future token-budget context assembly.
- **`app/bot/` — Telegram Interface**
  - `telegram.py` — `MENU` commands, `build_bot()`, `build_dispatcher()`, `run_bot()` (starts/stops `APScheduler` alongside polling).
  - `files.py` — `send_file()` helper for sending `OutgoingFile` documents from scheduled jobs.
  - `formatting.py` — `to_html()`, `split_text()` (`CHUNK_SIZE = 3500`), `reply_formatted()`, `send_formatted()`.
  - `handlers/common.py` — `NOT_REGISTERED` message and `user_from_message()`.
  - `handlers/onboarding.py` — `/id`, `/start [CODE]`, `/join CODE` with `join_limiter` (`5`/min).
  - `handlers/commands.py` — `/help`, `/memory`, `/forget`, `/new`.
  - `handlers/messages.py` — `on_text()` (per-user `asyncio.Lock`, 12s `SLOW_NOTICE`, typing action, `outbox` upload), `on_unknown_command()`, `on_other()`.
- **`app/db/` — Database Layer**
  - `base.py` — `Base`, `IdMixin` (UUID PK), `TimestampMixin`.
  - `session.py` — Async engine (`pool_pre_ping=True`), `SessionLocal`, `get_session()`.
  - `models/` — 20 ORM models across `tenant.py`, `user.py`, `customer.py`, `research.py`, `report.py`, `file.py`, `chat.py`, `memory.py`, `schedule.py`, `audit.py` (exported in `models/__init__.py`).
  - `repositories/` — `users.py`, `customers.py`, `chat.py`, `memory.py`, `audit.py`, `research.py`, `profiles.py`, `saved_reports.py`, `files.py`, `schedules.py`.
- **`app/documents/` — Document Generation & Storage**
  - `word.py` — `ReportSection`, `ReportSource`, `ReportSpec`, `clean()`, `build_document()`, `write_report()` (with hyperlinks and RTL Arabic support).
  - `from_text.py` — `parse_report_text()` and `headings_of()` converting `Name:` chat reports into `ReportSection` lists.
  - `storage.py` — `storage_root()`, `report_path()`, `display_filename()`.
- **`app/integrations/` — External Web Clients**
  - `search_provider.py` — `SearchError`, `SearchResult`, `search()` against Tavily API.
  - `web_fetch.py` — `FetchError`, `FetchedPage`, `fetch_page()` with SSRF redirect checks, streaming byte cap, `trafilatura` extraction, and link extraction.
- **`app/jobs/` — Scheduler & Background Tasks**
  - `config.py` — `ScheduleConfig` reading `config/schedules.yaml`.
  - `scheduler.py` — `build_scheduler()` registering `tick` (`:02`) and `prepare_tick` (`:30`) cron triggers.
  - `runner.py` — `run_due_schedules()`, `prepare_upcoming()`, `_run_one()`, `_prepare_one()`, `_deliver()`.
  - `daily_report.py` — `build_daily_report()`, `_refresh_research()`, `_plain_report()` fallback.
  - `research_job.py` — `run_research_job()` and `summary_text()` for resumable multi-client research.
  - `timing.py` — `normalize_time()`, `load_timezone()`, `due_period()`, `next_run()`, `once_status()`.
- **`app/memory/` — Memory & Preferences**
  - `preferences.py` — `CATEGORY_HELP`, `PreferenceUpdate`, `_extractor()`, `_parse()`, `extract_preferences()`.
  - `history.py`, `user_memory.py` — *Docstring placeholders* (implemented in `app/db/repositories/chat.py`, `app/db/repositories/memory.py`, and `app/memory/preferences.py`).
- **`app/security/` — Security & Guardrails**
  - `identity.py`, `url_safety.py`, `rate_limit.py`, `redaction.py`, `guards.py`, plus docstring placeholders `access.py` and `audit.py`.
- **`app/tools/` — Agent Tools & Tool Helpers**
  - Tools: `customers.py`, `web_search.py`, `web_reader.py`, `findings.py`, `research_client.py`, `research_clients.py`, `recent_findings.py`, `skills.py`, `reports.py`, `client_brief.py`, `report_to_word.py`, `schedules.py`.
  - Helpers: `named.py` (`client_named`, `wants_word`), `resolve.py` (`resolve_client`), `report_text.py` (`compact`, `format_report`, `shorten`, `plain`, `finding_ids`, `waiting_line`).

### Non-Code Directories & Root Files

- **`config/`**: `limits.yaml`, `memory_policy.yaml`, `schedules.yaml`.
- **`data/`**: `data/README.md`, `data/samples/README.md`, `data/demo/*.csv`, `data/templates/*.csv`.
- **`personas/`**: `personas/README.md`, `base/SOUL.md`, `company/SOUL.md`, `roles/<role>/{role.yaml, SOUL.md}`.
- **`skills/`**: `skills/README.md`, `client-brief/SKILL.md`, `daily-report/SKILL.md`, `market-research/SKILL.md`.
- **`knowledge/`**: `knowledge/README.md`, `knowledge/company/working_rules.md` (placeholder).
- **`templates/`**: `client_brief.md`, `research_report.md` (layout descriptions; `.docx` templates to be added after approval).
- **`migrations/`**: `alembic.ini`, `env.py`, `script.py.mako`, `versions/README.md`, and 5 migration revisions.
- **`docs/`**: `architecture.md`, `threat_model_v1.md` (v1.1).
- **`scripts/`**: 15 operational/dev scripts (`__init__.py` + 14 runnable scripts + `create_user.py` placeholder).
- **`tests/`**: `conftest.py`, `factories.py`, `helpers.py`, `unit/` (14 files), `integration/` (23 files), `security/` (9 files).
- **Root / CI / Infra**: `.env.example`, `docker-compose.yml`, `pyproject.toml`, `uv.lock`, `.github/CODEOWNERS`, `.github/pull_request_template.md`, plus placeholder `Dockerfile`, `Makefile`, `.pre-commit-config.yaml`, `.github/workflows/ci.yml`.

---

## Roles, Personas, Prompt Layering & Skills

### Prompt Layering (`app/agent/personas.py` + `app/agent/core.py`)

System instructions are built in strict order:
1. `personas/base/SOUL.md` — Honesty, zero fabrication, tool-only facts, prompt-injection resistance, language matching, automatic preference confirmation, real tool-calling enforcement, privacy rules for search queries, Egypt default timezone (`Africa/Cairo`), `Name:` report formatting, and scheduling rules.
2. `personas/company/SOUL.md` — Integrity identity, read-only CRM rule, Telegram formatting (no tables or markdown headings; short lines and simple bullets).
3. `personas/roles/<role>/SOUL.md` — Role-specific style and focus.
4. Dynamic `user_context` — User name, role, today's ISO date, accessible `client_names` (so clients named `PHP` or `Laravel` are treated as clients first, not public tech topics), and saved `user_memories` (marked as style-only data).
5. Dynamic `skill_list` — Short descriptions of skills enabled in `role.yaml`.

### Roles (`personas/roles/<role>/role.yaml`)

All four roles currently enable all **15 tools**, all **3 skills** (`market-research`, `client-brief`, `daily-report`), and all **6 memory categories** (`language`, `answer_style`, `report_format`, `work_focus`, `working_hours`, `timezone`):

| Role | `all_customers` | Focus (`SOUL.md`) |
|---|---|---|
| `account_manager` | `false` | Client goals, history, contacts, next meeting prep |
| `campaign_manager` | `false` | Campaign performance, budgets, audiences, numbers-first next actions |
| `general_manager` | `true` | Company-wide overview, risks, and decisions needing attention |
| `admin` | `true` | Precise technical explanations of how the system works |

### Skills (`skills/*/SKILL.md`)

- **`client-brief`**: Builds deterministic client briefs (`client_brief`) across named or all accessible clients, with optional `.docx` export via `report_to_word(which="brief")`.
- **`market-research`**: Researches one client (`research_client`) or several/all clients (`research_clients`), distinguishes own-site vs. general-web results with URLs, and optionally exports `.docx` via `build_report` or `report_to_word`.
- **`daily-report`**: Reports unread findings (`recent_findings(days=7, only_new=True)`), exports `.docx` via `report_to_word(which="report")` when asked, and manages recurring/one-time schedules (`create_schedule`, `list_schedules`, `stop_schedule`).

---

## Agent Tools (15 Registered Tools)

Registered in `app/agent/tool_registry.py`:

| Category | Tool | Purpose |
|---|---|---|
| **CRM** | `find_customer(query)` | Search accessible clients by partial name or exact `external_id` (`""` lists all) |
| | `get_customer(customer_id)` | Fetch client profile, `web_links`, contacts, and up to 10 recent interactions |
| **Web & Findings** | `search_web(query)` | Public Tavily web search (non-client topics; rate-limited by `web_limiter`) |
| | `read_webpage(url)` | SSRF-safe page fetch & `trafilatura` extraction (rate-limited by `web_limiter`) |
| | `save_finding(topic, summary, source_url, ...)` | Save an individual finding whose `source_url` appeared in `deps.seen_urls` |
| | `research_client(client, focus=None)` | Full single-client research (website, news pages, social/web search, `ClientProfile`, `ResearchFinding`) |
| | `research_clients(clients=None, focus=None)` | Research up to 3 clients immediately or launch a background `research_job` for larger batches |
| | `recent_findings(client=None, days=7, only_new=False)` | Read saved findings (filtering out previously delivered ones when `only_new=True`) |
| **Skills** | `load_skill(name)` | Load step-by-step instructions from `skills/<name>/SKILL.md` if permitted by `role.yaml` |
| **Briefs & Word** | `client_brief(clients=None)` | Build deterministic brief from CRM + `ClientProfile` + 90-day findings and save to `saved_reports` |
| | `build_report(kind, clients, title, sections, sources=None)` | Create a new `.docx` (`brief` or `research_report`) with verified source links |
| | `report_to_word(which="last", client=None, text=None)` | Convert a previously shown/saved report or brief (or inline text) to `.docx` |
| **Schedules** | `create_schedule(...)` | Schedule a `daily_report` or `one_time_report` (message or `as_word` `.docx`) |
| | `list_schedules()` | List the user's active schedules and latest `JobRun` status |
| | `stop_schedule(schedule_id)` | Deactivate one of the user's schedules |

---

## Memory & Preference Extraction

On every incoming chat message, `app/agent/runner.py` invokes `extract_preferences()` (`app/memory/preferences.py`) before generating the assistant response:

- Uses a dedicated `pydantic-ai` `Agent` (`EXTRACTOR_SETTINGS`, `temperature=0`, `max_tokens=300`) to detect lasting instructions on how the user wants to work.
- Validates against `role.memory_categories` (`language`, `answer_style`, `report_format`, `work_focus`, `working_hours`, `timezone`) and `limits.memory_value_max_chars` (`200`).
- Keeps up to `3` updates per message, merges additions within the same category, upserts into `user_memories` (`uq_memory_user_category`), logs `memory.saved` in `audit_log`, and records token counts in `usage_log`.
- `config/memory_policy.yaml` forbids storing `passwords`, `one_time_codes`, `national_ids`, and `bank_card_numbers`, defaulting unclear statements to `do_not_save`.
- Users can inspect or clear their saved preferences anytime via `/memory` and `/forget`.

---

## Telegram Interface & Formatting

### Bot Commands (`app/bot/telegram.py`)
- `/start [CODE]` — Greets registered users, explains onboarding to unknown users, or redeems an invite code.
- `/join CODE` — Redeems a single-use invite code (`5` attempts/minute limit per Telegram ID).
- `/id` — Displays the sender's Telegram user ID.
- `/help` — Shows example prompts and command summary.
- `/memory` — Lists saved user preferences.
- `/forget` — Clears all saved preferences for the user.
- `/new` — Starts a new `Conversation` row (clearing LLM history context while keeping preferences).

### Formatting, Delivery & Concurrency
- `app/bot/handlers/messages.py` serializes requests per Telegram ID via `_locks`, shows Telegram's typing status, sends a `SLOW_NOTICE` after `12` seconds if the agent is still running, and uploads any generated `.docx` files from `AgentDeps.outbox`.
- `app/bot/formatting.py` converts Markdown (`**bold**`, `` `code` ``, `#` headings, `-`/`*` bullets) to Telegram HTML and splits messages into `3500`-character chunks along newline boundaries, falling back to plain text on `TelegramBadRequest`.

---

## Database Schema (20 Tables) & Migrations (5 Revisions)

All ORM models are exported from `app/db/models/__init__.py` (plus `alembic_version` in PostgreSQL):

| Group | Table | Purpose & Key Constraints |
|---|---|---|
| **Tenancy & Auth** | `tenants` | Company/tenant records (`name` unique) |
| | `users` | Team members (`tenant_id`, `full_name`, `role` check constraint, `is_active`) |
| | `user_identities` | External IDs mapped to users (`unique(provider, external_id)`, e.g. `"telegram"`) |
| | `invites` | Single-use expiring invite codes (`code` unique, `role` check constraint, `expires_at`, `used_at`) |
| **CRM / Clients** | `customers` | Client accounts (`unique(tenant_id, external_id)`, `name`, `industry`, `status`, `notes`, `web_links` JSONB) |
| | `customer_access` | Per-user client ACL (`unique(user_id, customer_id)`) |
| | `contacts` | Client contacts (`full_name`, `job_title`, `email`, `phone`) |
| | `interactions` | Logged client history (`kind`: `call`, `meeting`, `email`, `note`; `summary`; `occurred_at`) |
| **Chat & Memory** | `conversations` | Chat sessions (`tenant_id`, `user_id`, `last_message_at`) |
| | `messages` | Stored messages (`conversation_id`, `role`: `user`/`assistant`/`tool`, `content`) |
| | `user_memories` | Saved user preferences (`unique(user_id, category)`, `value`, `updated_at`) |
| **Research & Reports** | `research_findings` | Saved web findings (`topic`, `summary`, `source_url`, `source_title`, `fetched_at`) |
| | `finding_deliveries` | Composite PK (`user_id`, `finding_id`) tracking which findings each user already saw |
| | `client_profiles` | Per-client website summary & top sources (`unique(customer_id)`, `about`, `sources` JSONB, `researched_at`) |
| | `saved_reports` | Exact text of shown reports/briefs for Word conversion (`kind`, `title`, `client_names` JSONB, `text`; retains latest 30 per user) |
| | `files` | Metadata for generated `.docx` files (`kind`, `filename`, `storage_path`, `size_bytes`) |
| **Schedules** | `schedules` | Recurring, one-time, and background research jobs (`kind`, `run_time`, `timezone`, `params` JSONB, `is_active`) |
| | `job_runs` | Idempotent job execution log (`unique(schedule_id, period_key)`, `status`, `finished_at`, `error`) |
| **Observability** | `audit_log` | Action audit trail (`tenant_id`, `user_id`, `action`, `target_type`, `target_id`, `details` JSONB) |
| | `usage_log` | LLM token accounting (`tenant_id`, `user_id`, `model_name`, `input_tokens`, `output_tokens`) |

### Alembic Migrations (`migrations/versions/`)
1. `95b12ba920fc_create_core_tables.py` — Creates the initial 17 tables, indexes, and constraints.
2. `541490cb458f_add_admin_and_general_manager_roles.py` — Expands `ck_users_role` and `ck_invites_role` to include `general_manager` and `admin`.
3. `8e489f3a7bed_add_customer_web_links.py` — Adds `customers.web_links` JSONB column.
4. `c4d1f7a2b9e3_add_finding_deliveries.py` — Adds `finding_deliveries` table.
5. `d7a2e9c51b04_add_saved_reports_and_client_profiles.py` — Adds `saved_reports` and `client_profiles` tables.

---

## Configuration & Environment Variables

### `.env` (`app/config.py`, see `.env.example`)

| Variable | Required | Default | Description |
|---|---|---|---|
| `APP_ENV` | No | `dev` | Environment name (`reset_data.py` refuses to run unless `dev`) |
| `LOG_LEVEL` | No | `INFO` | Python logging level |
| `DATABASE_URL` | Yes | — | Async PostgreSQL URL (e.g. `postgresql+asyncpg://integrity:integrity@localhost:5433/integrity`) |
| `STORAGE_DIR` | No | `output` | Directory where generated `.docx` reports are stored (`<STORAGE_DIR>/reports/<tenant_id>/`) |
| `SCHEDULER_ENABLED` | No | `true` | Starts `APScheduler` in `app.main` when `true` |
| `TELEGRAM_BOT_TOKEN` | Yes | — | BotFather token for `aiogram` |
| `MODEL_NAME` | Yes | — | Groq model identifier passed to `GroqModel` |
| `MODEL_API_KEY` | Yes | — | Groq API key passed to `GroqProvider` |
| `SEARCH_API_KEY` | Yes | — | Tavily Search API key (`app/integrations/search_provider.py`) |

### `config/limits.yaml` (`app/limits.py`)

| Setting | `config/limits.yaml` Value | `app/limits.py` Default | Purpose |
|---|---|---|---|
| `messages_per_minute` | `10` | `10` | Sliding-window per-user rate limit in `handle_message()` |
| `max_message_chars` | `4000` | `4000` | Maximum allowed incoming user message length |
| `history_messages` | `4` | `10` | Maximum recent messages loaded into LLM conversation history |
| `conversation_idle_hours` | `12` | `12` | Hours of inactivity before a fresh `Conversation` is started |
| `memory_value_max_chars` | `200` | `200` | Maximum character length per saved preference value |
| `search_max_results` | `5` | `5` | Max results returned per `search_web` call |
| `web_calls_per_hour` | `30` | `30` | Sliding-window per-user rate limit in `web_limiter` |
| `fetch_timeout_seconds` | `10` | `10` | Per-request timeout for `web_fetch.py` |
| `fetch_max_bytes` | `2000000` | `2_000_000` | Maximum downloaded page size (2 MB) |
| `max_redirects` | `3` | `3` | Maximum redirect hops followed by `web_fetch.py` |
| `web_page_max_chars` | `6000` | `6000` | Maximum extracted text returned from a fetched page |
| `finding_summary_max_chars` | `2000` | `2000` | Maximum character length for `save_finding` summaries |
| `reports_per_hour` | `10` | `10` | Sliding-window per-user Word report creation limit (`report_limiter`) |

### `config/schedules.yaml` (`app/jobs/config.py`)

| Setting | Default Value | Purpose |
|---|---|---|
| `timezone` | `Africa/Cairo` | Default user/schedule timezone |
| `daily_report_at` | `"09:00"` | Default daily report time when user omits a time |
| `catchup_minutes` | `120` | Catch-up window for missed `daily_report` / `one_time_report` runs (`360` min hardcoded for `research_job`) |
| `daily_report_max_clients` | `3` | Max clients refreshed per scheduled `build_daily_report` run |
| `job_attempts` | `2` | Retries before falling back / notifying the schedule owner |
| `prepare_minutes` | `5` | Minutes ahead `prepare_upcoming` pre-builds upcoming reports |

---

## Getting Started (Local Development)

1. **Install dependencies** (requires Python `>=3.11` and [`uv`](https://docs.astral.sh/uv/)):
   ```bash
   uv sync
   ```
2. **Configure environment variables**:
   ```bash
   cp .env.example .env
   ```
   Fill in `TELEGRAM_BOT_TOKEN`, `MODEL_NAME`, `MODEL_API_KEY`, and `SEARCH_API_KEY` (PostgreSQL port in `docker-compose.yml` and `.env.example` is `5433`).
3. **Start PostgreSQL 16**:
   ```bash
   docker compose up -d
   ```
4. **Run database migrations**:
   ```bash
   uv run alembic upgrade head
   ```
5. **Verify connection & tables**:
   ```bash
   uv run python -m scripts.check_db
   uv run python -m scripts.list_tables
   ```
6. **Load demo data and verify access control**:
   ```bash
   uv run python -m scripts.seed_demo_data
   uv run python -m scripts.check_access
   ```
7. **Run the agent in terminal or via Telegram**:
   ```bash
   # Terminal chat (defaults to Sara: 900000001)
   uv run python -m scripts.chat_in_terminal

   # Start the Telegram bot (and APScheduler when SCHEDULER_ENABLED=true)
   uv run python -m app.main
   ```

---

## Operations & Management Scripts

Run any script from the project root using `uv run python -m scripts.<module>`:

| Script | Usage | What It Does |
|---|---|---|
| `check_db.py` | `uv run python -m scripts.check_db` | Runs `SELECT version()` to confirm PostgreSQL connectivity |
| `list_tables.py` | `uv run python -m scripts.list_tables` | Lists all `public` schema tables (note: its footer string still says "expected 18", while current schema has 20 app tables + `alembic_version`) |
| `seed_demo_data.py` | `uv run python -m scripts.seed_demo_data [DATA_DIR]` | Idempotently seeds `Demo Media Co` users, customers (including `web_links`), access mappings, contacts, and interactions (defaults to `data/demo`) |
| `check_access.py` | `uv run python -m scripts.check_access` | Asserts client visibility for Sara, Omar, Lina, direct UUID bypass failure, and unknown Telegram ID handling |
| `create_invite.py` | `uv run python -m scripts.create_invite <role> [--hours 24]` | Generates a single-use expiring invite code for the first tenant |
| `grant_access.py` | `uv run python -m scripts.grant_access <telegram_id> <client_id> [...]` | Grants `CustomerAccess` by client `external_id` (e.g. `C001`) |
| `manage_access.py` | `uv run python -m scripts.manage_access {list \| revoke-unused \| deactivate <telegram_id>}` | Lists invites/users, deletes unused invites, or deactivates a user (`is_active=False`) |
| `chat_in_terminal.py` | `uv run python -m scripts.chat_in_terminal [telegram_id]` | Interactive CLI chat invoking `handle_message()` directly (defaults to `900000001`) |
| `show_chat_state.py` | `uv run python -m scripts.show_chat_state [telegram_id]` | Prints saved memories, last 6 messages, total input/output tokens, and audit action counts |
| `clear_chat.py` | `uv run python -m scripts.clear_chat [telegram_id]` | Deletes conversations and messages for a user |
| `clear_memories.py` | `uv run python -m scripts.clear_memories [telegram_id]` | Deletes saved `user_memories` for a user |
| `reset_data.py` | `uv run python -m scripts.reset_data [--scope test\|all\|chat] [--yes]` | Truncates agent-generated tables (`test`, default), chat/audit tables (`chat`), or all 20 tables (`all`); blocked unless `APP_ENV=dev` |
| `test_extractor.py` | `uv run python -m scripts.test_extractor` | Runs 4 sample prompts through `extract_preferences()` with a 12s pause between calls |
| `try_web.py` | `uv run python -m scripts.try_web {search \| fetch} <value>` | Manually tests Tavily search or SSRF-safe `fetch_page()` from CLI |
| `create_user.py` | — | *Docstring placeholder* (superseded by `create_invite.py` + Telegram `/join`) |

---

## Demo Dataset

Loaded from `data/demo/` under tenant **`Demo Media Co`**:

- **Users (`users.csv`)**:
  - `abu_hussein` (`Abu Hussein`) — `admin`, Telegram ID `9209586585` (`all_customers: true`)
  - `sara` (`Sara Demo`) — `account_manager`, Telegram ID `900000001` (sees `C001`, `C002`, `C005`)
  - `omar` (`Omar Demo`) — `campaign_manager`, Telegram ID `900000002` (sees `C002`, `C003`)
  - `lina` (`Lina Demo`) — `account_manager`, Telegram ID `900000003` (assigned 0 clients—used to verify access denial)
- **Clients (`customers.csv`)**:
  - `C001` — **Nile Foods** (`Food and beverage`, `active`)
  - `C002` — **Delta Motors** (`Automotive`, `active`)
  - `C003` — **Cairo Fitness** (`Health and fitness`, `active`)
  - `C004` — **Red Sea Travel** (`Travel`, `paused`)
  - `C005` — **Python Test Client** (`Software`, `active`, `https://www.python.org`)
  - `C006` — **PHP** (`Software`, `active`, `https://www.php.net`)
  - `C007` — **Laravel** (`Software`, `active`, `https://laravel.com`)
- **Contacts (`contacts.csv`) & Interactions (`interactions.csv`)**: 4 client contacts and 7 historical interactions (`meeting`, `call`, `email`, `note`).

---

## Testing & Code Quality

The test suite under `tests/` contains **46 test modules** across three layers (configured in [`pyproject.toml`](pyproject.toml) with `asyncio_mode = "auto"`):

- **`tests/unit/` (14 modules)**: `test_agent_core.py`, `test_bot_files.py`, `test_config_and_logging.py`, `test_formatting.py`, `test_from_text.py`, `test_personas.py`, `test_preferences.py`, `test_rate_limit.py`, `test_schedule_timing.py`, `test_search_provider.py`, `test_skills.py`, `test_storage.py`, `test_web_fetch.py`, `test_word_builder.py`.
- **`tests/integration/` (23 modules)**: `test_bot.py`, `test_brief_flow.py`, `test_message_flow.py`, `test_migrations.py`, `test_multi_client.py`, `test_new_updates.py`, `test_prepared_reports.py`, `test_repo_chat_memory_audit.py`, `test_repo_customers.py`, `test_repo_research.py`, `test_repo_users.py`, `test_report_fixes.py`, `test_report_flow.py`, `test_research_flow.py`, `test_resolve_client.py`, `test_saved_reports_and_brief.py`, `test_scheduled_report.py`, `test_scheduled_word_and_research_job.py`, `test_schedules.py`, `test_slow_answer_and_history.py`, `test_tool_build_report.py`, `test_tools_customers_skills.py`, `test_tools_web_and_findings.py`.
- **`tests/security/` (9 modules)**: `test_client_isolation.py`, `test_invites.py`, `test_memory_isolation.py`, `test_permissions.py`, `test_prompt_injection.py`, `test_rate_limit.py`, `test_redaction.py`, `test_tenant_isolation.py`, `test_url_safety.py`.

```bash
# Start PostgreSQL first (tests/conftest.py targets localhost:5433/integrity_test by default,
# or skips DB-dependent tests if Postgres is unreachable)
docker compose up -d

# Run tests (use --import-mode=importlib or run suites separately if pytest reports
# a module-name collision between tests/unit/test_rate_limit.py and tests/security/test_rate_limit.py)
uv run pytest --import-mode=importlib

# Lint, type check, and dependency audit
uv run ruff check .
uv run mypy app scripts
uv run pip-audit
```
