"""The Telegram bot: a thin interface over the services the API uses.

    python -m app.telegram link --email owner@selam.example   # print a one-time deep link
    python -m app.telegram                                     # long polling (make bot)

Modules: `transport` (Bot API over httpx, plus a fake), `linking` (chat to user),
`bot` (commands, buttons, chat), `content` (message text), `notify` (the morning
briefing push), `webhook` (a handler the API can mount), `runner` (the polling loop).
"""
