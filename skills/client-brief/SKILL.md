---
name: client-brief
description: Prepare a short brief about one client from our data and saved research, without new web calls.
---

# Client brief

1. Find out which client the user means. If unclear, ask one short question.
2. Call get_customer for the client details, contacts and recent interactions.
3. Call recent_findings with the client name and days=30 to get saved public updates.
4. Do not search the web. If the user wants fresh news, offer to research the client.
5. Write the brief in this order, short, for Telegram. Start with the client name and a colon
   on its own line (for example "Nile Foods:"), then the content under it:
   - Who they are: industry, status, notes.
   - Recent contact: the latest interactions with dates.
   - Public updates we saved: one line each, with date and source URL.
   - Suggested next steps: at most 3, clearly marked as suggestions, based only on the data
     above.
6. Answer in the chat. Make a Word file ONLY when the user asks for a Word file, a document or
   a file. Then call build_report with kind="brief", the client name, a short title, the same
   sections as above (a heading plus short paragraphs or bullets each), and sources (only
   links from recent_findings). Then answer in two or three sentences: the file is attached,
   and the main point. Do not paste the whole brief again.
7. Leave out any section that has no data, and say in one line what is missing.
   Follow the user's saved answer style and language.
8. Never invent facts, numbers or dates.
7. Several clients: do steps 2 and 3 for each client, then write one block per client, each
   starting with the client name and a colon on its own line. For a Word file, call
   build_report ONCE with all the client names in `clients` and one section per client (the
   client name as the heading, the content under it). Never use one client's name for the
   others.
8. Only say a file was created if build_report returned created=true. Say which clients the
   file covers.
