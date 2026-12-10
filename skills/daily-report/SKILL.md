---
name: daily-report
description: Summarize what is new for the user's clients in the last 24 hours, from saved research.
---

# Daily report

1. Call recent_findings with days=1 and no client, to get new saved findings for all the
   clients the user can access.
2. If there are none, answer in one sentence: nothing new was saved in the last 24 hours.
3. Otherwise group the findings by client, most findings first, at most 5 clients.
4. For each client write one line: the client name, what is new in one sentence, and the
   source URL.
5. End with one line: "Based on research saved in the last 24 hours."
6. Do not search the web. If the user wants fresh research for a client, offer it.
7. Keep it short. Never invent updates.
