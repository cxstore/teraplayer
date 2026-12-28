# TeraBox Mini App

## Setup
1. @BotFather: create a bot (use a new one, one token can only be polled once).
2. Monetag: add your Telegram Mini App and copy the main SDK zone ID (MONETAG_ZONE_ID).
3. Optional (skip to use env only, set CHANNELS): MongoDB Atlas: create a free cluster, allow access from 0.0.0.0/0, copy the URI (use a strong password).
4. Render: push to GitHub, New Web Service, Docker, Free. Add variables from `.env.example`, deploy, set `WEBAPP_URL`, redeploy.
5. UptimeRobot: add an HTTP monitor for `https://your-app.onrender.com/health`, every 5 minutes.
6. Send /admin to the bot. Add the bot as admin in force-join channels first.

`ADMIN_IDS`: your numeric Telegram ID (comma separated for more).

## Behaviour
- No video is written to disk. Links expire after 30 minutes.
- /admin "Hide API": OFF (default) streams straight from the API, so users can see its URL. ON proxies through Render and uses your bandwidth. Downloads always use Render.
- Ads use Monetag Rewarded Interstitial.
- The ad gate runs in the browser.
