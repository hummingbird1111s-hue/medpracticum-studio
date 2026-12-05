#!/usr/bin/env python3
"""
MedPracticum Studio: tour recorder (FILE 2 of the tour system)

Records the REAL site with a real browser, speaks the narration from the script file,
and joins both into one short MP4 per chapter, for a phone-size and a desktop-size
version.

  English : free voice from edge-tts, narration from tour/script.py
  en-NG   : free voice from edge-tts (en-NG-EzinneNeural),
            same script and pipeline as English   (use --lang en-NG)
  twi     : pre-generated WAVs in OUT/twi/audio/, narration from tour/script_twi.py
            (use --lang twi)

SETUP (once)
    pip install playwright edge-tts
    python -m playwright install chromium
    # ffmpeg and ffprobe must be on your PATH  (Windows: winget install ffmpeg)

RUN  (from the project root)
    python tour/record_tour.py --base-url http://127.0.0.1:8000 --headed
    python tour/record_tour.py --base-url http://127.0.0.1:8000 --devices phone
    python tour/record_tour.py --base-url ... --chapters welcome,register   (re-record a few)
    python tour/record_tour.py --base-url ... --lang en-NG
    python tour/record_tour.py --base-url ... --lang twi

WHAT IT DOES
  * A run that includes the "register" chapter (or any full run) creates a FRESH demo
    student with random details and starts from a clean session. The username starts
    with "tour" and is saved in OUT/account_<device>.json so you can delete it later.
  * A partial run without "register" (for example --chapters logs) reuses the account
    and session saved by the last full run.
  * Walks the whole system in order, clicking and typing like a person, with a visible
    cursor, and holds each screen for exactly as long as the voice needs.
  * Never presses any "Notify admin", "Generate", "Build" or payment button, so it spends
    no AI credits on reports and sends no WhatsApp messages. (The AI chat scene sends ONE
    short message; use --skip-ai to avoid even that.)
  * Output:  OUT/<lang>/<device>/<chapter>.mp4 + .vtt captions, and OUT/<lang>/manifest.json
"""
import argparse
import asyncio
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from datetime import date, timedelta
from pathlib import Path
import faulthandler
faulthandler.dump_traceback_later(90, repeat=True)
sys.path.insert(0, str(Path(__file__).resolve().parent))

DEVICES = {
    "phone":   {"mobile": True,  "viewport": {"width": 412,  "height": 915}},
    "desktop": {"mobile": False, "viewport": {"width": 1280, "height": 720}},
}

# Injected into every page: visible cursor + click ripple, and hides things that would
# cover the screen during recording (payment popup, update banner, AI tooltip).
INIT_JS = r"""
(function () {
  try { sessionStorage.setItem('mp_ai_tooltip_seen', '1'); } catch (e) {}
  function boot() {
    var st = document.createElement('style');
    st.textContent =
      '#mp-pay-banner,#mp-update-banner,#mp-ai-tooltip{display:none!important}' +
      '#__tc{position:fixed;z-index:2147483647;width:22px;height:22px;margin:-11px 0 0 -11px;' +
      'border-radius:50%;background:rgba(5,150,105,.55);border:3px solid #fff;' +
      'box-shadow:0 2px 8px rgba(0,0,0,.45);pointer-events:none;left:-50px;top:-50px;' +
      'transition:transform .12s}' +
      '#__tc.d{transform:scale(.7)}' +
      '.__rp{position:fixed;z-index:2147483646;width:14px;height:14px;margin:-7px 0 0 -7px;' +
      'border-radius:50%;border:3px solid #059669;pointer-events:none;' +
      'animation:__rp .55s ease-out forwards}' +
      '@keyframes __rp{to{transform:scale(4.5);opacity:0}}';
    document.head.appendChild(st);
    var c = document.createElement('div');
    c.id = '__tc';
    document.body.appendChild(c);
    document.addEventListener('mousemove', function (e) {
      c.style.left = e.clientX + 'px'; c.style.top = e.clientY + 'px';
    }, true);
    document.addEventListener('mousedown', function (e) {
      c.classList.add('d');
      var r = document.createElement('div');
      r.className = '__rp';
      r.style.left = e.clientX + 'px'; r.style.top = e.clientY + 'px';
      document.body.appendChild(r);
      setTimeout(function () { r.remove(); }, 650);
    }, true);
    document.addEventListener('mouseup', function () { c.classList.remove('d'); }, true);
  }
  if (document.body) boot(); else document.addEventListener('DOMContentLoaded', boot);
})();
"""


# ---------------------------------------------------------------- small utilities
def need(binary):
    if not shutil.which(binary):
        sys.exit(f"'{binary}' was not found on your PATH. Install ffmpeg first "
                 f"(Windows: winget install ffmpeg), then run this again.")


def probe_duration(path):
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)], text=True).strip()
    return float(out)


