# TikTok Trend Analyzer

Scrape TikTok videos by keyword, rank them by **views + audience reception**
(engagement rate), transcribe the winners' scripts, and generate a markdown
report that breaks down **what each creator did** and gives you **exact
replication hacks** — hook bank, second-by-second structure template, three
ready-to-shoot scripts, caption formulas, and a publishing checklist.

```
keyword ──► scrape ──► rank (views × ER) ──► download ──► whisper transcript
                                                              │
        report.md ◄── replication playbook ◄── Claude analysis┘
```

## Setup

```bash
cd tiktok-trend-analyzer
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium      # only needed for the free TikTokApi provider
cp .env.example .env             # then fill in your keys
```

## Choose a scraping provider

| Provider | Cost | Reliability | Setup |
|---|---|---|---|
| **`apify`** (recommended) | Free tier ($5 credit/mo), then ~$0.30–$3 per 1K videos | High — maintained actor, no captchas on your machine | Sign up at [apify.com](https://apify.com), copy API token → `APIFY_TOKEN` in `.env` |
| **`tiktokapi`** (free) | Free | Low — unofficial, breaks when TikTok changes, may hit captchas | Log into tiktok.com in Chrome → DevTools → Application → Cookies → copy `msToken` → `TIKTOK_MS_TOKEN` in `.env` |
| **`mock`** | Free | Always works | Nothing — bundled sample data, for testing the pipeline |

For the analysis engine, set `ANTHROPIC_API_KEY` (from
[platform.claude.com](https://platform.claude.com)). Without it you still get
the quantitative pattern report; with it you get the full per-video breakdown
and replication playbook.

## Web UI (easiest)

```bash
.venv/bin/python webapp.py        # custom port: PORT=5057 .venv/bin/python webapp.py
```

Open **http://localhost:5050** — sign in, enter a keyword, hit *Run analysis*,
watch the live log, and read the rendered report (past reports are listed in the
sidebar; the ⬇ button exports any report as PDF).

### Login & multiple users

The app is multi-user: every account gets its own reports (`output/u<id>/`),
its own run queue, and its own API keys.

- **Google SSO** — create an OAuth client in the
  [Google Cloud Console](https://console.cloud.google.com/apis/credentials)
  (type *Web application*, authorized redirect URI
  `http://localhost:5050/auth/google/callback` — match your port), then set
  `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` in `.env` and restart.
  Optionally restrict sign-in with `ALLOWED_EMAILS=you@gmail.com,teammate@gmail.com`.
- **Local login** — when Google SSO isn't configured, a "Continue without SSO"
  button signs you in as a single local user (set `ALLOW_LOCAL_LOGIN=1` to keep
  it available alongside SSO).

### Per-user API keys (⚙ Settings)

Click the gear icon in the sidebar to set your own Apify token, Anthropic API
key, and TikTok ms_token. Keys are stored per account in `data/app.db` and are
masked in the UI. Any key you don't set personally falls back to the
server-wide value in `.env`, so a solo setup keeps working with zero clicks.

## CLI usage

```bash
# Full run: scrape 30, deep-analyze top 10
python main.py run --keyword "skincare routine"

# Bigger sweep, top 15
python main.py run --keyword "meal prep" --count 50 --top 15

# Fast metadata-only pass (no download/transcription)
python main.py run --keyword "ai tools" --no-transcribe

# Offline end-to-end test of the pipeline
python main.py run --provider mock --keyword "skincare routine" --no-transcribe
```

Output lands in `output/<keyword>/`:

- `report.md` — ranked table, quantitative patterns, per-video breakdown,
  cross-video patterns, replication playbook (hooks, structure, 3 scripts,
  captions, publishing checklist), raw transcripts appendix
- `videos_raw.json` — all scraped metadata
- `videos/` — downloaded mp4s (when transcription is on)

## Notes & honest limitations

- **No scraper is "100% reliable".** TikTok has no public search API and
  actively changes its private API. The Apify route is the most stable because
  the actor is maintained for you; the free TikTokApi route will break
  periodically. The official [TikTok Research API](https://developers.tiktok.com/products/research-api/)
  exists but requires an approved research application.
- **Terms of service.** Scraping public TikTok data is widely done for
  competitive research, but it is against TikTok's ToS — use a reasonable
  volume, don't hammer requests, and keep the data for your own analysis.
- **First transcription run** downloads the whisper model (~150 MB for `base`).
  Use `--whisper-model small` for better accuracy, `tiny` for speed.
- View counts from search results reflect *historical* winners — also check
  `created_at` in the report so you copy patterns that are still recent.
