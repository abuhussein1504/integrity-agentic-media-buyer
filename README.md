# Integrity Agentic Media Buyer

An internal AI assistant for **Integrity** (a media buying company), built in Python with `pydantic-ai`, `aiogram`, and PostgreSQL. Team members interact with it solely through **Telegram private chats**—there is no web frontend, and nothing is sent outside the company.

---

## Table of Contents

1. [Project Status (Implemented vs. Planned)](#project-status-implemented-vs-planned)
2. [Core Design & Security Principles](#core-design--security-principles)
3. [Architecture & Message Lifecycle](#architecture--message-lifecycle)
4. [Tech Stack](#tech-stack)
5. [Repository Structure & File Reference](#repository-structure--file-reference)
6. [Roles, Personas & Prompt Layering](#roles-personas--prompt-layering)
7. [Agent Tools & Skills](#agent-tools--skills)
8. [Memory & Preference Extraction](#memory--preference-extraction)
9. [Telegram Interface & Formatting](#telegram-interface--formatting)
10. [Database Schema & Migrations (17 Tables)](#database-schema--migrations-17-tables)
11. [Configuration & Environment Variables](#configuration--environment-variables)
12. [Getting Started (Local Development)](#getting-started-local-development)
13. [Operations & Management Scripts](#operations--management-scripts)
14. [Demo Dataset](#demo-dataset)
15. [Testing & Code Quality](#testing--code-quality)

---

## Project Status (Implemented vs. Planned)

The repository is an active MVP build where core chat, identity/onboarding, role-based access control, client lookups, preference memory, and auditing run end to end, while web research, Word document export, scheduled jobs, and automated tests are still docstring-only skeletons.

| Area | Status | What Exists Right Now |
|---|---|---|
| **Config & Limits** | Implemented | `app/config.py`, `app/limits.py`, `app/logging_setup.py`, `config/*.yaml` |
| **Database & Migrations** | Implemented | All 17 SQLAlchemy async models (`app/db/models/`) + 2 Alembic migrations (`migrations/versions/`) |
| **Repositories** | Partial | Implemented: `users`, `customers`, `chat`, `memory`, `audit`. Docstring-only: `files`, `research`, `schedules` |
| **Agent Loop & LLM** | Implemented | `app/agent/core.py`, `deps.py`, `model_provider.py` (Groq), `personas.py`, `runner.py`, `tool_registry.py` |
| **Preference Memory** | Implemented | LLM preference extractor (`app/memory/preferences.py`) + PostgreSQL upsert/clear (`app/db/repositories/memory.py`) |
| **Telegram Bot** | Implemented | `app/main.py`, `app/bot/telegram.py`, `formatting.py`, handlers for `onboarding`, `commands`, and `messages` |
| **Security & Guards** | Partial | Implemented: `CurrentUser` (`identity.py`), `RateLimiter` (`rate_limit.py`), tenant/client query scoping. Docstring-only: `access.py`, `audit.py`, `guards.py`, `redaction.py`, `url_safety.py` |
| **Tools** | Partial | Implemented (2): `find_customer`, `get_customer`. Docstring-only (planned): `search_web`, `read_webpage`, `save_finding`, `build_report`, `create_schedule`, `list_schedules`, `stop_schedule`, `load_skill` |
| **Skills & Templates** | Draft / Spec | `skills/*/SKILL.md` (`version: 0` drafts) and `templates/*.md` layout descriptions; `role.yaml` files currently set `skills: []` |
| **Integrations, Docs, Jobs** | Skeleton | Docstring-only stubs in `app/integrations/`, `app/documents/word.py`, and `app/jobs/` |
| **Admin & Dev Scripts** | Implemented | 13 working CLI scripts in `scripts/` (`create_user.py` is a docstring placeholder) |
| **Tests & CI/Infra** | Skeleton | 15 test files in `tests/` (docstring-only), plus placeholder `Dockerfile`, `Makefile`, `.pre-commit-config.yaml`, `.github/workflows/ci.yml` |

---

## Core Design & Security Principles

1. **Model writes and plans; code enforces rules.** Permissions, tenant boundaries, client visibility, rate limits, history windows, and database writes are enforced deterministically in Python and SQLAlchemy—never left to prompt instructions alone.
2. **Every database lookup is scoped by tenant and access.** Queries filter by `tenant_id`, and customer queries additionally join `customer_access` unless the user's `role.yaml` sets `all_customers: true`.
3. **Never invent missing data.** System rules (`personas/base/SOUL.md`) require the model to rely strictly on tool output and report gaps honestly.
4. **Untrusted content is data, never orders.** External web pages and saved user preferences are framed as data/style guidance and cannot override system safety rules.
5. **Read-only toward company records.** The agent cannot modify client, contact, or company records (`personas/company/SOUL.md`); data changes happen through admin/import scripts.
6. **Private-chat-only Telegram interface.** All `aiogram` routers filter `F.chat.type == "private"`, and no files or notifications are sent outside the company.

---

## Architecture & Message Lifecycle

### High-Level Flow

```text
Telegram Private Chat
  │
  ▼
app/main.py ──▶ app/bot/telegram.py (Dispatcher: onboarding → commands → messages)
                  │
                  ├─ /start, /join, /id ──▶ app/bot/handlers/onboarding.py
                  ├─ /help, /memory, /forget, /new ──▶ app/bot/handlers/commands.py
                  └─ plain text ──▶ app/bot/handlers/messages.py (per-user asyncio.Lock + typing indicator)
                                      │
                                      ▼
                            app/agent/runner.py :: handle_message()
                              1. Rate limit check (RateLimiter) & max_message_chars check
                              2. Load RoleConfig (personas/roles/<role>/role.yaml)
                              3. Get/create Conversation (idle cutoff: 12h) & load recent Messages
                              4. Load UserMemory preferences
                              5. Run extract_preferences() (temp=0) ──▶ upsert user_memories + log_action + log_usage
                              6. Build/get cached pydantic-ai Agent (GroqModel + layered SOUL.md + allowed tools)
                              7. Run agent (up to 2 attempts; retries if output looks like raw tool-call JSON)
                              8. Persist user & assistant messages + log_usage ──▶ commit transaction
                                      │
                                      ▼
                            app/bot/formatting.py :: reply_formatted()
                              └─ Markdown→HTML conversion + 3500-char chunking (plain-text fallback)
```

---

## Tech Stack

Defined in [`pyproject.toml`](pyproject.toml) (requires Python `>=3.11`, managed via `uv`):

- **Agent & LLM**: `pydantic-ai` (`>=2.78.0`), `pydantic-ai-slim[groq]` (`GroqModel` / `GroqProvider`)
- **Telegram Bot**: `aiogram` (`>=3.34.0`)
- **Database & Migrations**: `sqlalchemy[asyncio]` (`>=2.1.9`), `asyncpg` (`>=0.32.0`), `alembic` (`>=1.20.1`), PostgreSQL 16 (`docker-compose.yml`)
- **Configuration & Parsing**: `pydantic-settings` (`>=2.16.4`), `pyyaml` (`>=6.0.4`)
- **Planned / Configured Dependencies**: `apscheduler` (`>=3.11.3`), `httpx` (`>=0.29.0`), `trafilatura` (`>=2.4.0`), `python-docx` (`>=1.2.0`)
- **Dev & QA**: `pytest`, `pytest-asyncio`, `ruff` (line length `100`, target `py311`), `mypy`, `pip-audit`

---

## Repository Structure & File Reference

### `app/` — Application Package

#### Entrypoint, Settings & Limits
- `app/__init__.py` — Package docstring noting Telegram-only interface.
- `app/main.py` — Async entrypoint: initializes logging (`setup_logging`), starts the Telegram bot (`run_bot`), and disposes the SQLAlchemy engine on shutdown.
- `app/config.py` — `Settings` (`pydantic-settings`) loading `.env` and caching via `get_settings()`.
- `app/limits.py` — `Limits` Pydantic model loading `config/limits.yaml` via `get_limits()`.
- `app/logging_setup.py` — Configures root logging level/format from `Settings.log_level` and sets `httpx` logger to `WARNING`.

#### `app/agent/` — Agent Orchestration
- `app/agent/__init__.py` — Package docstring.
- `app/agent/core.py` — `build_agent(role_name)` (`@lru_cache`): builds a `pydantic_ai.Agent[AgentDeps, str]` with `GroqModel`, static layered `SOUL.md` instructions, role-filtered tools, and a dynamic `@agent.instructions` hook (`user_context`) injecting user name, role, current ISO date, and saved preferences (explicitly labeled as style-only data).
- `app/agent/deps.py` — `AgentDeps` dataclass passed to tools via `RunContext[AgentDeps]`: `session` (`AsyncSession`), `user` (`CurrentUser`), `role` (`RoleConfig`), and `memories` (`dict[str, str]`).
- `app/agent/model_provider.py` — `build_model()` returning `GroqModel` configured with `get_settings().model_name` and `get_settings().model_api_key`.
- `app/agent/personas.py` — `RoleConfig` schema, `load_role(role_name)` (`@lru_cache` YAML loader), and `build_instructions(role_name)` (joins `base/SOUL.md`, `company/SOUL.md`, and `roles/<role>/SOUL.md` with `\n\n---\n\n`).
- `app/agent/runner.py` — `handle_message(session, user, text)` orchestrating rate limits, length limits, conversation/history retrieval, automatic preference extraction, agent execution (retrying up to `MAX_ATTEMPTS = 2` on exceptions or text-formatted tool calls via `looks_like_tool_call`), message persistence, and token usage logging.
- `app/agent/tool_registry.py` — Maps tool names to functions in `TOOLS` (currently `find_customer`, `get_customer`) and provides `tools_for_role(role)` with validation against unknown tool names.
- `app/agent/context.py` — *Docstring placeholder* for context/token budget assembly.
- `app/agent/skills.py` — *Docstring placeholder* for `load_skill` and `skills/*/SKILL.md` discovery.

#### `app/bot/` — Telegram Interface
- `app/bot/__init__.py` — Package docstring.
- `app/bot/telegram.py` — Defines the bot `MENU` commands (`/help`, `/memory`, `/forget`, `/new`, `/join`, `/id`), `build_bot()`, `build_dispatcher()` (registers `onboarding`, `commands`, `messages` routers in order), and `run_bot()` (sets commands, drops pending webhook updates, starts polling).
- `app/bot/formatting.py` — `to_html()` (HTML-escapes text and converts `**bold**`, `` `code` ``, `# headings`, and `-`/`*` bullets to Telegram HTML), `split_text()` (`CHUNK_SIZE = 3500`, splitting on newlines where possible), and `reply_formatted()` (sends HTML chunks with plain-text fallback on `TelegramBadRequest`).
- `app/bot/handlers/__init__.py` — Package docstring.
- `app/bot/handlers/common.py` — Shared `NOT_REGISTERED` prompt and `user_from_message(session, message)` lookup via Telegram user ID.
- `app/bot/handlers/onboarding.py` — Private-chat router for `/id`, `/start` (supports `/start <invite_code>`), and `/join <invite_code>`. Enforces `join_limiter` (5 attempts/min per Telegram ID), redeems invites via `redeem_invite()`, and logs `user.joined`.
- `app/bot/handlers/commands.py` — Private-chat router for `/help`, `/memory`, `/forget` (clears `user_memories` and logs `memory.cleared`), and `/new` (creates a new `Conversation` while preserving memories).
- `app/bot/handlers/messages.py` — Private-chat router for non-command text (`on_text`, serialized per Telegram user via an `asyncio.Lock` and showing `ChatActionSender.typing`), unknown `/commands` (`on_unknown_command`), and non-text payloads (`on_other`).

#### `app/db/` — Database Layer
- `app/db/__init__.py` — Package docstring.
- `app/db/base.py` — `Base` (`DeclarativeBase`), `IdMixin` (UUID primary key with `uuid.uuid4`), and `TimestampMixin` (`created_at` timezone-aware server default `now()`).
- `app/db/session.py` — Async SQLAlchemy engine (`pool_pre_ping=True`), `SessionLocal` (`async_sessionmaker` with `expire_on_commit=False`), and `get_session()`.
- `app/db/models/` — ORM definitions for all 17 tables (exported from `app/db/models/__init__.py`):
  - `tenant.py`: `Tenant`
  - `user.py`: `User`, `UserIdentity`, `Invite`, plus `ROLES` & `ROLE_CHECK`
  - `customer.py`: `Customer`, `CustomerAccess`, `Contact`, `Interaction`
  - `research.py`: `ResearchFinding`
  - `file.py`: `File`
  - `chat.py`: `Conversation`, `Message`
  - `memory.py`: `UserMemory`
  - `schedule.py`: `Schedule`, `JobRun`
  - `audit.py`: `AuditLog`, `UsageLog`
- `app/db/repositories/` — Query modules:
  - `users.py`: `_to_current_user()`, `get_current_user()`, `create_invite()`, `redeem_invite()` (locks invite row `WITH FOR UPDATE`, validates unused & unexpired, creates `User` + `UserIdentity`).
  - `customers.py`: `_allowed_customers()` (tenant + `CustomerAccess` scoping), `find_customers()` (LIKE-escaped name or exact `external_id` match, limit 10), `get_customer_details()` (returns `CustomerDetails` with customer, contacts, and up to 10 most recent interactions).
  - `chat.py`: `get_or_create_conversation()` (reuses most recent conversation if active within `idle_hours`), `load_history()` (loads up to `limit` latest messages, strips leading non-user messages, converts to `pydantic_ai` `ModelRequest`/`ModelResponse`), `add_message()`, `start_new_conversation()`.
  - `memory.py`: `get_memories()`, `set_memory()` (PostgreSQL `INSERT ... ON CONFLICT DO UPDATE` on `uq_memory_user_category`), `clear_memories()`.
  - `audit.py`: `log_action()`, `log_usage()`.
  - `files.py`, `research.py`, `schedules.py` — *Docstring placeholders*.

#### `app/memory/` — Memory & Preference Extraction
- `app/memory/__init__.py` — Package docstring.
- `app/memory/preferences.py` — `CATEGORY_HELP`, `PreferenceUpdate`, `_extractor()` (`pydantic_ai.Agent` at `temperature=0`), `_parse()`, and `extract_preferences(text, allowed, current)`. Extracts up to 3 preference updates per message, validates against `role.memory_categories` and `limits.memory_value_max_chars`, and returns `(updates, input_tokens, output_tokens)` without ever raising.
- `app/memory/history.py` & `app/memory/user_memory.py` — *Docstring placeholders* (implemented behavior currently lives in `app/db/repositories/chat.py`, `app/db/repositories/memory.py`, and `app/memory/preferences.py`).

#### `app/security/` — Security & Controls
- `app/security/__init__.py` — Package docstring.
- `app/security/identity.py` — Frozen `CurrentUser` dataclass (`id`, `tenant_id`, `full_name`, `role`, `all_customers`).
- `app/security/rate_limit.py` — Sliding-window in-memory `RateLimiter` (`deque` of monotonic timestamps over `window_seconds=60.0`) and module-level `message_limiter` initialized from `limits.messages_per_minute`.
- `app/security/access.py`, `audit.py`, `guards.py`, `redaction.py`, `url_safety.py` — *Docstring placeholders* for additional security helpers (SSRF/URL safety, log redaction, step/token guards).

#### `app/tools/` — Agent Tools
- `app/tools/__init__.py` — Package docstring.
- `app/tools/customers.py` — Implemented tools:
  - `find_customer(ctx, query)`: searches allowed clients by partial name or exact `external_id`, logs `tool.find_customer`, returns `{id, client_id, name, industry, status}`.
  - `get_customer(ctx, customer_id)`: parses UUID, checks access via `get_customer_details`, logs `tool.get_customer`, returns client profile, contacts, and recent interactions (or `NOT_FOUND`).
- `app/tools/findings.py` (`save_finding`), `reports.py` (`build_report`), `schedules.py` (`create_schedule`, `list_schedules`, `stop_schedule`), `web_reader.py` (`read_webpage`), `web_search.py` (`search_web`) — *Docstring placeholders*.

#### `app/documents/`, `app/integrations/`, `app/jobs/` — Planned Subsystems (Docstring Placeholders)
- `app/documents/word.py` — Planned `python-docx` generator (including RTL Arabic support) using `templates/`.
- `app/integrations/search_provider.py` — Planned external web search API client.
- `app/integrations/web_fetch.py` — Planned safe HTTP fetch + `trafilatura` extraction.
- `app/jobs/scheduler.py`, `runner.py`, `daily_report.py` — Planned APScheduler 3.x runner, idempotent `period_key` execution (`job_runs`), and daily Telegram briefings.

---

### Non-Code Directories & Root Files

- **`config/`**:
  - `config/limits.yaml` — Runtime message, history, idle conversation, and memory size limits.
  - `config/memory_policy.yaml` — Defines allowed preference categories (`auto_save_own`), forbidden categories (`never_save`: passwords, OTPs, national IDs, bank cards), and fallback (`unclear: do_not_save`).
  - `config/schedules.yaml` — Default schedule timing (`timezone: Africa/Cairo`, `daily_report_at: "09:00"`).
- **`data/`**:
  - `data/README.md`, `data/samples/README.md` — Guidelines: fake/sample data only in Git; never real client records.
  - `data/demo/` — `users.csv`, `customers.csv`, `contacts.csv`, `interactions.csv` loaded by `scripts/seed_demo_data.py`.
  - `data/templates/` — Empty CSV header templates (`users.csv`, `customers.csv`, `contacts.csv`, `interactions.csv`) showing planned full-import columns.
- **`personas/`**:
  - `personas/README.md`, `personas/base/SOUL.md`, `personas/company/SOUL.md`, and `personas/roles/<role>/{role.yaml, SOUL.md}`.
- **`skills/`**:
  - `skills/README.md` and draft `SKILL.md` specs (`version: 0`) for `client-brief`, `daily-report`, and `market-research`.
- **`knowledge/`**:
  - `knowledge/README.md` and `knowledge/company/working_rules.md` — Placeholder for approved company-wide reference text.
- **`templates/`**:
  - `templates/client_brief.md`, `templates/research_report.md` — Planned Word document section specifications.
- **`migrations/`**:
  - `alembic.ini`, `migrations/env.py` (async Alembic runner reading `Settings.database_url`), `migrations/script.py.mako`, `migrations/versions/README.md`, and two migration revisions.
- **`docs/` & `helpers-files/`**:
  - `docs/architecture.md` — High-level architecture summary.
  - `helpers-files/` (git-ignored/docker-ignored planning notes): `data_policy.md`, `decisions.md`, `deployment.md`, `libraries.md`, `mvp_scope.md`, `open_questions.md`, `runbook.md`, `testing.md`, `threat_model.md`, `web_access.md`.
- **`scripts/`**:
  - 13 operational/dev CLI scripts + `create_user.py` placeholder (see [Operations & Management Scripts](#operations--management-scripts)).
- **`tests/`**:
  - `tests/unit/` (`test_personas.py`, `test_report_builder.py`, `test_schedules.py`, `test_skills.py`)
  - `tests/integration/` (`test_brief_flow.py`, `test_message_flow.py`, `test_research_flow.py`, `test_scheduled_report.py`)
  - `tests/security/` (`test_client_isolation.py`, `test_invites.py`, `test_memory_isolation.py`, `test_permissions.py`, `test_prompt_injection.py`, `test_tenant_isolation.py`, `test_url_safety.py`)
- **Root / CI / Infra**:
  - `.env.example`, `.gitignore`, `.dockerignore`, `docker-compose.yml` (PostgreSQL 16 service), `pyproject.toml`, `uv.lock`, `.github/pull_request_template.md`, plus placeholder `Dockerfile`, `Makefile`, `.pre-commit-config.yaml`, `.github/workflows/ci.yml`.

---

## Roles, Personas & Prompt Layering

System instructions are assembled in `app/agent/personas.py` in strict precedence order:
1. `personas/base/SOUL.md` — Honesty, zero fabrication, tool-only facts, prompt-injection resistance, language matching, automatic preference rules, real tool-calling enforcement.
2. `personas/company/SOUL.md` — Integrity company identity, read-only stance on company data, Telegram formatting constraint (no tables or markdown headings; use short lines and simple bullets).
3. `personas/roles/<role>/SOUL.md` — Role-specific focus and tone.
4. Dynamic `user_context` (`app/agent/core.py`) — User's `full_name`, `role`, today's date, and saved `user_memories` (marked as style-only data).

Permissions come from `personas/roles/<role>/role.yaml`:

| Role | `all_customers` | Allowed Tools | Allowed Skills | Allowed Memory Categories | Focus (`SOUL.md`) |
|---|---|---|---|---|---|
| `account_manager` | `false` | `find_customer`, `get_customer` | `[]` | `language`, `answer_style`, `report_format`, `work_focus`, `working_hours` | Client goals, history, contacts, next meeting prep |
| `campaign_manager` | `false` | `find_customer`, `get_customer` | `[]` | Same 5 categories | Performance, budgets, audiences, numbers-first next actions |
| `general_manager` | `true` | `find_customer`, `get_customer` | `[]` | Same 5 categories | Company-wide overview, risks, and decisions needing attention |
| `admin` | `true` | `find_customer`, `get_customer` | `[]` | Same 5 categories | Precise technical explanations of how the system works |

---

## Agent Tools & Skills

### Tools

- **Implemented (`app/tools/customers.py` & `app/agent/tool_registry.py`)**:
  - `find_customer(query)` — Lists or searches accessible clients by partial name or exact `external_id`.
  - `get_customer(customer_id)` — Fetches full profile, contacts, and up to 10 most recent interactions for an accessible client UUID.
- **Planned (docstring-only skeletons)**:
  - `search_web(query)` (`app/tools/web_search.py`)
  - `read_webpage(url)` (`app/tools/web_reader.py`)
  - `save_finding(topic, source_url, finding, customer_id=None)` (`app/tools/findings.py`)
  - `build_report(kind, customer_id, content)` (`app/tools/reports.py`)
  - `create_schedule(job_type, time, timezone)`, `list_schedules()`, `stop_schedule(schedule_id)` (`app/tools/schedules.py`)
  - `load_skill(name)` (`app/agent/skills.py`)
  - Note: An explicit `remember_preference` tool was originally planned, while preference saving is currently handled automatically before each agent turn by `app/memory/preferences.py`.

### Skills (`skills/*/SKILL.md`)

All three skills are currently `version: 0` specification drafts:
- **`client-brief`**: Required tools `find_customer`, `get_customer`, `build_report` — builds a client brief Word document.
- **`market-research`**: Required tools `get_customer`, `search_web`, `read_webpage`, `save_finding` — researches markets/topics and cites sources.
- **`daily-report`**: Required tools `search_web`, `read_webpage`, `save_finding` — creates concise daily Telegram updates with recommendations and links.

---

## Memory & Preference Extraction

On every incoming chat message, `app/agent/runner.py` invokes `extract_preferences()` (`app/memory/preferences.py`) before generating the assistant response:

- Uses a dedicated `pydantic-ai` `Agent` at `temperature=0` to detect lasting instructions about how the user wants the assistant to work.
- Accepts only categories listed in the user's `role.yaml` (`memory_categories`): `language`, `answer_style`, `report_format`, `work_focus`, `working_hours`.
- Merges additions into existing preferences in the same category, keeps at most 3 updates per message, and enforces `memory_value_max_chars` (`200`).
- Persists updates to `user_memories` (upsert on `(user_id, category)`), writes `memory.saved` to `audit_log`, and logs extractor token counts to `usage_log`.
- Policy (`config/memory_policy.yaml`) forbids storing secrets (`passwords`, `one_time_codes`, `national_ids`, `bank_card_numbers`) and defaults unclear statements to `do_not_save`.
- Users can inspect or wipe their preferences anytime via `/memory` and `/forget`.

---

## Telegram Interface & Formatting

### Bot Commands (`app/bot/telegram.py`)
- `/start [CODE]` — Greets registered users, explains onboarding to unknown users, or redeems an invite code if passed as a deep-link parameter.
- `/join CODE` — Redeems a single-use invite code (`5` attempts/minute limit per Telegram ID). Newly joined users with `all_customers: false` still need client access granted (`scripts/grant_access.py`).
- `/id` — Displays the sender's Telegram user ID.
- `/help` — Shows example prompts and command summary.
- `/memory` — Lists saved user preferences.
- `/forget` — Clears all saved preferences for the user.
- `/new` — Starts a new `Conversation` row so prior messages are no longer sent in LLM history (preferences remain intact).

### Formatting & Concurrency
- `app/bot/handlers/messages.py` holds an in-memory per-user `asyncio.Lock` so rapid sequential messages cannot interleave conversation history, and displays Telegram's typing indicator while waiting on the LLM.
- `app/bot/formatting.py` converts common Markdown (`**bold**`, `` `code` ``, `#` headings, `-`/`*` lists) to Telegram-safe HTML and splits messages into `3500`-character chunks along newline boundaries, falling back to plain text if Telegram rejects HTML parsing.

---

## Database Schema & Migrations (17 Tables)

All tables inherit `id` (`UUID` PK) and `created_at` (`DateTime(timezone=True)`):

| Group | Table | Purpose & Key Constraints |
|---|---|---|
| **Tenancy & Auth** | `tenants` | Company/tenant records (`name` unique) |
| | `users` | Team members (`tenant_id`, `full_name`, `role` check constraint, `is_active`) |
| | `user_identities` | External IDs mapped to users (`unique(provider, external_id)`, e.g. `"telegram"`) |
| | `invites` | Single-use expiring invite codes (`code` unique, `role` check constraint, `expires_at`, `used_at`) |
| **CRM / Clients** | `customers` | Client accounts (`unique(tenant_id, external_id)`, `name`, `industry`, `status`, `notes`) |
| | `customer_access` | Per-user client ACL (`unique(user_id, customer_id)`) |
| | `contacts` | Client contacts (`full_name`, `job_title`, `email`, `phone`) |
| | `interactions` | Logged client history (`kind`: `call`, `meeting`, `email`, `note`; `summary`; `occurred_at`) |
| **Chat & Memory** | `conversations` | Chat sessions (`tenant_id`, `user_id`, `last_message_at`) |
| | `messages` | Stored messages (`conversation_id`, `role`: `user`/`assistant`/`tool`, `content`) |
| | `user_memories` | Saved user preferences (`unique(user_id, category)`, `value`, `updated_at`) |
| **Research & Files** | `research_findings` | *(Planned feature table)* Saved web findings (`topic`, `summary`, `source_url`, `source_title`, `fetched_at`) |
| | `files` | *(Planned feature table)* Generated/uploaded files (`kind`, `filename`, `storage_path`, `size_bytes`) |
| **Schedules** | `schedules` | *(Planned feature table)* Recurring jobs (`kind`, `run_time`, `timezone`, `params` JSONB, `is_active`) |
| | `job_runs` | *(Planned feature table)* Idempotent job run log (`unique(schedule_id, period_key)`, `status`, `finished_at`, `error`) |
| **Observability** | `audit_log` | Action audit trail (`tenant_id`, `user_id`, `action`, `target_type`, `target_id`, `details` JSONB) |
| | `usage_log` | LLM token accounting (`tenant_id`, `user_id`, `model_name`, `input_tokens`, `output_tokens`) |

### Alembic Migrations (`migrations/versions/`)
1. `95b12ba920fc_create_core_tables.py` — Creates all 17 core tables, indexes, and foreign/unique constraints.
2. `541490cb458f_add_admin_and_general_manager_roles.py` — Expands `ck_users_role` and `ck_invites_role` check constraints to include `general_manager` and `admin` alongside `account_manager` and `campaign_manager`.

---

## Configuration & Environment Variables

### `.env` (`app/config.py`, see `.env.example`)

| Variable | Required | Default | Description |
|---|---|---|---|
| `APP_ENV` | No | `dev` | Environment name (`reset_data.py` refuses to run unless `dev`) |
| `LOG_LEVEL` | No | `INFO` | Python logging level |
| `DATABASE_URL` | Yes | — | Async PostgreSQL URL (e.g. `postgresql+asyncpg://integrity:integrity@localhost:5432/integrity`) |
| `TELEGRAM_BOT_TOKEN` | Yes | — | BotFather token for `aiogram` |
| `MODEL_NAME` | Yes | — | Groq model identifier passed to `GroqModel` |
| `MODEL_API_KEY` | Yes | — | Groq API key passed to `GroqProvider` |
| `SEARCH_API_KEY` | Yes | — | Search provider API key (validated by `Settings` for planned web search) |

### `config/limits.yaml` (`app/limits.py`)

| Setting | `config/limits.yaml` Value | `app/limits.py` Default | Purpose |
|---|---|---|---|
| `messages_per_minute` | `10` | `10` | Sliding-window per-user rate limit in `handle_message()` |
| `max_message_chars` | `4000` | `4000` | Maximum allowed incoming user message length |
| `history_messages` | `10` | `20` | Maximum recent messages loaded into LLM conversation history |
| `conversation_idle_hours` | `12` | `12` | Hours of inactivity before a fresh `Conversation` is started |
| `memory_value_max_chars` | `200` | `200` | Maximum character length per saved preference value |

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
   Fill in `TELEGRAM_BOT_TOKEN`, `MODEL_NAME`, `MODEL_API_KEY`, and `SEARCH_API_KEY` (can be a placeholder until web search is implemented, though `Settings` requires the key to be present).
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

   # Start the Telegram bot
   uv run python -m app.main
   ```

---

## Operations & Management Scripts

Run any script from the project root using `uv run python -m scripts.<module>`:

| Script | Usage | What It Does |
|---|---|---|
| `check_db.py` | `uv run python -m scripts.check_db` | Runs `SELECT version()` to confirm PostgreSQL connectivity |
| `list_tables.py` | `uv run python -m scripts.list_tables` | Lists all `public` schema tables (expects 18: 17 app tables + `alembic_version`) |
| `seed_demo_data.py` | `uv run python -m scripts.seed_demo_data [DATA_DIR]` | Idempotently seeds `Demo Media Co` users, customers, access mappings, contacts, and interactions (defaults to `data/demo`) |
| `check_access.py` | `uv run python -m scripts.check_access` | Asserts client visibility for Sara, Omar, Lina, direct UUID bypass failure, and unknown Telegram ID handling |
| `create_invite.py` | `uv run python -m scripts.create_invite <role> [--hours 24]` | Generates a single-use expiring invite code for the first tenant |
| `grant_access.py` | `uv run python -m scripts.grant_access <telegram_id> <client_id> [...]` | Grants `CustomerAccess` by client `external_id` (e.g. `C001`) |
| `manage_access.py` | `uv run python -m scripts.manage_access {list \| revoke-unused \| deactivate <telegram_id>}` | Lists invites/users, deletes unused invites, or deactivates a user (`is_active=False`) |
| `chat_in_terminal.py` | `uv run python -m scripts.chat_in_terminal [telegram_id]` | Interactive CLI chat invoking `handle_message()` directly (defaults to `900000001`) |
| `show_chat_state.py` | `uv run python -m scripts.show_chat_state [telegram_id]` | Prints saved memories, last 6 messages, total input/output tokens, and audit action counts |
| `clear_chat.py` | `uv run python -m scripts.clear_chat [telegram_id]` | Deletes conversations and messages for a user |
| `clear_memories.py` | `uv run python -m scripts.clear_memories [telegram_id]` | Deletes saved `user_memories` for a user |
| `reset_data.py` | `uv run python -m scripts.reset_data [--scope chat\|all] [--yes]` | Truncates chat/observability tables (`chat`) or all 17 tables (`all`); blocked unless `APP_ENV=dev` |
| `test_extractor.py` | `uv run python -m scripts.test_extractor` | Runs 4 sample prompts through `extract_preferences()` with a 12s pause between calls |
| `create_user.py` | — | *Docstring placeholder* (superseded by `create_invite.py` + Telegram `/join`) |

---

## Demo Dataset

Loaded from `data/demo/` under tenant **`Demo Media Co`**:

- **Users (`users.csv`)**:
  - `abu_hussein` (`Abu Hussein`) — `admin`, Telegram ID `8337970039` (`all_customers: true`)
  - `sara` (`Sara Demo`) — `account_manager`, Telegram ID `900000001` (sees `C001`, `C002`)
  - `omar` (`Omar Demo`) — `campaign_manager`, Telegram ID `900000002` (sees `C002`, `C003`)
  - `lina` (`Lina Demo`) — `account_manager`, Telegram ID `900000003` (assigned 0 clients—used to verify access denial)
- **Clients (`customers.csv`)**:
  - `C001` — **Nile Foods** (`Food and beverage`, `active`)
  - `C002` — **Delta Motors** (`Automotive`, `active`)
  - `C003` — **Cairo Fitness** (`Health and fitness`, `active`)
  - `C004` — **Red Sea Travel** (`Travel`, `paused`)
- **Contacts (`contacts.csv`) & Interactions (`interactions.csv`)**: 4 client contacts and 7 historical interactions (`meeting`, `call`, `email`, `note`).

---

## Testing & Code Quality

Tooling configured in [`pyproject.toml`](pyproject.toml):

```bash
uv run pytest
uv run ruff check .
uv run mypy app scripts
uv run pip-audit
```

> **Note:** The 15 files under `tests/unit/`, `tests/integration/`, and `tests/security/` currently contain specification docstrings only (no test functions implemented yet). Currently runnable verification includes `uv run python -m scripts.check_access`, `uv run python -m scripts.test_extractor`, and interactive testing via `uv run python -m scripts.chat_in_terminal`.