def vtt_time(sec):
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def write_vtt(path, events):
    """One cue per sentence, time split by sentence length across the scene's audio."""
    lines = ["WEBVTT", ""]
    for ev in events:
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", ev["text"]) if s.strip()]
        total = sum(len(s) for s in sentences) or 1
        t = ev["start"]
        for s in sentences:
            d = ev["dur"] * len(s) / total
            lines += [f"{vtt_time(t)} --> {vtt_time(t + d)}", s, ""]
            t += d
    Path(path).write_text("\n".join(lines), encoding="utf-8")



_SILENCE_CACHE = {}
def _get_silence(dur):
    """Cached mono 24kHz silent WAV of `dur` seconds. Bounded — no lavfi-at-runtime."""
    import subprocess, pathlib
    key = str(dur)
    if key in _SILENCE_CACHE:
        return _SILENCE_CACHE[key]
    base = pathlib.Path("tour_out") / "_silence"
    base.mkdir(parents=True, exist_ok=True)
    out = base / f"sil_{key}.wav"
    if not out.exists() or out.stat().st_size < 1000:
        subprocess.check_call([
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", f"anullsrc=r=24000:cl=mono:d={key}",
            "-c:a", "pcm_s16le", str(out),
        ], timeout=30)
    _SILENCE_CACHE[key] = out
    return out

def assemble(video, events, out_mp4):
    """Join the screen recording with the narration, each line starting exactly when
    its scene started, silence in between."""
    inputs = ["-i", str(video)]
    filters, labels = [], []
    idx, cursor = 1, 0.0
    fmt = "aresample=24000,aformat=sample_fmts=fltp:channel_layouts=mono"
    for ev in events:
        gap = ev["start"] - cursor
        if gap > 0.02:
            inputs += ["-f", "lavfi", "-t", f"{gap:.3f}", "-i", "anullsrc=r=24000:cl=mono"]
            filters.append(f"[{idx}:a]{fmt}[s{idx}]")
            labels.append(f"[s{idx}]")
            idx += 1
        inputs += ["-i", str(ev["audio"])]
        filters.append(f"[{idx}:a]{fmt}[s{idx}]")
        labels.append(f"[s{idx}]")
        idx += 1
        cursor = ev["start"] + ev["dur"]
    filters.append("".join(labels) + f"concat=n={len(labels)}:v=0:a=1[aout]")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", *inputs,
           "-filter_complex", ";".join(filters),
           "-map", "0:v", "-map", "[aout]",
           "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "27", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(out_mp4)]
    try:
        # --- replace lavfi anullsrc with bounded WAV files ---
        _fixed = []
        _i = 0
        while _i < len(cmd):
            if (_i + 5 < len(cmd) and cmd[_i] == "-f" and cmd[_i+1] == "lavfi"
                    and cmd[_i+2] == "-t" and isinstance(cmd[_i+5], str)
                    and cmd[_i+5].startswith("anullsrc=")):
                _dur = cmd[_i+3]
                _sil = _get_silence(_dur)
                _fixed += ["-i", str(_sil)]
                _i += 6
                continue
            _fixed.append(cmd[_i])
            _i += 1
        cmd = _fixed
        # --- end transform ---
        subprocess.check_call(cmd)
    except subprocess.CalledProcessError:
        # Re-run once with stderr visible so we can see WHY ffmpeg failed
        print("\n=== ffmpeg failed, showing stderr ===")
        try:
            r = subprocess.run(cmd, capture_output=True, text=True)
            print("STDOUT:", r.stdout[-4000:])
            print("STDERR:", r.stderr[-4000:])
        except Exception as e:
            print("could not re-run:", e)
        raise


