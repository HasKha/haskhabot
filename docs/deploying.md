# Deploying to the Pi

The live bot runs on the maintainer's Raspberry Pi 4 (arm64), reached as `ssh rpi`. The Pi is also the
LAN's DNS server (Pi-hole, in the same Compose stack), so a change to the stack must not take Pi-hole
down. The README's [Run](../README.md#run) section is the general way to run the bot; this is how this
one is run.

## Layout on the Pi

| Path | What |
|---|---|
| `~/toadbot` | a git clone of this repo; Compose builds the bot from it (`build: ../toadbot`) |
| `~/stack/compose.yaml` | the Pi's Compose file: the `pihole` and `toadbot` services. Not in any repo |
| `~/stack/toadbot.env` | the bot token, the Claude API key and tuning variables. Secrets: never print it |
| `~/stack/toadbot.json` | the live `config.json` (channel IDs), mounted as `/app/config.json:ro` |
| `~/stack/toadbot-chat-prompt.txt` | if chat has a persona: the `CHAT_PROMPT_FILE`, mounted read-only like the config |

This repo holds only the bot: no Compose, Pi-hole or other Pi files.

## Deploying a change

Code is edited on the Windows machine, never on the Pi. Both checkouts can commit and push (the remote is
`github:HasKha/toadbot.git`, a `Host github` alias in each machine's `~/.ssh/config`), so they can
diverge: check before overwriting either.

- **Already pushed:** check the Pi's checkout is clean and has nothing unpushed
  (`git status --short`, `git log origin/main..HEAD`), then `git pull --ff-only` there.
- **Not committed yet:** copy *every* changed or new file (`git status --short` locally), not just the
  runtime ones, to the same paths under `rpi:toadbot/`, so a commit made on either machine is
  complete. Say which files were copied. Pushing is the maintainer's call.
- **Syncing the Pi to `origin/main`** with `git reset --hard origin/main`: first check `git log
  origin/main..HEAD` and `git status` there, so no unpushed commit or local change is lost.

Then rebuild and restart, and read the startup logs:

```bash
cd ~/stack && docker compose up -d --build toadbot
docker compose logs --since 2m toadbot
```

A good start logs `Logged in as ...`, the channels with signup reactions and threads, `Chatting with
<model> in: ...` if any channel has chat on, and one `Watching #... found N timestamped posts` per list,
with no permission warnings.

A config change (`~/stack/toadbot.json`) needs only `docker compose restart toadbot`. Deploy the code
that reads a new config format before changing the live file: the old code exits on it. Keep the
previous file beside it (`toadbot.json.old`) until the new one has started cleanly.

**Turning chat on:** first put `ANTHROPIC_API_KEY` in `toadbot.env`, and the `CHAT_PROMPT_FILE` mount in
`compose.yaml` if there's a prompt file, then add `"chat": true` to the live config. A chat channel without
the key, or a prompt file that isn't there, makes the bot exit at startup, and Compose restarts it in a loop
(see "A crash loop" below). An env or mount change needs `docker compose up -d toadbot`, not just a restart.
Answers are logged as `[#channel] Answered Name (N tokens in, N out)`, which is where to watch the cost.

## Looking into a problem

- **Logs:** `docker compose logs --since 2h toadbot` in `~/stack`; `| sed "s/\x1b\[[0-9;]*m//g"`
  strips the colours.
- **A live message, as the bot sees it** (content, flags, reactions and whether the bot placed them,
  its thread): read it with the bot's own token from inside the container, so the token is never
  printed.

  ```bash
  cd ~/stack && docker compose exec -T toadbot python - <<"EOF"
  import os, json, urllib.request
  url = "https://discord.com/api/v10/channels/CHANNEL_ID/messages/MESSAGE_ID"
  req = urllib.request.Request(url, headers={"Authorization": "Bot " + os.environ["DISCORD_TOKEN"],
                                             "User-Agent": "DiscordBot (toadbot, 1)"})
  m = json.load(urllib.request.urlopen(req))
  print(m.get("edited_timestamp"), m.get("flags"), [(r["emoji"], r["me"]) for r in m.get("reactions", [])])
  print(repr(m["content"]))
  EOF
  ```

  A 404 means a wrong channel or a deleted message.
- **A crash loop:** stop the bot first (`docker compose stop toadbot`), then diagnose. Every restart
  logs in again, and Discord's daily login limit is low.
- **One-off runs** (`docker compose run`) under a `timeout` leave their container behind: remove it
  afterwards.
