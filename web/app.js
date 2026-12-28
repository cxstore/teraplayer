const tg = window.Telegram.WebApp, $ = id => document.getElementById(id);
tg.ready(); tg.expand(); lucide.createIcons();
let data, hls, busy = false, lastLink = "", retried = false;
const say = (text, bad) => { $("msg").textContent = text; $("msg").className = bad ? "error" : ""; };
const valid = v => v.length < 2000 && /^https?:\/\/\S+\.\S+$/i.test(v);
function setBusy(on, label) {
  busy = on; const b = $("watch"); b.disabled = on; b.classList.toggle("loading", on);
  b.innerHTML = `<i data-lucide="${on ? "loader-circle" : "play"}"></i><span>${label || "Watch Videos"}</span>`;
  lucide.createIcons();
}
// Config and SDK are loaded ahead of time: a popup must open right after the tap
async function prepare() {
  const c = await (await fetch("/config", { cache: "no-store" })).json();
  if (!c.adOn) return null;
  const name = `show_${c.zone}`;
  if (!window[name]) await new Promise((ok, fail) => {
    const el = document.createElement("script");
    el.src = "https://libtl.com/sdk.js"; el.dataset.zone = c.zone; el.dataset.sdk = name;
    el.onload = ok; el.onerror = () => { el.remove(); fail(); };
    document.head.append(el);
  });
  return name;
}
let ready = prepare().catch(() => false);
async function showAd() {
  let name = await ready;
  if (name === false) name = await prepare();
  ready = prepare().catch(() => false); // picks up admin changes for the next tap
  if (!name) return "";
  await window[name](); // Monetag Rewarded Interstitial: timed banner with a close button
  return "Ad closed.";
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
  const raw = $("link").value.trim(), link = raw.match(/https?:\/\/\S+/i)?.[0] || raw;
  if (!valid(link)) return say("Paste a full link starting with http.", true);
  setBusy(true, "Loading ad"); say("");
  let note;
  try { note = await showAd(); }
  catch {
    setBusy(false);
    return say("The ad did not play. Try again shortly.", true);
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
  } catch (e) {
    const why = e.name === "TimeoutError" ? "Request timed out." : e.message || "Network error.";
    if (!$("join").children.length) { $("link").value = ""; $("link").focus(); why && say(`${why} Send the video link again.`, true); }
    else say(why, true);
  }
  setBusy(false);
};
$("download").onclick = async () => {
  if (busy || !data?.download) return;
  const item = data, btn = $("download");
  busy = true; btn.disabled = true; say("Loading ad…");
  try {
    await showAd();
    if (tg.isVersionAtLeast("8.0")) tg.downloadFile({ url: item.download, file_name: item.title },
      ok => say(ok ? "Download requested." : "Download cancelled.", !ok));
    else tg.openLink(item.download);
  } catch { say("The ad did not play, so the download did not start. Try again.", true); }
  busy = false; btn.disabled = false;
};
document.querySelectorAll("[data-q]").forEach(b => b.onclick = () => {
  document.querySelectorAll("[data-q]").forEach(x => x.classList.toggle("on", x === b));
  load(data.fast[b.dataset.q], true);
});