# ---------------------------------------------------------------- the recorder
class Recorder:
    def __init__(self, pw, browser, device, args, out, fresh=True):
        self.pw, self.browser, self.device, self.args = pw, browser, device, args
        self.cfg = DEVICES[device]
        self.mobile = self.cfg["mobile"]
        self.base = args.base_url.rstrip("/")
        self.out = out
        self.dir = out / device
        self.dir.mkdir(parents=True, exist_ok=True)
        self.tmp = out / "_tmp" / device
        self.tmp.mkdir(parents=True, exist_ok=True)
        (out / "_audio").mkdir(parents=True, exist_ok=True)
        self.state_file = out / f"state_{device}.json"
        self.account_file = out / f"account_{device}.json"
        self.failures = []

        stamp = time.strftime("%m%d%H%M%S")
        rnd = random.randint(10, 99)
        self.account = {
            "first_name": "Demo", "last_name": "Student",
            "username": f"tour{device[0]}{stamp}{rnd}",
            "email": f"tour{device[0]}{stamp}{rnd}@example.com",
            "index_number": f"COHY/HIM/25/{random.randint(100, 999)}",
            "phone_number": "024" + "".join(random.choice("0123456789") for _ in range(7)),
            "password": "TourDemo#" + stamp,
        }
        if fresh:
            # A run that registers always starts clean, with brand-new random details.
            if self.state_file.exists():
                self.state_file.unlink()
        elif self.account_file.exists():
            # A partial run without registration reuses the last demo account.
            self.account = json.loads(self.account_file.read_text())

    # ------------------------------------------------------------ voice
    async def tts(self, text, chapter_id=None, scene_id=None):
        # Twi: use the pre-generated WAV for this scene
        if getattr(self.args, "lang", "en") == "twi" and chapter_id and scene_id:
            twi_wav = self.out / "audio" / f"{chapter_id}_{scene_id}.wav"
            if twi_wav.exists() and twi_wav.stat().st_size > 1000:
                return twi_wav, probe_duration(twi_wav)
            raise FileNotFoundError(f"Missing Twi audio: {twi_wav}")

        import edge_tts
        key = hashlib.md5((self.args.voice + self.args.rate + text).encode()).hexdigest()[:14]
        path = self.out / "_audio" / f"{key}.mp3"
        if not path.exists():
            await edge_tts.Communicate(text, self.args.voice, rate=self.args.rate).save(str(path))
        return path, probe_duration(path)

    # ------------------------------------------------------------ human-like helpers
    async def settle(self, page, extra=0.5):
        try:
            await page.wait_for_load_state("load", timeout=20000)
        except Exception:
            pass
        await page.wait_for_timeout(int(extra * 1000))

    async def move_to(self, page, loc):
        await loc.scroll_into_view_if_needed(timeout=6000)
        box = await loc.bounding_box()
        if box:
            await page.mouse.move(box["x"] + box["width"] / 2,
                                  box["y"] + box["height"] / 2, steps=18)
            await page.wait_for_timeout(220)

    async def click(self, page, loc):
        await self.move_to(page, loc)
        await loc.click(timeout=8000)
        await page.wait_for_timeout(350)

    async def type_into(self, page, loc, text, delay=35):
        await self.move_to(page, loc)
        await loc.click(timeout=8000)
        await loc.fill("")
        await loc.press_sequentially(text, delay=delay)
        await page.wait_for_timeout(250)

    async def set_field(self, page, name, value):
        """Fill an input, or pick from a select, by its name attribute."""
        loc = page.locator(f'[name="{name}"]').first
        tag = await loc.evaluate("e => e.tagName.toLowerCase()")
        if tag == "select":
            await self.move_to(page, loc)
            options = await loc.evaluate(
                "e => Array.from(e.options).map(o => [o.value, o.text])")
            pick = None
            for val, txt in options:
                if val and value and (value.lower() in txt.lower() or value == val):
                    pick = val
                    break
            if pick is None:
                pick = next((v for v, _ in options if v), None)
            if pick is not None:
                await loc.select_option(pick)
            await page.wait_for_timeout(300)
        elif (await loc.get_attribute("type")) == "date":
            await self.move_to(page, loc)
            await loc.fill(value)
            await page.wait_for_timeout(300)
        else:
            await self.type_into(page, loc, value)

    async def flash(self, page, selector, ms=1800):
        """Pulse an amber outline around something so viewers know where to look."""
        try:
            loc = page.locator(selector).first
            await loc.scroll_into_view_if_needed(timeout=5000)
            await loc.evaluate("""(e, ms) => {
                const o = [e.style.outline, e.style.outlineOffset, e.style.transition];
                e.style.transition = 'outline-color .2s';
                e.style.outline = '4px solid #f59e0b';
                e.style.outlineOffset = '4px';
                setTimeout(() => { e.style.outline = o[0]; e.style.outlineOffset = o[1];
                                   e.style.transition = o[2]; }, ms);
            }""", ms)
            await page.wait_for_timeout(ms)
        except Exception:
            pass

    async def scroll_to(self, page, selector, block="center"):
        try:
            loc = page.locator(selector).first
            await loc.evaluate(f"e => e.scrollIntoView({{behavior:'smooth', block:'{block}'}})")
            await page.wait_for_timeout(900)
        except Exception:
            pass

    async def scroll_top(self, page):
        await page.evaluate("""() => { const m = document.querySelector('.mp-main');
            if (m) m.scrollTo({top: 0, behavior: 'smooth'}); }""")
        await page.wait_for_timeout(700)

    async def dismiss_overlays(self, page):
        """Close the install popup and the welcome tour, with a visible pause after each
        so viewers see the cursor close it."""
        for sel in ("#mp-install-later", "#mp-install-close", ".mp-welcome-card-skip"):
            try:
                loc = page.locator(sel).first
                if await loc.is_visible():
                    await loc.evaluate("e => e.click()")
                    await page.wait_for_timeout(1200)
            except Exception:
                pass

    async def close_popups_visibly(self, page):
        """Dashboard popups (welcome tour, install popup), closed with the real cursor."""
        await page.wait_for_timeout(2300)             # the welcome popup appears after ~1 s
        for sel in (".mp-welcome-card-skip", "#mp-install-close", "#mp-install-later"):
            loc = page.locator(sel).first
            try:
                if await loc.is_visible():
                    await loc.evaluate("e => e.click()")
                    await page.wait_for_timeout(1200)
            except Exception:
                pass


    async def nav(self, page, label):
        """Open a page through the sidebar menu (hamburger first on a phone)."""
        await self.dismiss_overlays(page)
        if self.mobile:
            ham = page.locator(".mp-hamburger").first
            if await ham.is_visible():
                await self.click(page, ham)
                await page.wait_for_timeout(500)
        link = page.locator("#mp-sidebar a").filter(
            has_text=re.compile(rf"^\s*{re.escape(label)}\s*$")).first
        await self.click(page, link)
        await self.settle(page)
        await self.dismiss_overlays(page)

    async def nav_selector(self, page, selector):
        await self.dismiss_overlays(page)
        if self.mobile:
            ham = page.locator(".mp-hamburger").first
            if await ham.is_visible():
                await self.click(page, ham)
                await page.wait_for_timeout(500)
        await self.click(page, page.locator(selector).first)
        await self.settle(page)
        await self.dismiss_overlays(page)

    async def goto_home(self, page):
        await page.goto(self.base + "/", wait_until="load")
        await self.settle(page, 0.8)

    async def goto_dashboard(self, page):
        await page.goto(self.base + "/dashboard/", wait_until="load")
        await self.settle(page)

    # ------------------------------------------------------------ one chapter
    async def run_chapter(self, chapter, scenes_audio):
        # Twi pre-flight: every scene needs its WAV before we start recording
        if getattr(self.args, "lang", "en") == "twi":
            missing = [s["id"] for s in chapter["scenes"]
                       if not (self.out / "audio" / f"{chapter['id']}_{s['id']}.wav").exists()]
            if missing:
                print(f"    ! Missing Twi audio for {chapter['id']}: {missing}")
                return None

        ctx_kw = {}
        if self.mobile:
            ctx_kw = dict(self.pw.devices["Pixel 7"])
            ctx_kw.pop("default_browser_type", None)
        ctx_kw["viewport"] = self.cfg["viewport"]
        ctx_kw["record_video_dir"] = str(self.tmp / chapter["id"])
        ctx_kw["record_video_size"] = self.cfg["viewport"]
        if self.state_file.exists():
            ctx_kw["storage_state"] = str(self.state_file)
        ctx = await self.browser.new_context(**ctx_kw)
        await ctx.add_init_script(INIT_JS)
        page = await ctx.new_page()
        page.set_default_timeout(15000)
        t0 = time.monotonic()
        await asyncio.sleep(0.7)

        events = []
        for sc, (audio, dur) in zip(chapter["scenes"], scenes_audio):
            start = time.monotonic() - t0
            began = time.monotonic()
            fn = ACTIONS.get(sc["do"])
            try:
                if fn is None:
                    raise RuntimeError(f"no action named '{sc['do']}'")
                await fn(self, page)
            except Exception as e:  # keep going so the voice and the video stay in step
                msg = f"{chapter['id']}/{sc['id']} ({sc['do']}): {str(e).splitlines()[0]}"
                self.failures.append(msg)
                print(f"   ! {msg}")
            wait = dur + 0.5 - (time.monotonic() - began)
            if wait > 0:
                await asyncio.sleep(wait)
            events.append({"start": start, "dur": dur, "audio": audio, "text": sc["say"]})

        await asyncio.sleep(0.8)
        await ctx.storage_state(path=str(self.state_file))
        video = await page.video.path()
        await ctx.close()

        mp4 = self.dir / f"{chapter['id']}.mp4"
        vtt = self.dir / f"{chapter['id']}.vtt"
        assemble(video, events, mp4)
        write_vtt(vtt, events)
        return {"video": f"{self.device}/{mp4.name}",
                "captions": f"{self.device}/{vtt.name}",
                "duration": round(probe_duration(mp4), 1)}


