import asyncio, hashlib, hmac, json, logging, os, re, secrets, time
from urllib.parse import parse_qsl, quote, unquote, urlparse, urljoin
from base64 import urlsafe_b64encode
from cryptography.fernet import Fernet, InvalidToken
from pymongo import AsyncMongoClient
from aiohttp import web, ClientSession, ClientTimeout
from telegram import Update, InlineKeyboardButton as Btn, InlineKeyboardMarkup, WebAppInfo, error
from telegram.ext import Application, CommandHandler, CallbackQueryHandler

BOT_TOKEN = os.environ["BOT_TOKEN"]
WEBAPP_URL = os.environ["WEBAPP_URL"].rstrip("/")
ADMINS = {int(x) for x in os.environ["ADMIN_IDS"].split(",")}
API = os.getenv("TERABOX_API", "https://downloader.froxtdevil.workers.dev/teraboxv3")
TTL = 1800  # video links die after 30 minutes
box = Fernet(urlsafe_b64encode(hashlib.sha256(BOT_TOKEN.encode()).digest()))

cfg = {"ad_on": True, "zone": os.getenv("MONETAG_ZONE_ID", ""), "maint": False, "proxy": False, "channels": []}
tg = None
API_HOST = urlparse(API).hostname
busy = set()
slots = asyncio.Semaphore(2)

def err(msg, status=400):
    return web.json_response({"error": msg}, status=status)

def user_id(init_data):
    data = dict(parse_qsl(init_data))
    sig = data.pop("hash", "")
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(hmac.new(key, check.encode(), hashlib.sha256).hexdigest(), sig):
        return None
    if time.time() - int(data.get("auth_date", 0)) > 86400:
        return None
    return json.loads(data["user"])["id"]

def valid_link(url):  # any web link: the API decides whether it has a video
    p = urlparse(url)
    return p.scheme in ("http", "https") and bool(p.hostname) and len(url) < 2000

def safe(url):
    return url if isinstance(url, str) and url.startswith("https://") \
        and urlparse(url).hostname == API_HOST else None

class Memory:  # used without MONGO_URI: everything resets on restart
    def __init__(self): self.d = {}
    async def find_one(self, q, *_): return self.d.get(q["_id"])
    async def replace_one(self, q, doc, **_): self.d[q["_id"]] = doc
    async def update_one(self, q, u, **_):
        new = q["_id"] not in self.d
        doc = self.d.setdefault(q["_id"], {"_id": q["_id"]})
        if new: doc.update(u.get("$setOnInsert", {}))
        doc.update(u.get("$set", {}))
        for k, v in u.get("$inc", {}).items(): doc[k] = doc.get(k, 0) + v
    async def count_documents(self, _): return len(self.d)
    async def find(self, q):
        for doc in list(self.d.values()):
            if all(doc.get(k) == v for k, v in q.items()): yield doc

if os.getenv("MONGO_URI"):
    db = AsyncMongoClient(os.environ["MONGO_URI"])["terabox"]
else:
    db = type("DB", (), {})()
    db.cfg, db.users = Memory(), Memory()

def channel(text):  # "@name" or "-100123|https://t.me/+invite"
    cid, _, url = text.strip().partition("|")
    if cid.startswith("https://t.me/"): cid = "@" + cid.rstrip("/").split("/")[-1]
    return {"id": cid if cid.startswith("@") else int(cid), "url": url or f"https://t.me/{cid[1:]}"}

def wrap(url, title=""):
    return box.encrypt(json.dumps([url, title]).encode()).decode()

def unwrap(token):
    try:
        return json.loads(box.decrypt(token.encode(), ttl=TTL))
    except InvalidToken:
        raise web.HTTPGone(text="Link expired. Process the video again.")

def media(url):
    if not url: return None
    if not cfg["proxy"]: return url  # direct from API: no Render bandwidth
    ext = ".m3u8" if ".m3u8" in unquote(url) else ""
    return f"{WEBAPP_URL}/m/{wrap(url)}{ext}"

