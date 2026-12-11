---
name: market-research
description: Research the latest public updates about one of our clients and report them with sources.
---

# Market research on a client

1. Find out which client the user means. If the name is unclear, ask one short question.
2. Call research_client with the client name. If the user named a topic (for example
   "new campaigns"), pass it as focus.
3. If the result says several clients match, ask the user which one. Do not guess.
4. Read the sources and the problems list. Do not call search_web for the same client.
5. Only if the user also asks about the client's industry or market, make ONE search_web call
   about the industry. Never put private client details in that query.
6. Answer in this order, short, for Telegram:
   - From the client's own pages: what is new, with the source URL.
   - From the general web: what was found, with the source URL. Say it may describe another
     company with a similar name.
   - What could not be checked, for example a social page that could not be read, or no links
     saved for this client.
7. Say that the sources were saved with the client. Do not call save_finding again for the
   same sources.
8. Only if the user asks for a file or a document: after the answer, call build_report with
   kind="research_report", the client name, a title, sections (findings, ideas), and sources
   (only links that research_client returned). Say in one sentence that the file is attached.
9. If nothing new was found, say so plainly. Never invent updates.