# ---------------------------------------------------------------- scene actions
# Every function is named in the script file's "do" field. They only drive the screen;
# the voice is handled by the recorder above.
async def landing_hero(r, page):
    await r.goto_home(page)
    await page.wait_for_timeout(1300)            # install popup opens at 0.8 s
    await r.dismiss_overlays(page)
    await r.scroll_top(page)
    await r.flash(page, ".mp-landing-hero__title", 2500)


async def landing_steps(r, page):
    await r.scroll_to(page, "#how-it-works", "start")
    await r.flash(page, ".mp-landing-steps", 3500)


async def landing_install(r, page):
    await r.scroll_top(page)
    await r.flash(page, "#install-btn", 2200)
    await page.evaluate("document.getElementById('mp-install-overlay')"
                        ".classList.add('show')")
    await page.wait_for_timeout(2800)
    await r.dismiss_overlays(page)


async def go_register(r, page):
    await r.goto_home(page)
    await r.dismiss_overlays(page)
    await r.click(page, page.locator(".mp-landing-hero__ctas a").first)   # Get Started
    await r.settle(page)
    await r.click(page, page.locator('a[href*="register"]').first)        # Create an account
    await r.settle(page)


async def fill_register_identity(r, page):
    a = r.account
    await r.set_field(page, "first_name", a["first_name"])
    await r.set_field(page, "last_name", a["last_name"])
    await r.set_field(page, "username", a["username"])
    await r.set_field(page, "email", a["email"])
    await r.set_field(page, "index_number", a["index_number"])
    await r.set_field(page, "department", "")
    await r.set_field(page, "level", "200")