async def save():
    await db.cfg.replace_one({"_id": 1}, {"_id": 1, **cfg}, upsert=True)

async def touch(uid):
    await db.users.update_one({"_id": uid}, {"$setOnInsert": {"blocked": False}}, upsert=True)
    return (await db.users.find_one({"_id": uid}))["blocked"]

async def missing(uid):
    out = []
    for c in cfg["channels"]:
        try:
            m = await tg.bot.get_chat_member(c["id"], uid)
            if m.status in ("member", "administrator", "creator") or getattr(m, "is_member", False):
                continue
        except error.TelegramError:
            logging.warning("Join check failed for %s", c["id"])
        out.append(c["url"])
    return out

async def proxy(req):
    url = unwrap(req.match_info["token"].removesuffix(".m3u8"))[0]
    h = {"Range": req.headers["Range"]} if "Range" in req.headers else {}
    async with req.app["http"].get(url, headers=h, timeout=ClientTimeout(total=None, sock_read=60)) as up:
        if up.status not in (200, 206):
            return web.Response(status=502)
        first = await up.content.read(65536)
        if first.lstrip().startswith(b"#EXTM3U"):
            text = (first + await up.content.read()).decode()
            link = lambda u: media(urljoin(str(up.url), u))
            lines = [re.sub(r'URI="([^"]+)"', lambda m: f'URI="{link(m[1])}"', l) if l.startswith("#")
                     else link(l) if l.strip() else l for l in text.splitlines()]
            return web.Response(text="\n".join(lines), content_type="application/vnd.apple.mpegurl")
        keep = ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges")
        res = web.StreamResponse(status=up.status, headers={k: up.headers[k] for k in keep if k in up.headers})
        await res.prepare(req)
        while first:
            await res.write(first)
            first = await up.content.read(65536)
        return res

async def resolve(req):
    uid = user_id(req.headers.get("X-Init-Data", ""))
    if not uid:
        return err("Open this app from the Telegram bot again.", 401)
    if await touch(uid): return err("You are blocked.", 403)
    if cfg["maint"] and uid not in ADMINS: return err("Under maintenance. Try later.", 503)
    if join := await missing(uid):
        return web.json_response({"error": "Join the channels, then try again.", "join": join}, status=403)
    try:
        link = str((await req.json())["url"]).strip()
    except Exception:
        return err("Send a TeraBox link.")
    if not valid_link(link):
        return err("Send a full link starting with http.")
    if uid in busy:
        return err("Your previous link is still processing.", 429)
    busy.add(uid)
    try:
        tries = [link]
        if found := re.search(r"/s/([\w-]+)", link):  # mirror domains: retry as terabox.com
            tries.append(f"https://www.terabox.com/s/{found[1]}")
        for attempt in dict.fromkeys(tries):
            async with req.app["http"].get(API, params={"url": attempt}) as r:
                d = await r.json(content_type=None) if r.status == 200 else None
            if isinstance(d, dict) and d.get("status") == "success":
                break
    except asyncio.TimeoutError:
        return err("The video service timed out. Try again.", 504)
    except Exception:
        logging.warning("API request failed", exc_info=True)
        return err("The video service is unavailable. Try again.", 502)
    finally:
        busy.discard(uid)
    if not isinstance(d, dict) or d.get("status") != "success":
        return err("No video was found for this link.", 502)
    f = (d.get("files") or [{}])[0]
    get = lambda k: d.get(k) or f.get(k)
    stream = safe(get("stream_url"))
    if not stream:
        return err("The service returned no playable stream.", 502)
    title = get("title") or "video.mp4"
    dl = safe(get("download_url"))
    await db.cfg.update_one({"_id": 2}, {"$inc": {"videos": 1}}, upsert=True)
    fast = get("fast_stream_url") or {}
    return web.json_response({
        "title": title, "size": get("size"), "thumbnail": media(safe(get("thumbnail"))),
        "stream": media(stream), "fast": {q: media(safe(fast.get(q))) for q in ("360p", "480p")},
        "download": f"{WEBAPP_URL}/dl/{wrap(dl, title)}" if dl else None,
        "count": len(d.get("files") or [])})

