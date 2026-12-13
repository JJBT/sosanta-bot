# SOSANTA-BOT

> This is the stupidest bot for "Tayniy Santa".

Made by @JJBT @mbappe (denchik) and @lqrhy3

SoSanta collects gift wishes in private chats. Once you and your recipient have both left a wish, it tells you who to shop for.
You can edit your wish until the deadline, and your Santa gets a heads-up when it changes.
`/status` shows the organizer how many people have left a wish. `/countdown` counts down to New Year.

## Start a season

1. Copy `.env.example` to `.env` and set `TOKEN`.
2. Copy `season.example.json` to `season.json`. Set the year you're ringing in, the time zone, and the participants' Telegram usernames.
   Pairs in `exceptions` can't draw each other. Use `[]` if everyone can draw anyone else.
   You can also set the gift budget (`budget`), exchange date (`exchange_date`), local time (`exchange_time`), editing deadline (`wish_deadline`), and organizer (`organizer`).

Run these from the repo root with Python 3.11. You only need to run `draw` once per season.

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python bot.py draw
.venv/bin/python bot.py
```

Run one bot instance and share its link with your friends. The draw and wishes are saved in `data/<year>.json`.
To resume an old game, copy its `.data.json` to that path, use the same participant list, and start the bot.

## Docker

Use the same `season.json`, `.env`, and `data/`. For an existing season, start with the last command. Docker restarts the bot if it exits.

```sh
mkdir -p data
docker build -t sosanta-bot .
docker run --rm --user "$(id -u):$(id -g)" \
  -v "$PWD/season.json:/code/season.json:ro" -v "$PWD/data:/code/data" \
  sosanta-bot python bot.py draw
docker run -d --name sosanta-bot --restart unless-stopped --user "$(id -u):$(id -g)" \
  -v "$PWD/.env:/code/.env:ro" -v "$PWD/season.json:/code/season.json:ro" \
  -v "$PWD/data:/code/data" sosanta-bot
```