async def fill_register_security(r, page):
    a = r.account
    await r.set_field(page, "phone_number", a["phone_number"])
    await r.set_field(page, "password1", a["password"])
    await r.set_field(page, "password2", a["password"])
    toggle = page.locator(".password-wrapper:has(input[name='password1']) .password-toggle").first
    await r.click(page, toggle)
    await page.wait_for_timeout(1500)
    await r.click(page, toggle)
    await r.flash(page, "#pw-strength", 1500)


async def show_referral(r, page):
    await r.scroll_to(page, "input[name='referral_code']")
    await r.flash(page, "input[name='referral_code']", 2500)


async def submit_register(r, page):
    old = page.url
    await r.click(page, page.get_by_role("button", name=re.compile("^Register$", re.I)).first)
    try:
        await page.wait_for_url(lambda u: u != old, timeout=20000)
    except Exception:
        errs = await page.locator(".text-red-600, .bg-red-50").all_inner_texts()
        raise RuntimeError("registration did not go through: " + " | ".join(e.strip() for e in errs))
    await r.settle(page)
    r.account_file.write_text(json.dumps(r.account, indent=2))
    print(f"   demo account created: {r.account['username']}  (delete it later)")


async def show_login(r, page):
    await page.context.clear_cookies()            # make sure we are logged out
    await r.goto_home(page)
    await r.dismiss_overlays(page)
    await r.click(page, page.locator(".mp-login-pill").first)
    await r.settle(page)
    user = page.locator("input[name='username'], input[name='identifier'], input[name='login']").first
    if not await user.count():
        user = page.locator("main input[type='text'], main input:not([type])").first
    await r.type_into(page, user, r.account["username"])
    await r.type_into(page, page.locator("input[type='password']").first, r.account["password"])


async def submit_login(r, page):
    old = page.url
    # Use the generic submit button to avoid layout-specific text matches
    btn = page.locator("button[type='submit']").first
    if not await btn.count():
        btn = page.get_by_role("button", name=re.compile("log in", re.I)).first
    await r.click(page, btn)
    await page.wait_for_url(lambda u: u != old, timeout=20000)
    await r.settle(page, 1.0)



async def dash_overview(r, page):
    await r.goto_dashboard(page)
    await r.close_popups_visibly(page)            # welcome tour / install popup
    await r.scroll_top(page)

    # Highlight and CLICK the notification bell so the dropdown opens
    await r.flash(page, "#mp-notif-btn", 2000)
    await r.click(page, page.locator("#mp-notif-btn").first)
    await page.wait_for_timeout(2500)             # let the viewer see the notifications
    await r.click(page, page.locator("#mp-notif-btn").first) # close it
    await page.wait_for_timeout(500)

    await r.flash(page, "h1", 1800)
    await r.scroll_to(page, r".grid.grid-cols-1.md\:grid-cols-3", "center")



async def dash_menu(r, page):
    await r.goto_dashboard(page)
    await r.close_popups_visibly(page)
    await r.scroll_top(page)
    if r.mobile:
        await r.click(page, page.locator(".mp-hamburger").first)
        await page.wait_for_timeout(2800)
        await page.mouse.click(400, 450)
        await page.wait_for_timeout(500)
    else:
        await r.flash(page, "#mp-sidebar", 3500)



async def dash_no_attachment(r, page):
    await r.goto_dashboard(page)
    await r.scroll_to(page, "a:has-text('Start an attachment')")
    await r.flash(page, "a:has-text('Start an attachment')", 2500)


async def profile_open(r, page):
    await r.goto_dashboard(page)
    await r.close_popups_visibly(page)
    await r.scroll_top(page)
    await r.flash(page, ".mp-profile-pill", 2500)
    await r.click(page, page.locator(".mp-profile-pill").first)
    await r.settle(page, 1.0)


async def profile_view(r, page):
    await r.flash(page, "h1", 2000)
    await r.scroll_to(page, "form button[type='submit']")
    await r.flash(page, "a:has-text('Change password')", 2200)


async def att_facility(r, page):
    await r.goto_dashboard(page)
    await r.nav(page, "Start / Add attachment")
    await page.wait_for_timeout(1800)             # intro popup
    skip = page.locator("#cmp-info-skip").first
    if await skip.is_visible():
        await r.click(page, skip)
    fac = page.locator("input[name='facility']").first
    await r.move_to(page, fac)
    await fac.click()                              # opens the full facility list
    await page.wait_for_timeout(2200)
    await fac.fill("")
    await fac.press_sequentially("Demo Community Hospital", delay=45)
    await page.wait_for_timeout(800)


