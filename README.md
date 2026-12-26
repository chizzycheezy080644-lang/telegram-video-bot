# Telegram Video Downloader Bot

A private Telegram bot that downloads **public** videos and sends them back to you in Telegram.
You send a link, the bot shows the title, thumbnail, duration and the available options
(360p / 480p / 720p / 1080p / 4K where available, plus MP3 and M4A audio), and you tap a button.

> ⚖️ **Only download content you own or have permission to download.**
> The bot only accesses publicly available content. It never uses cookies, logins or passwords,
> and it does not bypass DRM, private videos, members-only videos or other access restrictions.

---

## Contents

1. [Features](#1-features)
2. [What you need](#2-what-you-need)
3. [Step 1 – Create your bot with BotFather](#step-1--create-your-bot-with-botfather)
4. [Step 2 – Find your Telegram user ID](#step-2--find-your-telegram-user-id)
5. [Step 3 – Configure the bot (.env)](#step-3--configure-the-bot-env)
6. [Step 4 – Run it on your own computer](#step-4--run-it-on-your-own-computer)
7. [Step 5 – Deploy it 24/7 on a cheap server (recommended)](#step-5--deploy-it-247-on-a-cheap-server-recommended)
8. [Deploy on Render's free plan (webhook mode)](#deploy-on-renders-free-plan-webhook-mode)
9. [Other hosting options (Railway)](#other-hosting-options-railway)
10. [Staying within free-tier limits](#staying-within-free-tier-limits)
11. [Sending files bigger than 50 MB (optional local Bot API server)](#sending-files-bigger-than-50-mb-optional-local-bot-api-server)
12. [Keeping yt-dlp up to date](#keeping-yt-dlp-up-to-date)
13. [Settings reference](#settings-reference)
14. [How the bot protects itself](#how-the-bot-protects-itself)
15. [Temporary storage management](#temporary-storage-management)
16. [Troubleshooting](#troubleshooting)
17. [Project files](#project-files)

---

## 1. Features

- **Platforms:** YouTube and YouTube Shorts, TikTok, Instagram Reels/videos, Facebook, X (Twitter),
  Reddit, Vimeo, Dailymotion, Pinterest, direct video links (e.g. `.mp4`) and most other sites
  supported by [yt-dlp](https://github.com/yt-dlp/yt-dlp).
- **Automatic platform detection** from the link.
- **Preview:** title, thumbnail, platform, duration and download buttons.
- **Quality choice:** only the qualities the video actually has are shown (360p, 480p, 720p, 1080p, 4K).
  Vertical videos (Shorts, Reels, TikTok) are classified by their shorter side.
- **MP4 output:** video and audio streams are merged and remuxed into MP4 with FFmpeg
  (no slow re-encoding unless the file cannot be remuxed).
- **Audio extraction:** MP3 or M4A.
- **Live progress:** progress bar, percentage, size, speed and ETA, updated every few seconds.
- **Telegram size limit:** files larger than the limit are refused with a suggestion to pick a lower
  quality. Buttons show an estimated size and mark options that are probably too large (⚠️ large).
- **Multiple downloads at once:** downloads run in the background with a configurable limit (default 2).
- **Automatic cleanup** of temporary files (see [section 14](#temporary-storage-management)).
- **Clear error messages** for private, removed, login-only, DRM, geo-blocked or too-large videos.
- **Automatic retries** for download errors and temporary Telegram network errors.
- **Private:** only the Telegram user IDs in `ALLOWED_USER_IDS` can use it. Others get a polite refusal.
- **No ads.**
- **Runs 24/7** with Docker (`restart: unless-stopped`) and long polling (no domain or HTTPS needed),
  or in **webhook mode** on web hosts such as Render (selected automatically when `WEBHOOK_URL` or
  Render's `RENDER_EXTERNAL_URL` is set).
- **Commands:** `/start`, `/help`, `/cancel` (cancel your downloads), `/status` (downloads, limits, storage, uptime).

## 2. What you need

- A Telegram account.
- A computer or server with Python 3.11+ **or** Docker.
- FFmpeg (installed automatically when you use Docker).
- About 15 minutes.

---

## Step 1 – Create your bot with BotFather

1. Open Telegram and search for **@BotFather** (it has a blue check mark).
2. Press **Start**, then send `/newbot`.
3. BotFather asks for a **name** (what people see), e.g. `My Video Downloader`.
4. Then it asks for a **username**, which must end in `bot`, e.g. `my_video_dl_bot`.
   If it is taken, try another one.
5. BotFather replies with a **token** that looks like:
   `123456789:AAExampleTokenFromBotFather_abc123`
6. Copy the token and keep it secret. Anyone with the token can control your bot.
   If it leaks, send `/revoke` to BotFather to get a new one.

## Step 2 – Find your Telegram user ID

1. In Telegram, search for **@userinfobot** and press **Start**.
2. It replies with your **Id**, a number such as `123456789`. (This is *not* your @username.)
3. Write it down. Only this account will be allowed to use your bot.

## Step 3 – Configure the bot (.env)

1. Download and unzip the project, and open the `telegram-video-bot` folder.
2. Make a copy of `.env.example` and name the copy `.env`:
   - **Windows (Command Prompt):** `copy .env.example .env`
   - **Mac / Linux:** `cp .env.example .env`
3. Open `.env` in a text editor (Notepad, TextEdit, nano) and fill in:

   ```env
   BOT_TOKEN=123456789:AAExampleTokenFromBotFather_abc123
   ALLOWED_USER_IDS=123456789
   ```

   To allow more than one person, separate IDs with commas: `ALLOWED_USER_IDS=123456789,987654321`.
4. Save the file. Never upload `.env` anywhere public.

## Step 4 – Run it on your own computer

This is good for testing. The bot only works while your computer is on and the program is running.
For 24/7 use, see Step 5.

### Option A: Docker (easiest, same on every system)

1. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) (Windows/Mac) or Docker Engine (Linux).
2. Open a terminal in the project folder and run:
   ```bash
   docker compose up -d --build
   ```
3. See the logs: `docker compose logs -f` (press `Ctrl+C` to stop watching; the bot keeps running).
4. Stop the bot: `docker compose down`.

### Option B: Python directly

Install **Python 3.11 or newer** from [python.org](https://www.python.org/downloads/)
(on Windows tick **"Add python.exe to PATH"** during installation) and **FFmpeg**:

- **Windows:** `winget install Gyan.FFmpeg` (then close and reopen the terminal)
- **Mac:** `brew install ffmpeg`
- **Linux (Ubuntu/Debian):** `sudo apt update && sudo apt install -y ffmpeg python3-venv`

Optional but recommended for YouTube: install [Node.js 22+](https://nodejs.org/) or
[Deno](https://deno.com/). yt-dlp uses it to solve YouTube's JavaScript challenges.

Then, in the project folder:

**Windows (Command Prompt):**
```bat
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python bot.py
```

**Mac / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python bot.py
```

When you see `Bot started as @your_bot`, open your bot in Telegram and send `/start`.
Stop it with `Ctrl+C`.

## Step 5 – Deploy it 24/7 on a cheap server (recommended)

A small Linux server (VPS) that stays on all the time is the most reliable way to run the bot.

### 5a. Create the server

**Cheap paid VPS – Hetzner Cloud** (checked December 2026: the smallest plan, CX23 with 2 vCPU and
4 GB RAM, costs **€5.99/month excluding VAT**; prices change, so check the current price):

1. Create an account at [hetzner.com/cloud](https://www.hetzner.com/cloud).
2. Create a project → **Add Server**.
3. Location: any. Image: **Ubuntu 24.04**. Type: the cheapest shared plan (e.g. CX23).
4. SSH key: you can add one, or let Hetzner email you a root password.
5. Click **Create & Buy** and note the server's IP address.

**Free option – Oracle Cloud "Always Free"**: Oracle offers small always-free servers
(the documentation now lists up to 2 Arm OCPUs / 12 GB RAM in total, plus 2 tiny AMD instances).
It can be genuinely free, but signing up requires a card for verification, free Arm capacity is
often unavailable in popular regions, and idle free instances may be reclaimed. Choose
**Ubuntu** as the image. It is fine for this bot if you can get an instance.

### 5b. Connect to the server

- **Windows:** open PowerShell. **Mac/Linux:** open Terminal.
- Run (replace with your IP): `ssh root@YOUR_SERVER_IP` and answer `yes`, then enter the password.

### 5c. Install Docker on the server

```bash
apt update && apt upgrade -y
curl -fsSL https://get.docker.com | sh
docker --version
```

### 5d. Copy the bot to the server

From **your own computer** (not the server), in the folder that contains `telegram-video-bot`:

```bash
scp -r telegram-video-bot root@YOUR_SERVER_IP:/opt/
```

(On Windows you can also use the free program [WinSCP](https://winscp.net/).)
If you do not want to upload your `.env`, create it on the server in the next step.

### 5e. Configure and start

Back on the **server**:

```bash
cd /opt/telegram-video-bot
cp -n .env.example .env
nano .env          # fill in BOT_TOKEN and ALLOWED_USER_IDS, then Ctrl+O, Enter, Ctrl+X
docker compose up -d --build
docker compose logs -f
```

When the logs show `Bot started as @your_bot`, send `/start` to your bot in Telegram.

The setting `restart: unless-stopped` makes Docker restart the bot if it crashes or the server reboots,
so it keeps running 24/7.

Useful commands:

| What | Command |
| --- | --- |
| See logs | `docker compose logs -f --tail 100` |
| Restart | `docker compose restart` |
| Stop | `docker compose down` |
| Rebuild after changes | `docker compose up -d --build` |

## Deploy on Render's free plan (webhook mode)

Render can host the bot for free as a **web service** using the included `Dockerfile` and
`render.yaml`. On Render the bot automatically switches to **webhook mode**: Telegram sends each
message to your service's HTTPS address, and the bot also answers `GET /health`, which Render uses
to check that the service is alive.

**Honest note:** a free Render web service **goes to sleep after about 15 minutes without incoming
requests**. While it sleeps the bot does not run. The next request (for example a message from
Telegram, or a health check / uptime ping) wakes it up, which can take about a minute, so the first
reply after a pause can be slow. Messages sent while it wakes are normally delivered by Telegram
when the service is up again. Free instances also have 512 MB RAM and a disk that is wiped on every
restart. For a bot that is always awake, use a small VPS (Step 5).

### Option A: Blueprint (easiest)

1. Put this project in a GitHub repository (do **not** upload your `.env` file; it is git-ignored).
2. Create a free account at [render.com](https://render.com) and connect GitHub.
3. Click **New +** → **Blueprint**, choose the repository. Render reads `render.yaml`.
4. When asked, enter:
   - `BOT_TOKEN`: the token from @BotFather
   - `ALLOWED_USER_IDS`: your numeric ID from @userinfobot
   `WEBHOOK_SECRET` is generated automatically by Render.
5. Click **Apply** / **Deploy** and wait for the build to finish.
6. Open the **Logs** tab. You should see `Starting in webhook mode` and `Bot started as @your_bot`.
7. In Telegram, send `/start` to your bot.

### Option B: Manual setup

1. Put the project in a GitHub repository (without `.env`).
2. In Render: **New +** → **Web Service** → connect the repository.
3. Settings: Language/Runtime **Docker**, Instance type **Free**.
4. Under **Health Check Path**, enter `/health`.
5. Add environment variables:

   | Key | Value |
   | --- | --- |
   | `BOT_TOKEN` | your token from @BotFather |
   | `ALLOWED_USER_IDS` | your numeric Telegram ID |
   | `WEBHOOK_SECRET` | a long random text using only letters, numbers, `_` or `-` |
   | `DOWNLOAD_DIR` | `/tmp/telegram-video-bot` |
   | `MAX_STORAGE_MB` | `400` |
   | `MAX_CONCURRENT_DOWNLOADS` | `1` or `2` |

   Do **not** set `PORT`; Render sets it automatically. `RENDER_EXTERNAL_URL` (your
   `https://….onrender.com` address) is also set automatically and turns on webhook mode.
6. Click **Create Web Service**, wait for the deploy, check the logs, then send `/start` to your bot.

### How webhook mode works

- Webhook mode is used when `WEBHOOK_URL` or `RENDER_EXTERNAL_URL` is set; otherwise the bot uses
  polling, which is best on your own computer or a VPS.
- The bot listens on `0.0.0.0:$PORT` (default 10000) and registers
  `https://your-service.onrender.com/telegram/<secret path>` as its webhook.
- The secret path is derived from `WEBHOOK_SECRET`, and every webhook request must carry the
  `X-Telegram-Bot-Api-Secret-Token` header. Requests without it, or with the wrong secret, are rejected.
- The webhook answers Telegram immediately; downloads continue in the background
  (updates are handled concurrently), so long downloads are not cut off when the request ends.
- Updates that arrived while the service was waking up are kept (`drop_pending_updates=False`).
- On Render, temporary files go to `/tmp/telegram-video-bot` and `MAX_STORAGE_MB` defaults to 400.

### Keeping a free Render service awake (optional)

An external uptime monitor (for example UptimeRobot) can request `https://your-service.onrender.com/health`
every 10–14 minutes. Render's free workspace has a monthly limit of free instance hours
(750 hours), so one always-awake service uses almost all of it. Check Render's current free-tier rules.

## Other hosting options (Railway)

## Staying within free-tier limits

The bot is designed to be light on resources:

- Each download uses its own temporary folder, which is deleted right after delivery or failure.
- A background cleanup runs every 5 minutes, and leftovers are removed at startup and shutdown.
- No media is cached, and yt-dlp's cache is disabled.
- Logs go to the console only; Docker log rotation keeps at most 2 × 5 MB.
- Default of 2 parallel downloads, 2 parallel fragments, and `mem_limit: 512m` in `docker-compose.yml`.
- MP4 output uses remuxing (fast, little CPU) instead of re-encoding whenever possible.
- `MAX_DURATION_MINUTES=60` refuses very long videos by default; `MAX_STORAGE_MB` and
  `MIN_FREE_DISK_MB` stop the disk from filling up.

Honest notes about "free" hosting:

| Host | Truly free? | Notes |
| --- | --- | --- |
| Oracle Cloud Always Free | Yes, within limits | Card needed for verification; Arm capacity often unavailable; idle instances can be reclaimed. Enough RAM/disk for this bot. |
| Hetzner / other cheap VPS | No, but cheap (~€6/month) | Reliable, simple, recommended if you can pay a little. |
| Render free | Free, but sleeps | Free web services sleep after about 15 minutes without requests and wake on the next request (about a minute). Works with this bot's webhook mode, but replies after a pause are slow. Not truly 24/7 unless kept awake. |
| Railway | Trial credit only | Paid after the trial. |

Tips:

- **RAM:** 512 MB is enough for 1–2 parallel downloads. Lower `MAX_CONCURRENT_DOWNLOADS` to 1 on tiny servers.
- **Disk:** keep `MAX_STORAGE_MB` well below the free disk space (e.g. 1024 on a 20–40 GB disk).
- **Bandwidth:** every download is transferred twice (from the website to the server, then to Telegram).
  Most VPS plans include plenty of traffic for personal use.
- **CPU:** avoid re-encoding; the bot already prefers remuxing. Very large 4K files are usually over
  Telegram's 50 MB limit anyway.

## Sending files bigger than 50 MB (optional local Bot API server)

Telegram's normal Bot API lets bots upload files up to **50 MB**. If you run your own
[local Bot API server](https://github.com/tdlib/telegram-bot-api), the limit rises to **2000 MB**.

1. Go to [my.telegram.org](https://my.telegram.org) → **API development tools** and create an app to get
   `TELEGRAM_API_ID` and `TELEGRAM_API_HASH`.
2. In `docker-compose.yml`, uncomment the `telegram-bot-api` service and the `volumes:` section.
3. Add to `.env`:
   ```env
   TELEGRAM_API_ID=your_api_id
   TELEGRAM_API_HASH=your_api_hash
   TELEGRAM_API_BASE_URL=http://telegram-bot-api:8081
   TELEGRAM_LOCAL_MODE=true
   MAX_FILE_SIZE_MB=1990
   ```
   The bot container and the local server share the `./downloads` folder, which local mode needs.
4. Start: `docker compose --profile local-api up -d --build`.

Large files need more disk space and time; raise `MAX_STORAGE_MB` accordingly.

## Keeping yt-dlp up to date

Video sites change often, and yt-dlp is updated frequently to keep up. If downloads suddenly fail on a
site that used to work, update yt-dlp:

**Docker:**
```bash
cd /opt/telegram-video-bot
docker compose build --pull --no-cache
docker compose up -d
```
To pin a newer version, change the `yt-dlp[...]` version in `requirements.txt` first
(see [PyPI](https://pypi.org/project/yt-dlp/)).

**Python install:**
```bash
pip install -U "yt-dlp[default,curl-cffi]"
```

Updating about once a month is a good habit.

## Settings reference

| Variable | Default | Meaning |
| --- | --- | --- |
| `BOT_TOKEN` | – | **Required.** Token from @BotFather. |
| `ALLOWED_USER_IDS` | – | **Required.** Numeric Telegram user IDs allowed to use the bot, comma-separated. |
| `MAX_FILE_SIZE_MB` | `49` | Largest file sent to Telegram (max 50 without a local Bot API server). |
| `MAX_CONCURRENT_DOWNLOADS` | `2` | Downloads running at the same time. |
| `MAX_PENDING_PER_USER` | `3` | Running + queued downloads per user. |
| `RATE_LIMIT_REQUESTS` / `RATE_LIMIT_WINDOW_SECONDS` | `6` / `60` | Per-user anti-spam limit. |
| `MAX_URL_LENGTH` | `2048` | Longest accepted link. |
| `PROGRESS_UPDATE_INTERVAL` | `3` | Seconds between progress updates. |
| `DOWNLOAD_DIR` | `downloads` | Temporary download folder. |
| `CLEANUP_INTERVAL_MINUTES` | `5` | How often the background cleanup runs. |
| `STALE_FILE_MINUTES` | `30` | Leftover temporary files older than this are deleted by the cleanup. |
| `MAX_STORAGE_MB` | `1024` | Maximum total size of the temporary folder. |
| `MIN_FREE_DISK_MB` | `200` | Free disk space the bot always tries to keep. |
| `MAX_DURATION_MINUTES` | `60` | Refuse longer videos (`0` = no limit). |
| `YTDLP_RETRIES` | `5` | Download retries. |
| `SOCKET_TIMEOUT` | `30` | Network timeout in seconds. |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`. |
| `TELEGRAM_API_BASE_URL` | Telegram | URL of your local Bot API server (optional). |
| `WEBHOOK_URL` | – | Public HTTPS address of the bot. If set (or if Render sets `RENDER_EXTERNAL_URL`), webhook mode is used. |
| `WEBHOOK_SECRET` | derived from token | Secret for webhook requests (letters, numbers, `_`, `-`). |
| `PORT` | `10000` | Port for webhook mode (set automatically by Render). |
| `TELEGRAM_LOCAL_MODE` | `false` | `true` when using a local Bot API server in local mode. |

## How the bot protects itself

- **Access control:** every message and button press is checked against `ALLOWED_USER_IDS`.
  Unauthorized attempts are refused and written to the log with the user ID.
- **Link checks:** only `http://` and `https://` links are accepted; `file://`, `ftp://`, `javascript:` etc.
  are rejected. Links have a length limit, may not contain usernames/passwords, and may only use ports 80/443.
- **SSRF protection:** the host name is resolved and the link is rejected if any address is private,
  loopback, link-local, reserved or otherwise not public (e.g. `127.0.0.1`, `192.168.x.x`,
  `169.254.169.254`). Redirects are followed manually and every hop is checked the same way.
  Thumbnails are checked too.
- **Rate limiting:** too many requests in a short time are slowed down per user.
- **No credentials:** the bot never loads cookies or logins, so it cannot access private content.
- **Secrets:** the token is read from environment variables / `.env`, which is excluded from Docker images.

## Temporary storage management

- **After delivery:** each download has its own folder (`downloads/job_…`). As soon as the file has been
  sent to Telegram, the whole folder is deleted.
- **After failures:** the same cleanup runs when a download fails, is cancelled, is too large, or hits a
  storage limit. This removes incomplete downloads (`.part`, `.ytdl`, fragments) and failed conversions.
  After a successful download, leftover intermediate files are also removed before sending.
- **Background cleanup:** every `CLEANUP_INTERVAL_MINUTES` (default 5) the bot deletes leftover temporary
  folders older than `STALE_FILE_MINUTES` (default 30), for example after a crash. If the temporary folder
  is over `MAX_STORAGE_MB`, the oldest inactive leftovers are deleted first.
- **Active downloads are protected:** every running job (and thumbnail fetch) is registered; the cleaner
  never deletes registered folders.
- **Startup and shutdown:** leftovers from previous runs are removed when the bot starts and stops.
- **Storage limits:** before a download starts, the bot estimates the needed space (about twice the
  estimated file size, because merging needs temporary space) and checks `MAX_STORAGE_MB` and free disk
  space (`MIN_FREE_DISK_MB`). If there is not enough room, it refuses with a clear message.
- **During a download:** the download is stopped if a stream is larger than the Telegram send limit, or if
  the job would exceed the storage cap or free-disk reserve.
- `/status` shows the current temporary storage usage and free disk space.

## Troubleshooting

| Problem | What to do |
| --- | --- |
| `Configuration error: BOT_TOKEN is not set` | Create `.env` from `.env.example` and fill in the token. In Docker, make sure `.env` is next to `docker-compose.yml`. |
| `Telegram rejected BOT_TOKEN` | Copy the token again from @BotFather (no spaces). |
| `FFmpeg ... is not installed` | Install FFmpeg (see Step 4) or use Docker. |
| Render: deploy fails health check | Make sure the Health Check Path is `/health` and the logs show `Starting in webhook mode`. |
| Render: bot does not answer | Check that `BOT_TOKEN` and `ALLOWED_USER_IDS` are set in Render's Environment page, and look for errors in the logs. After sleeping, the first reply can take about a minute. |
| The bot does not answer | Make sure your user ID is in `ALLOWED_USER_IDS`, and that only **one** copy of the bot is running (two copies fight over updates). Check logs. |
| "Sorry, this is a private bot" | Your ID is not in `ALLOWED_USER_IDS`. Check the number from @userinfobot. |
| YouTube: "Sign in to confirm you're not a bot" | YouTube sometimes blocks servers/data-center IPs. The bot does not use cookies to get around this. Try later, update yt-dlp, or run the bot from a different network. |
| Vimeo or another site fails | Some sites block servers or change often. Update yt-dlp. The bot will not log in to bypass restrictions. |
| "requires signing in" / "private" | The video is not public. The bot only downloads public content. |
| File too large | Choose a lower quality or audio, or set up the local Bot API server. |
| "temporary storage is currently full" | Wait for running downloads to finish, or raise `MAX_STORAGE_MB`. |

## Project files

| File | Purpose |
| --- | --- |
| `bot.py` | Telegram handlers, buttons, progress, delivery, cleanup scheduling. |
| `config.py` | Loads and checks settings from `.env` / environment variables. |
| `security.py` | Link validation, SSRF protection, rate limiting. |
| `platforms.py` | Detects the platform from the link. |
| `formats.py` | Builds the quality/audio options from video metadata. |
| `downloader.py` | yt-dlp metadata, downloads, FFmpeg conversion, thumbnails, error messages. |
| `storage.py` | Active-job registry, storage limits, cleanup. |
| `tests/` | Automated tests (`pip install -r requirements-dev.txt && pytest`). |
| `requirements.txt` | Python dependencies (pinned). |
| `.env.example` | Template for your `.env`. |
| `Dockerfile`, `docker-compose.yml`, `.dockerignore` | Docker setup. |
| `render.yaml` | Render Blueprint (free Docker web service, webhook mode). |
