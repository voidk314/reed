# Personal RSS Engine

Personal RSS Engine collects public feeds and supported public web pages, stores a growing history, and writes static RSS 2.0 feeds. It runs locally or on a GitHub Actions schedule and can publish the feed files through GitHub Pages. The core does not need an always-on server.

Native RSS/Atom parsing is implemented for YouTube, GitHub, Medium, and Substack, and ordinary websites can advertise feeds or use a conservative HTML article fallback. Reddit's adapter still parses its feed format, but Reddit ended public RSS support on November 13, 2026 and announced no replacement for subreddit/user feeds; current 404 and empty “Not Found” responses are reported as source failures. X and TikTok need a direct RSS/Atom URL or an explicitly configured external route; there is no dependable unauthenticated implementation for either platform in this project.

## Cost and privacy

The $0 deployment uses a **public GitHub repository** on GitHub Free: Pages is available for public repositories, and standard GitHub-hosted Actions runners are free for public repositories. The feed site and committed `data/entries.json` history are public. GitHub Pages is static hosting; the workflow creates XML files and deploys the `public/` directory. See [GitHub Pages availability](https://docs.github.com/en/pages/quickstart) and [Actions runner billing](https://docs.github.com/en/actions/concepts/billing-and-usage).

This project never asks for credentials. Configuration rejects URLs with embedded user information or credential-like query parameters. If an external social route needs a login cookie or token, this project does not provide or store it. Only add public URLs and content you are allowed to collect and publish.

## Architecture

Each platform has its own adapter, but adapters only fetch and normalize. They return the shared Pydantic `Entry` model. The engine handles scheduling, source-level error isolation, deduplication, and JSON persistence. The feed generator consumes only normalized entries and has no platform-specific logic. See [ARCHITECTURE.md](ARCHITECTURE.md) for contracts and ownership.

The flow is:

1. Validate `config/sources.json`.
2. Select enabled sources that are due by `interval_minutes` (or all sources for a forced run).
3. Fetch through a shared async HTTP client with timeouts, retries, host pacing, and robots.txt checks.
4. Parse RSS/Atom or supported website HTML into `Entry` objects.
5. Deduplicate by stable item ID and canonical URL.
6. Atomically update `data/entries.json`, including each successfully fetched source's timestamp.
7. Generate sorted, size-limited RSS 2.0 XML and validate each output as XML.
8. GitHub Actions commits history and deploys `public/` to Pages.

One failed source is logged and reported while other sources continue. A failed source's schedule timestamp is not advanced, so the next run retries it.

## Project structure

```text
my-rss/
├── adapters/             # Website and platform adapters plus shared HTTP/feed parsing
├── core/                  # Configuration, engine, normalizer, storage, scheduler, RSS output
├── models/entry.py        # Shared Pydantic entry and platform types
├── config/sources.json    # User-managed sources and settings
├── data/entries.json      # Committed persistent history for ephemeral Actions runners
├── public/index.html      # Static Pages landing page
├── public/.nojekyll       # Keep the static Pages artifact out of Jekyll processing
├── public/feeds/          # Generated XML files (not committed)
├── tests/                 # Mocked HTTP and core tests
├── .github/workflows/     # Scheduled fetch and Pages deployment
├── main.py                # CLI
├── requirements.txt
└── README.md
```

## Supported sources

Source objects use `name`, `platform`, `url`, `enabled`, and `interval_minutes`. Add or remove objects in `config/sources.json`; no Python edits are needed. Platform must be one of `youtube`, `reddit`, `github`, `medium`, `substack`, `website`, `x`, or `tiktok`.

Examples:

```json
{
  "name": "My YouTube channel",
  "platform": "youtube",
  "url": "https://www.youtube.com/feeds/videos.xml?channel_id=UC0000000000000000000000",
  "enabled": true,
  "interval_minutes": 30
}
```

For YouTube, `url` can be a channel RSS URL, a `UC…` channel ID, or a public channel page. The adapter resolves channel pages to a channel ID and then reads YouTube's channel feed.

```json
{"name":"Programming subreddit (legacy RSS)","platform":"reddit","url":"https://www.reddit.com/r/programming/.rss","enabled":false,"interval_minutes":30}
{"name":"Reddit user (legacy RSS)","platform":"reddit","url":"https://www.reddit.com/user/USERNAME/.rss","enabled":false,"interval_minutes":30}
{"name":"Repository commits","platform":"github","url":"https://github.com/OWNER/REPOSITORY/commits/main.atom","enabled":true,"interval_minutes":30}
{"name":"Public GitHub activity","platform":"github","url":"https://github.com/USERNAME.atom","enabled":true,"interval_minutes":60}
{"name":"Medium publication","platform":"medium","url":"https://medium.com/feed/PUBLICATION","enabled":true,"interval_minutes":60}
{"name":"Medium author","platform":"medium","url":"https://medium.com/feed/@USERNAME","enabled":true,"interval_minutes":60}
{"name":"Substack publication","platform":"substack","url":"https://PUBLICATION.substack.com/feed","enabled":true,"interval_minutes":60}
{"name":"Website home page or feed","platform":"website","url":"https://example.org/news","enabled":true,"interval_minutes":60}
```

The YouTube ID above is a format example; replace it with the channel's real ID. The Reddit URLs are legacy examples and are disabled because Reddit ended RSS support; there is no official public subreddit/user replacement. GitHub URLs should be public Atom feed endpoints for a repository or user. GitHub's `.atom` feeds are undocumented and may change. Website URLs can be the feed itself or a page that advertises RSS/Atom in a `<link rel="alternate">` element. The fallback only recognizes common `<article>` / `articleBody` structures; it is not a general-purpose web scraper.

### X and TikTok

The adapter can read a direct feed URL, or a `route_template` on the source. Templates accept `{username}`, `{handle}`, and `{url}`. For example, a route you control could be configured as:

```json
{
  "name": "X profile",
  "platform": "x",
  "url": "https://x.com/handle",
  "route_template": "https://YOUR-RSS-ROUTE/twitter/user/{username}",
  "enabled": true,
  "interval_minutes": 60
}
```

```json
{
  "name": "TikTok profile",
  "platform": "tiktok",
  "url": "https://www.tiktok.com/@handle",
  "route_template": "https://YOUR-RSS-ROUTE/tiktok/user/{handle}",
  "enabled": true,
  "interval_minutes": 60
}
```

The configured route must return RSS or Atom. These examples show the template shape, not guaranteed working services. Current [RSSHub X route documentation](https://docs.rsshub.app/routes/social-media#x-twitter) describes authentication requirements for X routes. Its [TikTok route](https://docs.rsshub.app/routes/social-media#tiktok) is marked with a failed test and anti-crawler behavior; the [route source](https://github.com/DIYgod/RSSHub/blob/master/lib/routes/tiktok/user.ts) includes a WAF challenge workaround, so only use a route if it is available without bypassing controls. No other open-source, unauthenticated route was verified as reliable. RSSHub and other route services are optional; none is bundled or required. This engine does not scrape X/TikTok pages, log in, solve CAPTCHAs, or bypass access controls. If a route is unavailable without those measures, leave that source disabled or remove it. Unit tests mock route responses and do not establish live route availability.

## Configuration settings

The initial `config/sources.json` is valid with an empty source list. The `settings` object supports:

| Setting | Default | Meaning |
| --- | ---: | --- |
| `max_entries_per_feed` | 500 | Most recent entries to include in each XML feed |
| `request_timeout` | 20 | HTTP timeout in seconds |
| `user_agent` | `PersonalRSS/1.0 (+self-hosted RSS reader)` | Sent with public HTTP requests |
| `deduplicate` | `true` | Skip duplicate IDs and canonical URLs |
| `max_retries` | 2 | Retries after the initial request for timeouts, 408/425/429, and 5xx responses |
| `retry_backoff_seconds` | 0.5 | Base for exponential retry delay; `Retry-After` is honored when present |
| `min_request_interval_seconds` | 1.0 | Minimum spacing between requests to one host |
| `max_parallel_sources` | 5 | Maximum sources fetched concurrently |
| `respect_robots_txt` | `true` | Check robots.txt before each URL; denied or failed checks withhold requests, while HTTP 404/410 means no rules are published |
| `public_base_url` | `null` | Optional public site URL; the Pages workflow supplies it at runtime |

Invalid JSON, URLs, route placeholders, settings, and duplicate source slugs produce field-specific errors. Credentials in source URLs are rejected.

## Local installation on Linux

Python 3.12 or newer and Git are required.

```bash
sudo apt update
sudo apt install -y python3 python3-venv git
git clone https://github.com/YOUR-ACCOUNT/my-rss.git
cd my-rss
python3 --version
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Edit `config/sources.json`, then run the commands below. The virtual environment is excluded from Git.

## CLI commands

```bash
python main.py list       # Show configured sources and intervals
python main.py fetch      # Fetch every enabled source and persist history
python main.py generate   # Generate feeds from stored history without HTTP requests
python main.py run        # Fetch sources that are due, then generate every feed
python main.py run --force  # Fetch every enabled source, then generate feeds
python main.py test       # Run the mocked unit test suite
```

All commands accept `--config PATH`, `--data PATH`, and `--output PATH`. `run` also accepts `--force`. Terminal output lists discovered/new/duplicate entries, failures, generated paths, and total run time. Detailed logs are JSON lines. Source errors do not make the aggregation command fail; invalid config or corrupt storage does.

Generated feeds:

- `public/feeds/all.xml`
- `public/feeds/youtube.xml`
- `public/feeds/reddit.xml`
- `public/feeds/github.xml`
- `public/feeds/x.xml`
- `public/feeds/tiktok.xml`
- `public/feeds/websites.xml` (website, Medium, and Substack entries)
- `public/feeds/source-<name-slug>.xml` for each enabled source

Feed items use a compact preview (up to 700 characters), a link back to the original post, and source/author attribution. Preview markup is escaped for RSS/XML and rendered as simple paragraphs in compatible readers; the source article remains available from its link.

## GitHub Actions and Pages deployment

The included workflow runs on pushes to `master`, at minutes 7 and 37 of each hour, and on manual execution. It runs tests, fetches due sources, commits `data/entries.json`, and publishes the `public/` directory as a Pages artifact. It uses a workflow concurrency group so two publisher runs cannot overlap. The committed JSON file is canonical history; no Actions cache is used as storage. The standard Actions runners and Pages are free for this setup when the repository is public.

### Complete deployment walkthrough

1. Create a **public** GitHub repository, for example `my-rss`. A GitHub Free account needs a public repository for Pages. The site and history file will be public.
2. From this project folder, initialize and push the default branch (replace the account and branch names):

   ```bash
   git init -b master
   git add .
   git commit -m "Build personal RSS engine"
   git remote add origin https://github.com/YOUR-ACCOUNT/my-rss.git
   git push -u origin master
   ```

3. On GitHub, open **Settings → Pages**. Under **Build and deployment**, set **Source** to **GitHub Actions**. GitHub's [Pages Actions publishing guide](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site) describes this source setting.
4. Open **Settings → Actions → General → Workflow permissions** and enable **Read and write permissions**. The workflow needs `contents: write` only to commit `data/entries.json`; its Pages publishing permissions are limited to `pages: write` and `id-token: write`.
5. Add real public sources to `config/sources.json` and push the change to `master`. Review your source list and history first: both are visible in a public repository.
6. Push the source list change to `master`; that push starts the first deployment. You can also open **Actions → Fetch and publish RSS feeds → Run workflow**, choose `master`, and leave **force** enabled to fetch every source immediately. The workflow validates the project, fetches sources, saves history, then deploys the site.
7. Wait for the job to finish. In **Settings → Pages**, click **Visit site**. The feed URLs are:

   ```text
   https://YOUR-ACCOUNT.github.io/my-rss/feeds/all.xml
   https://YOUR-ACCOUNT.github.io/my-rss/feeds/youtube.xml
   https://YOUR-ACCOUNT.github.io/my-rss/feeds/websites.xml
   ```

   If the repository is the account's `YOUR-ACCOUNT.github.io` user-site repository, omit `/my-rss` from the URLs. `configure-pages` supplies the correct Pages base URL to the feed generator.

8. Subscribe to one of the URLs in a feed reader. The workflow runs automatically every 30 minutes; `interval_minutes` can delay a source longer, while smaller values still follow the workflow's 30-minute cadence. Scheduled Actions can be delayed during GitHub load, and GitHub may disable schedules in public repositories that have had no activity for 60 days. See [scheduled workflow behavior](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule).

If your default branch is protected, allow the workflow's `GITHUB_TOKEN` to update `data/entries.json`, or the persistence step will fail. The workflow does not commit generated XML; it regenerates files and deploys the static artifact on every run.

## Subscribe in Thunderbird or another reader

In Thunderbird, create a **Feed Account** from **File → New → Feed Account**. Select that account, open **Manage subscriptions**, paste a full feed URL such as `https://YOUR-ACCOUNT.github.io/my-rss/feeds/all.xml` into **Feed URL**, and click **Add**. Thunderbird will validate it and create a folder for the subscription. See [Thunderbird's feed subscription guide](https://support.mozilla.org/en-US/kb/how-subscribe-news-feeds-and-blogs).

Other RSS readers use the same public URL: choose **Add feed** or **Subscribe**, paste the feed URL, and save. No account or credentials are needed to read the public feed.

## Tests and XML validation

Tests use mocked HTTP responses and do not depend on or establish live platform availability:

```bash
python main.py test
# Or:
python -m pytest -q
```

The suite covers normalization, duplicate handling, storage persistence, scheduler intervals, RSS/Atom adapters, website discovery and HTML fallback, retry/error behavior, robots.txt, RSS XML, CLI execution, and workflow configuration. Feed output is also parsed as XML before it is written.

## Known limitations

- **X:** X has no dependable unauthenticated profile feed exposed by this project. Current RSSHub route documentation lists authentication configuration for X. The adapter only reads a direct RSS/Atom URL or user-configured route. It never collects or stores an X login, cookie, token, or password.
- **Reddit:** Reddit ended public RSS feed support on November 13, 2026. Its official [changelog](https://support.reddithelp.com/hc/en-us/articles/54353370049684-Changelog-October-8-2026) says there is no replacement for RSS feeds outside communities you moderate. The adapter reports 404 and “Not Found” responses instead of treating them as successful empty feeds. It does not use Reddit's changing or restricted API.
- **TikTok:** TikTok has no stable native RSS profile endpoint. RSSHub documents a route, but marks it as anti-crawler/unstable; upstream behavior may change or stop returning items. This adapter only reads the output of a configured public RSS/Atom route. It does not solve challenges or scrape profile HTML.
- **Website fallback:** HTML structures vary. Pages with JavaScript-only content, no advertised feed, and no recognizable `<article>` markup will fail cleanly. Prefer the site's own RSS/Atom URL when available.
- **Publisher limits:** GitHub schedule starts may be delayed, RSS sources may rate-limit, and public Pages availability/usage limits are controlled by GitHub. This is a static feed publisher, not a real-time service.
- **History growth:** All collected entries are preserved, while each published feed is capped by `max_entries_per_feed`. `data/entries.json` and repository history grow over time; inspect repository size periodically. Removing a source stops future collection but does not erase its historical items.

## Troubleshooting

- **`Invalid source configuration`:** Follow the field name in the error. Ensure `platform` is one of the listed values, URLs use HTTP(S), route placeholders are one of `{username}`, `{handle}`, `{url}`, and source names produce unique slugs.
- **No source processed by `run`:** Its stored `last_fetched` time may be newer than `interval_minutes`. Run `python main.py fetch` or `python main.py run --force` to fetch immediately.
- **Source failed with HTTP 403/404/429:** Check the source URL and its public accessibility. A robots.txt denial is respected. For rate limits, increase that source's interval. `Retry-After` is honored where provided.
- **YouTube page could not be resolved:** Use a channel ID or the direct channel feed URL. Some channel pages may change their HTML metadata.
- **No website entries:** Configure the site's advertised feed URL directly. The HTML fallback intentionally supports only common static article markup.
- **X/TikTok route returns non-feed content:** Confirm the route responds publicly with RSS/Atom. If the route requires authentication, CAPTCHA solving, or access-control bypass, it is unsupported by this project.
- **Pages deployment fails:** Confirm Pages source is set to GitHub Actions, workflow permissions allow content writes, the job is running from the intended default branch, and branch protection permits the history commit.
- **Thunderbird rejects a URL:** Open it in a browser and confirm it serves RSS/Atom XML, not the landing page. Use the `/feeds/...xml` URL, not the Pages home URL.