async def att_details(r, page):
    today = date.today()
    await r.set_field(page, "academic_year", "2025/2026")
    await r.set_field(page, "start_date", (today - timedelta(days=14)).isoformat())
    await r.set_field(page, "end_date", (today + timedelta(days=30)).isoformat())
    await r.set_field(page, "assigned_supervisor_name", "Demo Supervisor")
    await r.set_field(page, "report_title", "Vacation Practicum Report")
    await r.set_field(page, "course_code", "BHIM 102")
    await r.set_field(page, "semester", "")


async def att_competencies(r, page):
    await r.scroll_to(page, "#cmp-rows", "start")
    for text in ("Patient registration accuracy",
                 "Medical coding with ICD-10",
                 "Data quality control"):
        await r.click(page, page.locator("#cmp-add-one"))
        await r.type_into(page, page.locator(".cmp-input").last, text)
    await r.flash(page, ".cmp-mic", 1800)
    await r.flash(page, ".cmp-upload", 2200)


async def att_save(r, page):
    old = page.url
    await r.click(page, page.get_by_role("button", name=re.compile("Save attachment", re.I)).first)
    await page.wait_for_url(lambda u: u != old, timeout=40000)
    await r.settle(page, 1.0)


async def log_open(r, page):
    await r.goto_dashboard(page)
    await r.nav(page, "New daily log")
    await r.flash(page, "input[x-model='form.date']", 1500)
    unit = page.locator("#unit-input")
    await r.move_to(page, unit)
    await unit.click()                             # shows the unit suggestions
    await page.wait_for_timeout(1300)
    await unit.fill("")
    await unit.press_sequentially("OPD", delay=80)
    await page.wait_for_timeout(500)


async def log_fill(r, page):
    await r.type_into(page, page.locator("textarea[x-model='form.activity_summary']"),
                      "Registered 15 new outpatients, verified NHIS cards and booked "
                      "four follow-up appointments.", delay=22)
    await r.type_into(page, page.locator("textarea[x-model='form.skills_acquired']"),
                      "Patient registration, NHIS card verification, appointment scheduling.",
                      delay=22)
    await r.flash(page, ".dictate-btn", 1800)

    await r.scroll_to(page, "textarea[x-model='form.challenges_faced']", "center")
    await r.flash(page, "textarea[x-model='form.challenges_faced']", 2000)
    await r.type_into(page, page.locator("textarea[x-model='form.challenges_faced']"),
                      "Long queues at the records desk.", delay=22)

    await r.scroll_to(page, "textarea[x-model='form.solutions_applied']", "center")
    await r.flash(page, "textarea[x-model='form.solutions_applied']", 2000)
    await r.type_into(page, page.locator("textarea[x-model='form.solutions_applied']"),
                      "Prepared folders in advance.", delay=22)


async def log_save(r, page):
    await r.click(page, page.get_by_role("button", name=re.compile("Save Log Entry", re.I)).first)
    await page.wait_for_timeout(2000)


async def log_list(r, page):
    await r.nav(page, "View Logs")
    await r.flash(page, ".modern-card", 2500)


async def ws_add(r, page):
    await r.goto_dashboard(page)
    await r.nav(page, "Workshops")
    await r.set_field(page, "date", date.today().isoformat())
    await r.set_field(page, "activity", "Infection Control Training")
    await r.set_field(page, "type", "Workshop")
    await r.click(page, page.get_by_role("button", name=re.compile("Add Workshop", re.I)).first)
    await r.settle(page, 1.2)


async def report_preview(r, page):
    await r.goto_dashboard(page)
    await r.nav(page, "Reports")
    await page.wait_for_timeout(1000)             # sample preview opens by itself


async def report_settings(r, page):
    close = page.locator("#report-preview-overlay .preview-btn.close").first
    if await close.is_visible():
        await r.click(page, close)
    await r.scroll_to(page, "h2:has-text('Cover Page Logo')")
    await r.flash(page, "h2:has-text('Cover Page Logo')", 2200)


async def report_generate(r, page):
    await r.scroll_to(page, "#gen-official-form")
    await r.flash(page, "#gen-official-form", 3500)   # shown only, never pressed


async def pptx_templates(r, page):
    await r.goto_dashboard(page)
    await r.nav(page, "Presentations")
    await r.scroll_to(page, "#pptx-grid", "start")
    cards = page.locator(".pptx-card")
    n = await cards.count()
    for i in (2, 4, 0):
        if i < n:
            await r.click(page, cards.nth(i))
            await page.wait_for_timeout(900)
    official = page.locator(".pptx-card[data-key='cohy_classic']").first
    if await official.count():
        await r.click(page, official)
    await r.flash(page, "#live-preview", 2200)


async def pptx_build(r, page):
    await r.scroll_to(page, "#gen-custom-form", "start")
    await r.flash(page, "#gen-custom-form", 3500)    # shown only, never pressed