async def download(req):
    url, title = unwrap(req.match_info["token"])
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", title)[:150]
    if not name.lower().endswith(".mp4"):
        name += ".mp4"
    headers = {"Content-Type": "video/mp4",
               "Content-Disposition": f"attachment; filename=\"video.mp4\"; filename*=UTF-8''{quote(name)}",
               "Access-Control-Allow-Origin": "https://web.telegram.org"}
    async with slots:
        proc = None
        async with req.app["http"].get(url, timeout=ClientTimeout(total=None, sock_read=60)) as up:
            if up.status != 200:
                return web.Response(status=502, text="Download failed. Process the link again.")
            first = await up.content.read(65536)
            playlist = first.lstrip().startswith(b"#EXTM3U")
            if playlist:  # HLS is not an MP4: remux it with ffmpeg
                proc = await asyncio.create_subprocess_exec(
                    "ffmpeg", "-v", "error", "-protocol_whitelist", "https,tls,tcp,crypto",
                    "-allowed_extensions", "ALL", "-i", url, "-c", "copy", "-bsf:a", "aac_adtstoasc",
                    "-movflags", "frag_keyframe+empty_moov", "-f", "mp4", "pipe:1",
                    stdout=asyncio.subprocess.PIPE)
                src = proc.stdout
                first = await src.read(65536)
            else:
                src = up.content
                if "text" in up.content_type or "json" in up.content_type:
                    first = b""
            if not first:
                if proc: await proc.wait()
                return web.Response(status=502, text="This video could not be downloaded.")
            res = web.StreamResponse(headers=headers)
            await res.prepare(req)
            try:
                while first:
                    await res.write(first)
                    first = await src.read(65536)
                if proc and await proc.wait():
                    raise ConnectionError("ffmpeg failed")  # abort, never pass off a partial file
                await res.write_eof()
            finally:
                if proc and proc.returncode is None:
                    proc.kill()
            return res

async def start(update: Update, _):
    uid = update.effective_user.id
    if await touch(uid): return
    if cfg["maint"] and uid not in ADMINS:
        return await update.message.reply_text("Bot is under maintenance. Please try again later.")
    rows = [[Btn(f"Join channel {i}", url=u)] for i, u in enumerate(await missing(uid), 1)]
    rows.append([Btn("Open Mini App", web_app=WebAppInfo(WEBAPP_URL + "/"))])
    await update.message.reply_text("Welcome. Paste a TeraBox link in the app. Join any listed channels first.",
                                    reply_markup=InlineKeyboardMarkup(rows))

async def panel():
    users = await db.users.count_documents({})
    stats = await db.cfg.find_one({"_id": 2}) or {}
    chans = ", ".join(str(c["id"]) for c in cfg["channels"]) or "none"
    text = (f"Admin panel\nUsers: {users}\nVideos: {stats.get('videos', 0)}\nMonetag zone: {cfg['zone'] or 'not set'}\n"
            f"Channels: {chans}\n\n/addchannel @name (private: id invite_link)\n/delchannel id\n/setad zoneId\n"
            "/block userId\n/unblock userId\n/broadcast (reply to a message)")
    kb = [[Btn(f"Ad: {'ON' if cfg['ad_on'] else 'OFF'}", callback_data="ad_on")],
          [Btn(f"Maintenance: {'ON' if cfg['maint'] else 'OFF'}", callback_data="maint")],
          [Btn(f"Hide API (uses Render data): {'ON' if cfg['proxy'] else 'OFF'}", callback_data="proxy")]]
    return text, InlineKeyboardMarkup(kb)

async def toggle(update: Update, _):
    q = update.callback_query
    if q.from_user.id not in ADMINS: return await q.answer()
    cfg[q.data] = not cfg[q.data]
    await save(); await q.answer()
    text, kb = await panel()
    await q.edit_message_text(text, reply_markup=kb)

