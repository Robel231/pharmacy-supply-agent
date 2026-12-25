# Notes: branch `up/agent`

Three parts, all finished: supplier emails are read as they arrive, the chat streams, and
Telegram takes invoice photos and voice notes. No migration. No new package.

## A. Supplier emails, event-driven

- A mail stored in LocalMailbox queues a `process_inbox` job in the same transaction
  (`services/mail.deliver`, key `mail-<row id>`). The worker's minute tick (`inbox_tick`) is
  the safety net, and the hourly sweep still works. Gmail has no push here: it is read by the
  minute tick.
- **Once per message.** The sweep takes a per-tenant lock, handles unread rows oldest first,
  and applies the effects and `read_at` in one savepoint. A crash rolls both back. A message
  that fails is retried 5 times with growing delays, then audited as `inbound_failed` and left
  for a person; it does not hold up the ones behind it.
- Two races closed next to it: a sourcing round is awarded once when the last two quotes land
  together (`sourcing._lock`), and an action approved twice at the same moment runs once
  (`actions._get` locks the row).
- The simulator commits one supplier at a time, so replies arrive one by one, and an error in
  one no longer ends its process.
- Web: orders and quotes poll every 4 s while an answer is expected, for up to 10 minutes
  without a change, and every 30 s otherwise. Approvals shows "Quotes in progress" per
  supplier, and cards do not move while the list is open.

## B. Chat

- `POST /api/v1/chat/stream` sends typed server-sent events: `start`, `tool_start`,
  `tool_end`, `text`, `text_reset`, `done`, `error`. `POST /chat` is unchanged.
- The agent runs in its own thread and transaction. Closing the page stops the events, not
  the work. `done` is sent after the commit and is the answer to trust.
- If the stream breaks, the page first looks for the saved answer, then uses `POST /chat`.
  After a broken `approve_action` or `reject_action` it does not ask again by itself.
- `Cache-Control: no-transform` is needed: the Next server's gzip would hold small events back.
- Markdown: `frontend/src/lib/markdown.ts`, our own small parser with tests (`npm test`).
  Links show their address as text, images only their description, HTML stays text.
- Fixed on the way: the conversation id comes from the client and `history()` did not check
  the user, so one user could have pulled a colleague's conversation into the model's context.

## C. Telegram

- **Photo:** the draft in `sync_state` holds Telegram's file id, never the file. The photo is
  fetched into memory after an order is picked. Staff see their own branch's orders, the owner
  sees all. Every button press checks the branch, the order's status and whose photo it is.
  Confirm calls `receiving.confirm`, which now locks the order, so the web and Telegram
  cannot both book it.
- **Voice:** at most 2 minutes and 4 MB, written down by the agent model without tools and
  not cached. A spoken question has no `approve_action` or `reject_action`; it has
  `ask_for_decision`, which shows the buttons.
- Link previews are off, so Telegram's servers do not open an address quoted from a supplier.

## Not checked: needs a real key or bot

Everything ran on FakeLLM and FakeTransport. Before relying on these in a demo, try once:

1. Streaming with real Gemini, with a question that needs two tools (this also checks that
   thought signatures survive in the collected parts).
2. The stream through Vercel: events arriving one by one, and an answer longer than 60 s.
3. A real invoice photo sent through Telegram, which compresses photos to JPEG.
4. An Amharic and an English voice note (quality of the transcript, language of the answer).
   FakeLLM cannot hear: locally a voice note always gets "I could not make out what was said".

## Known limits

- **One worker, one job at a time.** While a morning plan runs (about 70 s on this machine),
  supplier replies wait. Do not start a plan just before showing the reply chain.
- **What-if questions are slow:** 32 to 71 s here, with other work running on the machine. The
  chat shows the tool working, but plan the demo around it.
- The Telegram poller handles one message at a time, so a slow answer delays the next person.
- **Existing gap, not fixed:** the web's receiving endpoints (`api/routes/phase3.py`) do not
  check the branch, so staff can receive another branch's order there. Telegram does check.
- A typed message after a voice note can still approve. The prompt says an earlier voice note
  is not a request, but that part is an instruction to the model, not a hard rule.
- A page left open during a stream keeps its conversation; leaving the chat page clears the
  view (as before), though the conversation is saved.

## Edits outside this branch's files

`services/sourcing.py`, `services/actions.py`, `services/receiving.py` (locks),
`adapters/mail/__init__.py` (an export), `adapters/llm/*` (streaming; attachments hidden from
`repr`), `api/schemas.py` (`actor` on order events, chat events), `api/deps.py`,
`frontend/package.json` (`test` script, also part of `check`), `frontend/tsconfig.json`,
`scripts/smoke.mjs` (`--url`). One existing test changed: the exact `sendMessage` payload now
includes `link_preview_options`.

For the lead: CI does not run the frontend; `npm test` is worth adding when it does.
The smoke script needs `next dev`, or a build with `NEXT_PUBLIC_ENABLE_STYLEGUIDE=1`, because
a production build answers 404 for `/styleguide`.
