---
name: client-brief
description: Make a brief about the user's clients (one, several or all) from our data and saved research, without new web calls.
---

# Client brief

1. Decide which clients. If the user names clients, pass exactly those names in `clients`.
   If the user says "my clients", "all of them", "everyone" or names nobody, leave `clients`
   empty: that means ALL their clients. Never ask "which client?" for a brief.
2. Call client_brief. It builds the brief with code from our data (details, contacts,
   interactions, the website profile and saved public updates) and saves it.
3. Answer with the `text` of the result exactly as it is: the client name with a colon on its
   own line, then the content under it. Do not shorten it, reorder it or add facts.
4. If a client shows "not researched yet", add one sentence: say "research my clients" and
   the public information will be added. Do not search the web yourself for a brief.
5. Word file: ONLY when the user asks for the brief as Word, a document or a file.
   - A brief that was just shown, or "this brief": call report_to_word with which="brief".
   - One client's part: also pass client="<name>".
   - Not made yet: call client_brief first, then report_to_word.
   Then say in one sentence that the file is attached and which clients it covers. Do not
   paste the brief again.
6. Only say a file was created if report_to_word returned created=true. If the result has
   `left_out`, say which clients were left out.
7. Never invent facts, numbers or dates.
