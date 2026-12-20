---
name: daily-report
description: Summarize what is new for the user's clients since their last report, from saved research.
---

# Daily report

1. Call recent_findings with days=7, only_new=true and no client (or the client the user
   named), to get findings the user has NOT been shown before.
2. If there are none, answer in one sentence: nothing new since the last report.
3. Otherwise group the findings by client, most findings first, at most 5 clients.
4. Format: for each client, the client name on its own line followed by a colon, and the
   content under it, one update per line with its source URL. Example:
   Nile Foods:
   - Opened a new factory in Giza. https://example.com/news
   Do not repeat the client name on every line.
5. End with one line: "Only updates you have not seen before."
6. Do not search the web. If the user wants fresh research for a client, offer it.
7. Keep it short. Never invent updates.
8. Scheduling. Never answer "later" requests by writing the report now.
   - Every day at a time: call create_schedule with job_type "daily_report" and the time.
   - Once, later ("in 2 minutes", "at 17:30"): call create_schedule with job_type
     "one_time_report" and in_minutes or time.
   - For some clients only ("about Python and PHP"), pass ALL the names in `clients`. Without
     `clients` the report covers all the user's clients. Never drop a client the user named.
     The user can have several schedules.
   - Confirm the time and the next run in one sentence. If the user asks "what is
     scheduled?", call list_schedules. To cancel one, call list_schedules, then stop_schedule
     with the right schedule_id (ask which one if it is not clear).