async def ai_open(r, page):
    await r.goto_dashboard(page)
    await r.flash(page, "#mp-ai-btn", 2500)           # point at the round AI button first
    await r.click(page, page.locator("#mp-ai-btn"))
    await page.wait_for_timeout(600)
    box = page.locator("#mp-ai-input")
    await r.type_into(page, box, "How many daily logs do I have?")
    if not r.args.skip_ai:
        await box.press("Enter")
        try:
            await page.wait_for_function(
                "document.querySelectorAll('#mp-ai-body .mp-ai-msg.bot').length >= 2",
                timeout=40000)
        except Exception:
            pass
        await page.wait_for_timeout(1500)


async def ai_attach(r, page):
    await r.flash(page, "#mp-ai-attach-btn", 1800)
    await r.click(page, page.locator(".mp-ai-hdr-btn", has_text="History").first)
    await page.wait_for_timeout(2000)
    await r.click(page, page.locator("#mp-ai-history-header .close"))
    await r.click(page, page.locator(".mp-ai-header__close"))


async def sub_plans(r, page):
    await r.goto_dashboard(page)
    await r.nav_selector(page, "a.mp-sidebar__subscription")
    await r.scroll_to(page, ".mp-plan-grid")
    await r.click(page, page.locator("[data-plan-card='double']").first)
    await page.wait_for_timeout(1200)
    await r.click(page, page.locator("[data-plan-card='single']").first)


async def sub_pay(r, page):
    await r.scroll_to(page, ".mp-momo-card", "start")
    await r.flash(page, ".mp-copy-btn", 1800)
    ref = page.locator("#mp-reference-input")
    await r.type_into(page, ref, "MY-MOMO-REFERENCE")
    await page.wait_for_timeout(1200)
    await ref.fill("")                             # never press Notify: no messages are sent


async def all_attachments(r, page):
    await r.goto_dashboard(page)
    await r.nav(page, "All Attachments")
    await r.type_into(page, page.locator("#att-search"), "Demo")
    await page.wait_for_timeout(900)
    await page.locator("#att-search").fill("")
    await r.click(page, page.locator(".cmp-view-btn").first)
    await page.wait_for_timeout(2500)
    await r.click(page, page.locator("#cmp-modal-close"))


async def archive_view(r, page):
    await r.goto_dashboard(page)
    await r.nav(page, "Archive")
    sel = page.locator("select[name='type']").first
    await r.move_to(page, sel)
    await sel.select_option("logs")
    await r.settle(page, 1.5)
    await page.locator("select[name='type']").first.select_option("attachments")
    await r.settle(page, 1.0)


async def settings_page(r, page):
    """Show the new Settings page: theme toggle, fonts, app version, storage."""
    await r.goto_dashboard(page)
    await r.close_popups_visibly(page)
    try:
        await r.nav(page, "Settings")
    except Exception:
        await page.goto(r.base + "/settings/", wait_until="load")
        await r.settle(page, 1.0)

    # Header
    await r.flash(page, ".mp-settings-head h1", 2000)

    # Appearance section — theme toggle demo
    await r.scroll_to(page, '[data-setting="theme"]', "center")
    await r.flash(page, '[data-setting="theme"]', 2200)

    dark  = page.locator('[data-setting="theme"] [data-value="dark"]').first
    light = page.locator('[data-setting="theme"] [data-value="light"]').first
    if await dark.count() and await light.count():
        await r.click(page, dark)
        await page.wait_for_timeout(1600)              # let viewer see dark theme
        await r.click(page, light)
        await page.wait_for_timeout(1200)

    # Font size row (same section) — flash once, no toggle to keep it gentle
    await r.flash(page, '[data-setting="fontSize"]', 1600)

    # App version / service worker card
    await r.scroll_to(page, "#mp-kv-version", "center")
    await page.wait_for_timeout(1800)

    # Storage card
    await r.scroll_to(page, "#mp-kv-storage-used", "center")
    await page.wait_for_timeout(1400)


async def _needs_admin(r, page):
    raise NotImplementedError(
        "The ambassador chapter needs the admin ambassadors template (File 5). "
        "It is skipped unless you pass --with-admin.")


async def help_contact(r, page):
    await r.goto_dashboard(page)
    await r.close_popups_visibly(page)
    await r.scroll_top(page)
    await r.flash(page, ".mp-header__contact", 2500)
    await r.click(page, page.locator(".mp-header__contact").first)
    await r.settle(page, 1.0)
    await r.flash(page, ".mp-wa-btn", 2500)


