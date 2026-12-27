---
name: daily-report
description: Any request for a report, a report in N minutes or a scheduled report - what is new for the user's clients since the last report.
---

# Daily report

0. "A report" is always this report. Never ask what kind of report. Every message stands
   alone: use clients from earlier messages only if the user names them again now.
   Which clients: "a report", "a report about my clients", "all of them" or no client named
   means ALL the user's clients. Never ask which clients, and never give a report about one
   client unless the user named that client.
1. Call recent_findings with days=7, only_new=true and no client (or the client the user
   named), to get findings the user has NOT been shown before.
2. If there are none, answer in one sentence: nothing new since the last report.
3. If recent_findings says more_waiting above 0, end with: "N more updates are waiting. Ask me for the report again."
   Otherwise group the findings by client, most findings first, at most 5 clients.
4. Format: for each client, the client name on its own line followed by a colon, and the
   content under it, one update per line with its source URL. Example:
   Nile Foods:
   - Opened a new factory in Giza. https://example.com/news
   Do not repeat the client name on every line.
5. End with one line: "Only updates you have not seen before."
6. Do not search the web. If the user wants fresh research for a client, offer it.
   Word file: ONLY when the user asks for the report as Word, a document or a file ("convert
   this to Word", "give me the last report in Word"). Then call report_to_word with
   which="report" (add client="<name>" for one client). It uses the report that was saved when
   it was shown, so never retype it. If you just wrote the report in this same answer, pass
   it in `text`. Say in one sentence that the file is attached and which clients it covers.
   Only say a file was created if report_to_word returned created=true.
7. Keep it short. Never invent updates.
8. Scheduling. Never answer "later" requests by writing the report now.
   - Every day at a time: call create_schedule with job_type "daily_report" and the time.
   - Once, later ("in 2 minutes", "at 17:30"): call create_schedule with job_type
     "one_time_report" and in_minutes or time.
   - For some clients only ("about Python and PHP"), pass ALL the names in `clients`. Without
     `clients` the report covers all the user's clients. Never drop a client the user named.
     The user can have several schedules.
   - If the user wants the scheduled report as a Word file, pass as_word=true. Otherwise it
     is a normal message. Never promise a Word file without as_word=true.
   - If the time is unclear ("tomorrow-ish", "banana minutes"), ask ONE short question. Never guess a time.
   - Confirm the time and the next run in one sentence. If the user asks "what is
     scheduled?", call list_schedules. To cancel one, call list_schedules, then stop_schedule
     with the right schedule_id (ask which one if it is not clear).
