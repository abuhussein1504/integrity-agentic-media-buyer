---
name: client-brief
description: Prepare a short brief about one client from our data and saved research, without new web calls.
---

# Client brief

1. Find out which client the user means. If unclear, ask one short question.
2. Call get_customer for the client details, contacts and recent interactions.
3. Call recent_findings with the client name and days=30 to get saved public updates.
4. Do not search the web. If the user wants fresh news, offer to research the client.
5. Write the brief in this order, short, for Telegram:
   - Who they are: industry, status, notes.
   - Recent contact: the latest interactions with dates.
   - Public updates we saved: one line each, with date and source URL.
   - Suggested next steps: at most 3, clearly marked as suggestions, based only on the data
     above.
6. Leave out any section that has no data, and say in one line what is missing.
   Follow the user's saved answer style and language.
7. Never invent facts, numbers or dates.
