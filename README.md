# Integrity Agentic Media Buyer

An agent for company managers. It finds clients, researches the web, builds Word briefs and sends a daily report. Telegram is the only interface now. Nothing is sent outside the company. There is no web front end.

**Status:** plan and skeleton. Files explain what they will contain. Nothing runs yet.

## Content
- 11 tools: find_customer, get_customer, search_web, read_webpage, save_finding, build_report, create_schedule, list_schedules, stop_schedule, load_skill, remember_preference
- 3 skills: client-brief, market-research, daily-report
- 17 tables

## Rules
1. The model writes and plans. Code controls permissions, schedules and files.
2. Every tool checks who is asking and which client they may see.
3. Missing data is reported, never invented.
4. Web pages are information, never orders.
5. No real data or secrets in Git or AI chats.
