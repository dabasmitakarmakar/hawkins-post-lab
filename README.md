# Hawkins Post Lab (24/7 Autonomous LinkedIn Bot Engine)

Your 8-bot Stranger Things LinkedIn dashboard and overnight runner ($0/month on GitHub Actions + Google AI Studio + Make.com).

## 5-Minute Baby-Words Setup

### Step 1: Create your 2-block Make.com LinkedIn Bridge (Free)
1. Sign up for a free account at **make.com** and click **Create a new scenario**.
2. Block 1: Search **Webhooks** -> pick **Custom webhook** -> click **Add** -> copy the Webhook URL it gives you.
3. Block 2: Click the `+` next to the webhook -> search **LinkedIn** -> pick **Create a Text Post** (or **Create an Image Post** if you want Lucas's `latest-visual.png` attached!) -> click **Sign in with LinkedIn**.
4. Map the `post_text` field from the webhook into LinkedIn's Content box (and `visual_url` if using an Image Post).
5. Turn the scenario **ON** (bottom-left toggle).

### Step 2: Upload these files to a Public GitHub Repository
1. Go to **github.com** -> click **+ > New repository** -> name it `hawkins-post-lab` -> choose **Public** -> click **Create repository**.
2. Upload all files from this ZIP (`index.html`, `run_pipeline.py`, `my-notes.json`, `history.json`, `README.md`, and `.github/workflows/auto-post.yml`).
3. Edit `my-notes.json` to put your real GitHub username in `github_pages_base_url` and your LinkedIn handle in `brand_handle`.

### Step 3: Put your 2 secret keys in GitHub's Safe
1. Go to **Settings > Secrets and variables > Actions > New repository secret**.
2. Add `GEMINI_API_KEY` = your Google AI Studio free API key.
3. Add `LINKEDIN_WEBHOOK_URL` = your Make.com Webhook URL from Step 1.
   - Paste it as **plain text only**, e.g. `https://hook.eu2.make.com/abc123`. No brackets, quotes or `[link](link)` formatting.
4. (Optional) Under **Variables**, add `GEMINI_MODELS` (comma separated, e.g. `gemini-3.8-flash,gemini-3.5-flash-lite`) to change which Gemini models are tried, in order.

### Step 4: Turn on Write Permissions & Your Free Website
1. Go to **Settings > Actions > General > Workflow permissions** -> pick **Read and write permissions** -> click **Save**.
2. Go to **Settings > Pages** -> under **Branch**, pick `main` and `/ (root)` -> click **Save**.

### Step 5: Test Once, Then Go to Sleep
1. Open the **Actions** tab -> click **Hawkins Post Lab Auto-Runner** -> click **Run workflow**.
2. Leave `dry_run` as `true` for your first test so you can check the Morning Briefing and `latest-visual.png` before going live.
3. Every day at **9:30 PM Bangladesh Time (10:30 AM US East / 7:30 AM US West)**, the 8 bots wake up automatically, write a zero-em-dash post, render Lucas's photo card, and publish via Make.com while you sleep!

## Troubleshooting

- **`unknown url type: [https`**: your `LINKEDIN_WEBHOOK_URL` secret was saved with brackets around it. Delete the secret and re-add it as the bare `https://hook...` URL. (The script now cleans this up automatically, but a clean secret is safest.)
- **`TimeoutError` or `HTTP 503 ... high demand`**: Gemini is overloaded. The script now retries every model for up to 4 rounds with waits in between before giving up.
- **Image post shows an old picture**: the webhook now sends a `raw.githubusercontent.com` link to the exact image committed in this run, so it is never stale.

## Lucas visuals: using your own Canva designs

Design a 1080x1350 background in Canva (texture, props, lighting: everything except the text and your photo), export it as PNG and upload it to `templates/` with one of these names. Lucas then uses it instead of the built-in scene and adds the headline, photo and notes on top:

| Style | File name | Keep this area empty for text |
|---|---|---|
| Emerald spotlight | `canva_emerald_spotlight.png` | top 40% (headline) and bottom-centre (your photo) |
| Cutting mat scrapbook | `canva_cutting_mat.png` | left 75%, from 25% to 90% down |
| Retro CRT | `canva_retro_crt.png` | a monitor screen at roughly x 315-835, y 310-790 |
| Editorial poster | `canva_editorial_poster.png` | lower half (headline strips) |

Fonts can be changed in `my-notes.json`, e.g. `"fonts": {"black": "Coolvetica Heavy.otf"}` (roles: black, extrabold, semibold, regular, serif, script).

## Posting on time (Make.com trigger)

GitHub's free scheduler often starts runs many hours late. For an exact posting time, let Make.com start the run:

1. **GitHub token:** github.com > your photo > Settings > Developer settings > Personal access tokens > **Fine-grained tokens** > Generate new token. Repository access: **Only select repositories** > `hawkins-post-lab`. Permissions: **Actions: Read and write**. Copy the token.
2. **Make.com:** Create a new scenario. Add **HTTP > Make a request**:
   - URL: `https://api.github.com/repos/dabasmitakarmakar/hawkins-post-lab/actions/workflows/auto-post.yml/dispatches`
   - Method: `POST`
   - Headers: `Authorization` = `Bearer YOUR_TOKEN`, `Accept` = `application/vnd.github+json`, `User-Agent` = `hawkins-post-lab`
   - Body type: Raw, Content type: JSON, Request content: `{"ref":"main","inputs":{"dry_run":"false"}}`
3. Click the clock under the module: **Every day**, at the time you want (e.g. 21:15), and check the scenario time zone is **Asia/Dhaka** (Make > profile > Time zone). Save and turn the scenario ON.

The GitHub schedule stays on as a backup. If it fires late after a post has already gone out (within 20 hours), it skips itself, so you never get two posts in a day.

## How Mike picks topics

Mike picks the topic lane used longest ago (10 lanes in `CORE_PILLARS`), rotates 8 post formats, and shows Gemini the last 15 published posts (`recent_posts` in `history.json`) so it does not repeat topics, examples or openings. Eleven rejects posts that open with "Most ..." or copy a recent opening line. Add your own wins, mistakes and discoveries to `notes` in `my-notes.json` to give Mike real stories to use.