ACTIONS = {
    "landing_hero": landing_hero, "landing_steps": landing_steps,
    "landing_install": landing_install,
    "go_register": go_register, "fill_register_identity": fill_register_identity,
    "fill_register_security": fill_register_security, "show_referral": show_referral,
    "submit_register": submit_register,
    "show_login": show_login, "submit_login": submit_login,
    "dash_overview": dash_overview, "dash_menu": dash_menu,
    "dash_no_attachment": dash_no_attachment,
    "profile_open": profile_open, "profile_view": profile_view,
    "att_facility": att_facility, "att_details": att_details,
    "att_competencies": att_competencies, "att_save": att_save,
    "log_open": log_open, "log_fill": log_fill, "log_save": log_save, "log_list": log_list,
    "ws_add": ws_add,
    "report_preview": report_preview, "report_settings": report_settings,
    "report_generate": report_generate,
    "pptx_templates": pptx_templates, "pptx_build": pptx_build,
    "ai_open": ai_open, "ai_attach": ai_attach,
    "sub_plans": sub_plans, "sub_pay": sub_pay,
    "settings_page": settings_page,
    "all_attachments": all_attachments, "archive_view": archive_view,
    "amb_request": _needs_admin, "amb_refresh": _needs_admin, "amb_page": _needs_admin,
    "help_contact": help_contact,
}


# ---------------------------------------------------------------- main
async def main():
    ap = argparse.ArgumentParser(description="Record the MedPracticum Studio tour.")
    ap.add_argument("--base-url", default=os.environ.get("TOUR_BASE_URL"),
                    help="Your site, e.g. https://example.com (or set TOUR_BASE_URL)")
    ap.add_argument("--devices", default="phone,desktop")
    ap.add_argument("--chapters", default="", help="comma list of chapter ids (default: all)")
    ap.add_argument("--out", default="tour_out")
    ap.add_argument("--lang", default="en", choices=["en", "en-NG", "twi"],
                    help="Language of the script and voice")
    ap.add_argument("--voice", default=os.environ.get("TOUR_VOICE", ""))
    ap.add_argument("--rate", default="-4%", help="speech speed, e.g. -10%% slower, +5%% faster")
    ap.add_argument("--with-admin", action="store_true", help="also record the ambassador chapter")
    ap.add_argument("--skip-ai", action="store_true", help="type in the AI chat but do not send")
    ap.add_argument("--headed", action="store_true", help="show the browser while recording")
    args = ap.parse_args()

    if not args.base_url:
        sys.exit("Give your site address with --base-url (or set TOUR_BASE_URL).")
    if not args.voice:
        args.voice = "en-NG-EzinneNeural" if args.lang == "en-NG" else "en-US-AriaNeural"

    need("ffmpeg"); need("ffprobe")
    try:
        from playwright.async_api import async_playwright
        import edge_tts  # noqa: F401
    except ImportError as e:
        sys.exit(f"Missing package: {e.name}. Run: pip install playwright edge-tts "
                 f"&& python -m playwright install chromium")

    if args.lang == "twi":
        try:
            from script_twi import CHAPTERS
        except ImportError:
            sys.exit("Missing tour/script_twi.py (needed for --lang twi).")
    else:
        try:
            from script import CHAPTERS
        except ImportError:
            sys.exit("Missing tour/script.py.")

    out = Path(args.out).resolve() / args.lang
    out.mkdir(parents=True, exist_ok=True)

    wanted = [c.strip() for c in args.chapters.split(",") if c.strip()]
    chapters = [c for c in CHAPTERS
                if (not wanted or c["id"] in wanted)
                and (args.with_admin or not c.get("needs_admin"))]
    devices = [d.strip() for d in args.devices.split(",") if d.strip()]
    for d in devices:
        if d not in DEVICES:
            sys.exit(f"Unknown device '{d}'. Use: {', '.join(DEVICES)}")

    # A run that registers (or a full run) starts fresh; a partial run reuses the last account.
    fresh = (not wanted) or ("register" in wanted)

    manifest_path = out / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    manifest["voice"] = args.voice
    manifest["chapters"] = [
        {"id": c["id"], "title": c["title"], "summary": c["summary"],
         "text": " ".join(s["say"] for s in c["scenes"])}
        for c in CHAPTERS if args.with_admin or not c.get("needs_admin")]
    manifest.setdefault("clips", {})

    all_failures = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=not args.headed)
        for device in devices:
            print(f"\n=== {device} ===")
            r = Recorder(pw, browser, device, args, out, fresh)
            if not fresh and not r.state_file.exists():
                print("   (no saved session for this device; run the full tour first)")
            manifest["clips"].setdefault(device, {})
            for ch in chapters:
                print(f" - {ch['id']}")
                audio = [await r.tts(s["say"], ch["id"], s["id"]) for s in ch["scenes"]]
                res = await r.run_chapter(ch, audio)
                if res:
                    manifest["clips"][device][ch["id"]] = res
                manifest_path.write_text(json.dumps(manifest, indent=2))
            all_failures += r.failures
        await browser.close()

    shutil.rmtree(out / "_tmp", ignore_errors=True)
    print(f"\nDone. Files are in: {out}")
    if all_failures:
        print("\nThese steps did not work and need a look (send me this list):")
        for f in all_failures:
            print("  -", f)
    else:
        print("Every step ran cleanly.")
    print("\nNext: copy the folder's contents to  MEDIA_ROOT/tour/<lang>/  on your server.")


if __name__ == "__main__":
    asyncio.run(main())