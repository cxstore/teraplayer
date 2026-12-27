const tg = window.Telegram.WebApp, $ = id => document.getElementById(id);
tg.ready(); tg.expand(); lucide.createIcons();
let ad, data, hls, busy = false, lastLink = "", retried = false;
const say = (text, bad) => { $("msg").textContent = text; $("msg").className = bad ? "error" : ""; };
const valid = v => { try { const u = new URL(v);
  return u.protocol === "https:" && /(^|\.)(1024)?(tera(box(app)?|sharelink)?)\.com$/.test(u.hostname)
    && (u.pathname.includes("/s/") || u.searchParams.has("surl")); } catch { return false; } };
function setBusy(on, label) {
  busy = on; const b = $("watch"); b.disabled = on; b.classList.toggle("loading", on);
  b.innerHTML = `<i data-lucide="${on ? "loader-circle" : "play"}"></i><span>${label || "Watch Videos"}</span>`;
  lucide.createIcons();
}
async function showAd() {
    const c = await (await fetch("/config", { cache: "no-store" })).json();
  if (!c.adOn) return "";
  if (ad?.id !== c.blockId) ad = { id: c.blockId, c: window.Adsgram.init({ blockId: c.blockId }) };
  await ad.c.show();
  // Interstitial resolves on skip/close too, so never claim "completed" for it
  return ad.id.startsWith("int-") ? "Ad closed." : "Ad watched.";
}
async function resolve(link) {
  const r = await fetch("/api/resolve", { method: "POST", signal: AbortSignal.timeout(50000),
    headers: { "Content-Type": "application/json", "X-Init-Data": tg.initData },
    body: JSON.stringify({ url: link }) });
  const j = await r.json().catch(() => ({}));
  $("join").replaceChildren(...(j.join || []).map((u, i) => {
    const b = document.createElement("button"); b.textContent = `Join channel ${i + 1}`;
    b.onclick = () => tg.openTelegramLink(u); return b; }));
  if (!r.ok) throw new Error(j.error || "Server error. Try again.");
  return j;
}
function load(url, autoplay) {
  const v = $("video"), at = v.currentTime;
  if (hls) hls.destroy(); hls = null;
  const isHls = decodeURIComponent(url).includes(".m3u8");
  if (isHls && window.Hls?.isSupported()) {
    hls = new Hls({ startPosition: at || -1 });
    hls.on(Hls.Events.ERROR, (_, e) => e.fatal && expired());
    hls.loadSource(url); hls.attachMedia(v);
  } else {
    v.src = url;
    if (at) v.addEventListener("loadedmetadata", () => v.currentTime = at, { once: true });
  }
  if (autoplay) v.play().catch(() => {});
}
async function expired() {
  if (retried) return say("Playback failed. Press Watch Videos to get a new link.", true);
  retried = true; say("Refreshing the stream link…");
  try { data = await resolve(lastLink); load(data.stream); say("Stream refreshed."); }
  catch (e) { say(e.message, true); }
}
$("video").onerror = () => { if (!hls && data) expired(); };
$("paste").onclick = () => {
  const put = t => t ? ($("link").value = t.trim()) : say("Long-press the box to paste.", true);
  if (navigator.clipboard?.readText) navigator.clipboard.readText().then(put).catch(() => put(""));
  else put("");
};
$("watch").onclick = async () => {
  if (busy) return;
  const link = $("link").value.trim();
  if (!valid(link)) return say("Enter a valid TeraBox share link.", true);
  setBusy(true, "Loading ad"); say("");
  let note;
  try { note = await showAd(); }
  catch (r) {
    setBusy(false);
    return say(r?.error === false ? "Ad skipped. Watch it to continue." : "No ad is available right now. Try again shortly.", true);
  }
  setBusy(true, "Getting video"); say(note);
  try {
    data = await resolve(link); lastLink = link; retried = false;
    $("result").hidden = false; $("title").textContent = data.title;
    $("size").textContent = data.size || "Size unknown";
    $("download").hidden = !data.download;
    document.querySelectorAll("[data-q]").forEach(b => { b.disabled = !data.fast[b.dataset.q]; b.classList.remove("on"); });
    const v = $("video"); v.removeAttribute("src"); v.load(); v.poster = data.thumbnail || "";
    load(data.stream);
    clearTimeout(window.timer);
    window.timer = setTimeout(() => {
      if (hls) hls.destroy(); hls = null; data = null;
      $("video").removeAttribute("src"); $("video").load(); $("result").hidden = true;
      say("This video was removed after 30 minutes. Process the link again.", true);
    }, 30 * 60 * 1000);
    say(data.count > 1 ? `Showing the first of ${data.count} files.` : "Video ready.");
  } catch (e) { say(e.name === "TimeoutError" ? "Request timed out." : e.message || "Network error.", true); }
  setBusy(false);
};
$("download").onclick = () => {
  if (tg.isVersionAtLeast("8.0")) tg.downloadFile({ url: data.download, file_name: data.title },
    ok => say(ok ? "Download requested." : "Download cancelled.", !ok));
  else tg.openLink(data.download);
};
document.querySelectorAll("[data-q]").forEach(b => b.onclick = () => {
  document.querySelectorAll("[data-q]").forEach(x => x.classList.toggle("on", x === b));
  load(data.fast[b.dataset.q], true);
});