async def broadcast(src, bot, chat):
    sent = 0
    async for u in db.users.find({"blocked": False}):
        try:
            await bot.copy_message(u["_id"], src.chat_id, src.message_id); sent += 1
        except error.RetryAfter as e:
            await asyncio.sleep(getattr(e.retry_after, "total_seconds", lambda: e.retry_after)())
        except error.TelegramError:
            pass
        await asyncio.sleep(0.05)
    await bot.send_message(chat, f"Broadcast sent to {sent} users.")

async def admin(update: Update, ctx):
    msg = update.effective_message
    if update.effective_user.id not in ADMINS: return
    cmd, a = msg.text.split()[0][1:].split("@")[0], ctx.args
    try:
        if cmd == "admin":
            text, kb = await panel()
            return await msg.reply_text(text, reply_markup=kb)
        if cmd == "broadcast":
            if not msg.reply_to_message: return await msg.reply_text("Reply to a message with /broadcast")
            ctx.application.create_task(broadcast(msg.reply_to_message, ctx.bot, msg.chat_id))
            return await msg.reply_text("Broadcast started.")
        if cmd == "addchannel":
            cid = a[0] if a[0].startswith("@") else int(a[0])
            url = a[1] if len(a) > 1 else f"https://t.me/{a[0].lstrip('@')}"
            me = await ctx.bot.get_chat_member(cid, ctx.bot.id)
            if me.status != "administrator" or not url.startswith("https://t.me/"):
                return await msg.reply_text("Make the bot a channel admin and give a t.me link.")
            cfg["channels"] = [c for c in cfg["channels"] if c["id"] != cid] + [{"id": cid, "url": url}]
        elif cmd == "delchannel":
            cfg["channels"] = [c for c in cfg["channels"] if str(c["id"]) != a[0]]
        elif cmd == "setad":
            cfg["zone"] = str(int(a[0]))
        else:
            await db.users.update_one({"_id": int(a[0])}, {"$set": {"blocked": cmd == "block"}}, upsert=True)
        await save()
        await msg.reply_text("Saved.")
    except (IndexError, ValueError):
        await msg.reply_text("Wrong format. See /admin")
    except error.TelegramError as e:
        await msg.reply_text(f"Telegram error: {e.message}")

async def lifecycle(app):
    global tg
    app["http"] = ClientSession(timeout=ClientTimeout(total=45))
    cfg.update(await db.cfg.find_one({"_id": 1}, {"_id": 0}) or {})
    if os.getenv("CHANNELS"):
        cfg["channels"] = [channel(c) for c in os.environ["CHANNELS"].split(",") if c.strip()]
    tg = Application.builder().token(BOT_TOKEN).build()
    tg.add_handler(CommandHandler("start", start))
    tg.add_handler(CommandHandler(["admin", "addchannel", "delchannel", "setad", "block", "unblock", "broadcast"], admin))
    tg.add_handler(CallbackQueryHandler(toggle, pattern="^(ad_on|maint|proxy)$"))
    await tg.initialize(); await tg.start(); await tg.updater.start_polling()
    yield
    await tg.updater.stop(); await tg.stop(); await tg.shutdown()
    await app["http"].close()

async def index(_): return web.FileResponse("web/index.html", headers={"Cache-Control": "no-store"})
async def config(_): return web.json_response({"adOn": cfg["ad_on"] and cfg["zone"].isdigit(), "zone": cfg["zone"]})
async def health(_): return web.Response(text="ok")

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)  # keeps the bot token out of logs
app = web.Application(client_max_size=4096)
app.add_routes([web.get("/", index), web.get("/config", config), web.get("/health", health), web.get("/m/{token}", proxy), web.post("/api/resolve", resolve),
                web.get("/dl/{token}", download), web.static("/static", "web")])
app.cleanup_ctx.append(lifecycle)
web.run_app(app, port=int(os.getenv("PORT", 8080)), access_log=None)
