#!/usr/bin/env python3
"""
MedPracticum Studio: tour recorder (FILE 2 of the tour system)

RUN
    python tour/record_tour.py --base-url http://127.0.0.1:8000 --headed \
        --lang en --voice en-NG-EzinneNeural --devices phone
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

faulthandler.dump_traceback_later(600, repeat=True)
sys.path.insert(0, str(Path(__file__).resolve().parent))

DEVICES = {
    "phone":   {"mobile": True,  "viewport": {"width": 412,  "height": 915}},
    "desktop": {"mobile": False, "viewport": {"width": 1280, "height": 720}},
}

INIT_JS = r"""
(function () {
  /* Suppress all popups from ever appearing in the recording:
     - welcome card (base.html #mp-welcome-overlay)
     - AI floating tooltip
     - update / pay banners */
  try {
    localStorage.setItem('mp_welcome_seen', 'true');
    sessionStorage.setItem('mp_ai_tooltip_seen', '1');
  } catch (e) {}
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
           "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(out_mp4)]
    try:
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
        subprocess.check_call(cmd)
    except subprocess.CalledProcessError:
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
            if self.state_file.exists():
                self.state_file.unlink()
        elif self.account_file.exists():
            self.account = json.loads(self.account_file.read_text())

    async def tts(self, text, chapter_id=None, scene_id=None):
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

    async def settle(self, page, extra=0.5):
        try:
            await page.wait_for_load_state("load", timeout=20000)
        except Exception:
            pass
        await page.wait_for_timeout(int(extra * 1000))

    async def move_to(self, page, loc):
        try:
            await loc.scroll_into_view_if_needed(timeout=4000)
        except Exception:
            pass
        try:
            box = await loc.bounding_box()
        except Exception:
            box = None
        if box:
            try:
                await page.mouse.move(box["x"] + box["width"] / 2,
                                      box["y"] + box["height"] / 2, steps=18)
                await page.wait_for_timeout(220)
            except Exception:
                pass

    async def click(self, page, loc):
        await self.move_to(page, loc)
        try:
            await loc.click(timeout=6000)
        except Exception:
            try:
                await loc.evaluate("e => e.click()")
            except Exception:
                raise
        await page.wait_for_timeout(350)

    async def type_into(self, page, loc, text, delay=35):
        try:
            if not await loc.count():
                return False
        except Exception:
            return False
        await self.move_to(page, loc)
        try:
            await loc.click(timeout=6000)
        except Exception:
            try:
                await loc.evaluate("e => e.focus()")
            except Exception:
                pass
        try:
            await loc.fill("")
        except Exception:
            pass
        try:
            await loc.press_sequentially(text, delay=delay)
        except Exception:
            pass
        await page.wait_for_timeout(250)
        return True

    async def set_field(self, page, name, value):
        loc = page.locator(f'[name="{name}"]').first
        try:
            if not await loc.count():
                return False
        except Exception:
            return False
        try:
            tag = await loc.evaluate("e => e.tagName.toLowerCase()")
        except Exception:
            return False
        if tag == "select":
            await self.move_to(page, loc)
            try:
                options = await loc.evaluate(
                    "e => Array.from(e.options).map(o => [o.value, o.text])")
            except Exception:
                options = []
            pick = None
            for val, txt in options:
                if val and value and (value.lower() in txt.lower() or value == val):
                    pick = val
                    break
            if pick is None:
                pick = next((v for v, _ in options if v), None)
            if pick is not None:
                try:
                    await loc.select_option(pick)
                except Exception:
                    pass
            await page.wait_for_timeout(300)
        else:
            try:
                is_date = (await loc.get_attribute("type")) == "date"
            except Exception:
                is_date = False
            if is_date:
                await self.move_to(page, loc)
                try:
                    await loc.fill(value)
                except Exception:
                    pass
                await page.wait_for_timeout(300)
            else:
                await self.type_into(page, loc, value)
        return True

    async def flash(self, page, selector, ms=1800, pulse=False, color="#f59e0b"):
        try:
            loc = page.locator(selector).first
            if not await loc.count():
                await page.wait_for_timeout(400)
                if not await loc.count():
                    return False
            try:
                await loc.scroll_into_view_if_needed(timeout=5000)
                await page.wait_for_timeout(500)
            except Exception:
                pass
            box = await loc.bounding_box()
            if not box or box["width"] < 2 or box["height"] < 2:
                return False
            await page.evaluate("""(info) => {
                const prev = document.getElementById('__mp_spot');
                if (prev) prev.remove();
                if (!document.getElementById('__mp_spot_kf')) {
                    const kf = document.createElement('style');
                    kf.id = '__mp_spot_kf';
                    kf.textContent = `
                        @keyframes __mp_spot_pulse {
                            0%,100% {
                                box-shadow:
                                    0 0 0 9999px rgba(15,23,42,0.72),
                                    0 0 0 4px ${info.color},
                                    0 0 30px 8px rgba(245,158,11,0.55);
                            }
                            50% {
                                box-shadow:
                                    0 0 0 9999px rgba(15,23,42,0.62),
                                    0 0 0 6px ${info.color},
                                    0 0 60px 16px rgba(245,158,11,0.35);
                            }
                        }
                    `;
                    document.head.appendChild(kf);
                }
                const pad = 6;
                const hole = document.createElement('div');
                hole.id = '__mp_spot';
                hole.style.cssText = `
                    position: fixed;
                    left: ${info.left - pad}px;
                    top: ${info.top - pad}px;
                    width: ${info.width + pad * 2}px;
                    height: ${info.height + pad * 2}px;
                    border-radius: 12px;
                    pointer-events: none;
                    z-index: 2147483647;
                    box-shadow:
                        0 0 0 9999px rgba(15,23,42,0.72),
                        0 0 0 4px ${info.color},
                        0 0 30px 8px rgba(245,158,11,0.55);
                    transition: box-shadow .25s ease;
                    ${info.pulse ? 'animation: __mp_spot_pulse 1.2s ease-in-out infinite;' : ''}
                `;
                document.body.appendChild(hole);
            }""", {
                "left": box["x"], "top": box["y"],
                "width": box["width"], "height": box["height"],
                "color": color, "pulse": pulse,
            })
            await page.wait_for_timeout(ms)
            try:
                await page.evaluate("""() => {
                    const el = document.getElementById('__mp_spot');
                    if (el) {
                        el.style.transition = 'opacity .25s ease';
                        el.style.opacity = '0';
                        setTimeout(() => el.remove(), 300);
                    }
                }""")
            except Exception:
                pass
            return True
        except Exception:
            return False

    async def scroll_to(self, page, selector, block="center"):
        try:
            loc = page.locator(selector).first
            if not await loc.count():
                return False
            await loc.evaluate(f"e => e.scrollIntoView({{behavior:'smooth', block:'{block}'}})")
            await page.wait_for_timeout(900)
            return True
        except Exception:
            return False

    async def scroll_top(self, page):
        try:
            await page.evaluate("""() => { const m = document.querySelector('.mp-main');
                if (m) m.scrollTo({top: 0, behavior: 'smooth'}); }""")
            await page.wait_for_timeout(700)
        except Exception:
            pass

    async def dismiss_overlays(self, page):
        """Close tour/install/welcome overlays in order. Loops to catch chains."""
        for _round in range(4):
            acted = False
            for sel in ("#mp-tour-close", "#mp-tour-skip"):
                try:
                    loc = page.locator(sel).first
                    if await loc.count() and await loc.is_visible():
                        await loc.evaluate("e => e.click()")
                        acted = True
                        await page.wait_for_timeout(700)
                except Exception:
                    pass
            for sel in ("#mp-install-later", "#mp-install-close"):
                try:
                    loc = page.locator(sel).first
                    if await loc.count() and await loc.is_visible():
                        await loc.evaluate("e => e.click()")
                        acted = True
                        await page.wait_for_timeout(700)
                except Exception:
                    pass
            for sel in (".mp-welcome-card-skip", "#mp-welcome-close",
                        ".mp-welcome-card-cta"):
                try:
                    loc = page.locator(sel).first
                    if await loc.count() and await loc.is_visible():
                        await loc.evaluate("e => e.click()")
                        acted = True
                        await page.wait_for_timeout(700)
                except Exception:
                    pass
            if not acted:
                break
            await page.wait_for_timeout(400)

    async def force_dismiss_overlays(self, page):
        """Forcefully remove any overlay from the DOM and set welcome_seen."""
        try:
            await page.evaluate("""() => {
                try { localStorage.setItem('mp_welcome_seen', 'true'); } catch (e) {}
                ['mp-tour-overlay', 'mp-install-overlay', 'mp-welcome-overlay'].forEach(id => {
                    const el = document.getElementById(id);
                    if (el) el.classList.remove('show');
                });
                document.body.style.overflow = '';
            }""")
            await page.wait_for_timeout(200)
        except Exception:
            pass

    async def close_popups_visibly(self, page):
        await page.wait_for_timeout(2300)
        await self.dismiss_overlays(page)
        await page.wait_for_timeout(300)

    async def nav(self, page, label):
        await self.dismiss_overlays(page)
        await self.force_dismiss_overlays(page)
        await page.wait_for_timeout(200)
        if self.mobile:
            ham = page.locator(".mp-hamburger").first
            try:
                if await ham.count() and await ham.is_visible():
                    await self.click(page, ham)
                    await page.wait_for_timeout(500)
            except Exception:
                pass
        link = page.locator("#mp-sidebar a").filter(
            has_text=re.compile(rf"^\s*{re.escape(label)}\s*$")).first
        if not await link.count():
            raise RuntimeError(f"sidebar link '{label}' not found")
        await self.click(page, link)
        await self.settle(page)
        await self.dismiss_overlays(page)

    async def nav_selector(self, page, selector):
        await self.dismiss_overlays(page)
        await self.force_dismiss_overlays(page)
        await page.wait_for_timeout(200)
        if self.mobile:
            ham = page.locator(".mp-hamburger").first
            try:
                if await ham.count() and await ham.is_visible():
                    await self.click(page, ham)
                    await page.wait_for_timeout(500)
            except Exception:
                pass
        link = page.locator(selector).first
        if not await link.count():
            raise RuntimeError(f"nav selector '{selector}' not found")
        await self.click(page, link)
        await self.settle(page)
        await self.dismiss_overlays(page)

    async def goto_home(self, page):
        await page.goto(self.base + "/", wait_until="load")
        await self.settle(page, 0.8)
        await self.dismiss_overlays(page)

    async def goto_dashboard(self, page):
        await page.goto(self.base + "/dashboard/", wait_until="load")
        await self.settle(page)
        # Give late-showing popups (tour / install / welcome) a chance, then kill
        await page.wait_for_timeout(1200)
        await self.dismiss_overlays(page)
        await self.force_dismiss_overlays(page)

    async def run_chapter(self, chapter, scenes_audio):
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
            except Exception as e:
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
        print(f"   encoding {chapter['id']}.mp4 …", end="", flush=True)
        assemble(video, events, mp4)
        print(" ✓", flush=True)
        write_vtt(vtt, events)
        return {"video": f"{self.device}/{mp4.name}",
                "captions": f"{self.device}/{vtt.name}",
                "duration": round(probe_duration(mp4), 1)}


# ---------------------------------------------------------------- scene actions

async def landing_hero(r, page):
    await r.goto_home(page)
    await page.wait_for_timeout(1500)
    await r.dismiss_overlays(page)
    await r.scroll_top(page)
    await r.flash(page, ".mp-landing-hero__title", 2500, pulse=True)
    await r.flash(page, ".mp-landing-hero__ctas", 1800)


async def landing_steps(r, page):
    await r.scroll_to(page, "#how-it-works", "start")
    await r.flash(page, ".mp-landing-steps", 3000, pulse=True)


async def landing_install(r, page):
    await r.scroll_top(page)
    await r.flash(page, "#install-btn", 2000, pulse=True)
    try:
        await page.evaluate("document.getElementById('mp-install-overlay')"
                            ".classList.add('show')")
    except Exception:
        pass
    await page.wait_for_timeout(2400)
    await r.dismiss_overlays(page)


async def go_register(r, page):
    await r.goto_home(page)
    await r.dismiss_overlays(page)
    await r.force_dismiss_overlays(page)
    await page.wait_for_timeout(400)
    await r.flash(page, ".mp-landing-hero__ctas a", 1200)
    try:
        await r.click(page, page.locator(".mp-landing-hero__ctas a").first)
        await r.settle(page)
    except Exception:
        await page.goto(r.base + "/accounts/login/", wait_until="load")
        await r.settle(page)
    try:
        reg_link = page.locator('a[href*="register"]').first
        if await reg_link.count():
            await r.click(page, reg_link)
            await r.settle(page)
    except Exception:
        await page.goto(r.base + "/accounts/register/", wait_until="load")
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
    try:
        toggle = page.locator(".password-wrapper:has(input[name='password1']) .password-toggle").first
        if await toggle.count():
            await r.click(page, toggle)
            await page.wait_for_timeout(1500)
            await r.click(page, toggle)
    except Exception:
        pass
    await r.flash(page, "#pw-strength", 1500, pulse=True)


async def show_referral(r, page):
    await r.scroll_to(page, "input[name='referral_code']")
    await r.flash(page, "input[name='referral_code']", 2200, pulse=True)


async def submit_register(r, page):
    old = page.url
    try:
        btn = page.get_by_role("button", name=re.compile("^Register$", re.I)).first
        if not await btn.count():
            btn = page.locator("button[type='submit']").first
        await r.click(page, btn)
    except Exception as e:
        raise RuntimeError(f"register button not clickable: {e}")
    try:
        await page.wait_for_url(lambda u: u != old, timeout=20000)
    except Exception:
        errs = []
        try:
            errs = await page.locator(".text-red-600, .bg-red-50").all_inner_texts()
        except Exception:
            pass
        raise RuntimeError("registration did not go through: " + " | ".join(e.strip() for e in errs))
    await r.settle(page)
    await r.dismiss_overlays(page)
    await r.force_dismiss_overlays(page)
    r.account_file.write_text(json.dumps(r.account, indent=2))
    print(f"   demo account created: {r.account['username']}  (delete it later)")


async def show_login(r, page):
    await page.context.clear_cookies()
    await r.goto_home(page)
    await page.wait_for_timeout(1500)
    await r.dismiss_overlays(page)
    await page.wait_for_timeout(500)
    await r.dismiss_overlays(page)
    await page.wait_for_timeout(300)
    await r.force_dismiss_overlays(page)

    pill = page.locator(".mp-login-pill").first
    navigated = False
    if await pill.count():
        try:
            await pill.scroll_into_view_if_needed(timeout=4000)
            await pill.click(timeout=4000)
            await r.settle(page, 1.0)
            navigated = True
        except Exception:
            navigated = False
    if not navigated:
        await page.goto(r.base + "/accounts/login/", wait_until="load")
        await r.settle(page, 1.0)

    user = page.locator(
        "input[name='username'], input[name='identifier'], input[name='login']"
    ).first
    if not await user.count():
        user = page.locator("input[type='text']").first
    if await user.count():
        await r.type_into(page, user, r.account["username"])
    passwd = page.locator("input[type='password']").first
    if await passwd.count():
        await r.type_into(page, passwd, r.account["password"])


async def submit_login(r, page):
    old = page.url
    btn = page.locator("button[type='submit']").first
    if not await btn.count():
        btn = page.get_by_role("button", name=re.compile("log in|sign in", re.I)).first
    try:
        await r.click(page, btn)
    except Exception:
        pass
    try:
        await page.wait_for_url(
            lambda u: u != old and "/login" not in u, timeout=20000)
    except Exception:
        try:
            await page.goto(r.base + "/dashboard/", wait_until="load")
        except Exception:
            pass
    await r.settle(page, 1.0)
    await r.dismiss_overlays(page)
    await r.force_dismiss_overlays(page)


async def dash_overview(r, page):
    await r.goto_dashboard(page)
    await page.wait_for_timeout(1000)
    await r.dismiss_overlays(page)
    await r.force_dismiss_overlays(page)
    await r.scroll_top(page)

    # --- Notification bell ---
    notif = None
    notif_sel = None
    for sel in (".mp-header__notif", "#mp-notif-btn", "[data-mp-notif-btn]"):
        loc = page.locator(sel).first
        if await loc.count():
            notif = loc
            notif_sel = sel
            break

    if notif and notif_sel:
        await r.flash(page, notif_sel, 2000, pulse=True)
        try:
            await r.click(page, notif)
            # Verify the panel actually opened
            await page.wait_for_timeout(600)
            opened = False
            for panel_sel in (".mp-notif-panel.show", ".mp-notif-panel",
                              "#mp-notif-panel", "[data-mp-notif-panel]"):
                panel = page.locator(panel_sel).first
                if await panel.count():
                    try:
                        if await panel.is_visible():
                            opened = True
                            break
                    except Exception:
                        pass
            await page.wait_for_timeout(1600)
            # Close the panel — click the bell again (toggles)
            await r.click(page, notif)
            await page.wait_for_timeout(500)
            if not opened:
                print("   ! notif panel did not open after click (bell clicked anyway)")
        except Exception as e:
            print(f"   ! notif click failed: {str(e).splitlines()[0]}")

    # --- H1 title ---
    await r.flash(page, "h1", 1500)

    # --- Summary cards (try several plausible selectors) ---
    card_candidates = [
        r".grid.grid-cols-1.md\:grid-cols-3",
        r".grid.grid-cols-1.md\:grid-cols-2",
        r".grid.grid-cols-1.md\:grid-cols-4",
        r"main .grid.md\:grid-cols-3",
        r"main .grid.md\:grid-cols-2",
        r"main .grid.md\:grid-cols-4",
        r"[data-dash-cards]",
        r"[data-dashboard-cards]",
        r"main .grid",
    ]
    for sel in card_candidates:
        loc = page.locator(sel).first
        if await loc.count():
            await r.scroll_to(page, sel, "center")
            await r.flash(page, sel, 1800)
            break


async def dash_menu(r, page):
    await r.goto_dashboard(page)
    await page.wait_for_timeout(800)
    await r.dismiss_overlays(page)
    await r.force_dismiss_overlays(page)
    await r.scroll_top(page)
    if r.mobile:
        try:
            ham = page.locator(".mp-hamburger").first
            if await ham.count():
                await r.click(page, ham)
                await page.wait_for_timeout(2600)
                await page.mouse.click(400, 450)
                await page.wait_for_timeout(500)
        except Exception:
            pass
    else:
        await r.flash(page, "#mp-sidebar", 3200, pulse=True)


async def dash_no_attachment(r, page):
    await r.goto_dashboard(page)
    await r.dismiss_overlays(page)
    await r.force_dismiss_overlays(page)
    await r.scroll_to(page, "a:has-text('Start an attachment')")
    await r.flash(page, "a:has-text('Start an attachment')", 2200, pulse=True)


async def profile_open(r, page):
    await r.goto_dashboard(page)
    await r.dismiss_overlays(page)
    await r.force_dismiss_overlays(page)
    await r.scroll_top(page)
    pill = page.locator(".mp-profile-pill").first
    if await pill.count():
        await r.flash(page, ".mp-profile-pill", 2200, pulse=True)
        try:
            await r.click(page, pill)
            await r.settle(page, 1.0)
            return
        except Exception:
            pass
    await page.goto(r.base + "/accounts/profile/", wait_until="load")
    await r.settle(page, 1.0)


async def profile_view(r, page):
    await r.flash(page, "h1", 1800)
    await r.scroll_to(page, "form button[type='submit']")
    await r.flash(page, "a:has-text('Change password')", 2000)


async def att_facility(r, page):
    await r.goto_dashboard(page)
    await r.dismiss_overlays(page)
    await r.force_dismiss_overlays(page)
    try:
        await r.nav(page, "Start / Add attachment")
    except Exception:
        await page.goto(r.base + "/attachment/new/", wait_until="load")
        await r.settle(page, 1.0)
        await r.dismiss_overlays(page)
        await r.force_dismiss_overlays(page)
    await page.wait_for_timeout(1600)
    skip = page.locator("#cmp-info-skip").first
    try:
        if await skip.count() and await skip.is_visible():
            await r.click(page, skip)
    except Exception:
        pass
    fac = page.locator("input[name='facility']").first
    if await fac.count():
        await r.move_to(page, fac)
        await r.flash(page, "input[name='facility']", 1600)
        await r.type_into(page, fac, "Demo Community Hospital", delay=40)
        await page.wait_for_timeout(800)


async def att_details(r, page):
    today = date.today()
    fields = [
        ("academic_year", "2025/2026"),
        ("start_date", (today - timedelta(days=14)).isoformat()),
        ("end_date", (today + timedelta(days=30)).isoformat()),
        ("assigned_supervisor_name", "Demo Supervisor"),
        ("report_title", "Vacation Practicum Report"),
        ("course_code", "BHIM 102"),
        ("semester", ""),
    ]
    for name, value in fields:
        try:
            await r.set_field(page, name, value)
        except Exception:
            pass
    await r.flash(page, "[name='report_title']", 1200)


async def att_competencies(r, page):
    await r.scroll_to(page, "#cmp-rows", "start")
    await r.flash(page, "#cmp-rows", 1400)
    add_one = page.locator("#cmp-add-one").first
    if await add_one.count():
        for text in ("Patient registration accuracy",
                     "Medical coding with ICD-10",
                     "Data quality control"):
            try:
                await r.click(page, add_one)
                inputs = page.locator(".cmp-input")
                if await inputs.count():
                    await r.type_into(page, inputs.last, text)
            except Exception:
                pass
    await r.flash(page, ".cmp-mic", 1600)
    await r.flash(page, ".cmp-upload", 2000)


async def att_save(r, page):
    old = page.url
    btn = page.get_by_role("button", name=re.compile("Save attachment", re.I)).first
    if not await btn.count():
        return
    await r.flash(page, "button:has-text('Save attachment')", 1200)
    try:
        await r.click(page, btn)
        await page.wait_for_url(lambda u: u != old, timeout=30000)
    except Exception:
        pass
    await r.settle(page, 1.0)


async def log_open(r, page):
    await r.goto_dashboard(page)
    await r.dismiss_overlays(page)
    await r.force_dismiss_overlays(page)
    try:
        await r.nav(page, "New daily log")
    except Exception:
        await page.goto(r.base + "/logs/new/", wait_until="load")
        await r.settle(page, 1.0)
        await r.dismiss_overlays(page)
        await r.force_dismiss_overlays(page)
    await r.flash(page, "input[x-model='form.date']", 1500, pulse=True)
    unit = page.locator("#unit-input").first
    if await unit.count():
        await r.move_to(page, unit)
        await r.flash(page, "#unit-input", 1500, pulse=True)
        await r.type_into(page, unit, "OPD", delay=80)
        await page.wait_for_timeout(500)


async def log_fill(r, page):
    pairs = [
        ("textarea[x-model='form.activity_summary']",
         "Registered 12 new patients at the OPD.", 24),
        ("textarea[x-model='form.skills_acquired']",
         "Patient registration, NHIS card verification, appointment scheduling, "
         "and health records filing.", 18),
    ]
    for sel, text, delay in pairs:
        await r.flash(page, sel, 1000, pulse=True)
        loc = page.locator(sel).first
        if await loc.count():
            await r.type_into(page, loc, text, delay=delay)
        await r.flash(page, sel, 900)

    await r.flash(page, ".dictate-btn", 1500)

    for sel, text, delay in [
        ("textarea[x-model='form.challenges_faced']",
         "Long queues at the records desk during peak hours.", 22),
        ("textarea[x-model='form.solutions_applied']",
         "Prepared patient folders in advance and staggered appointment slots.", 22),
    ]:
        await r.scroll_to(page, sel, "center")
        await r.flash(page, sel, 1200, pulse=True)
        loc = page.locator(sel).first
        if await loc.count():
            await r.type_into(page, loc, text, delay=delay)


async def log_save(r, page):
    btn = page.get_by_role("button", name=re.compile("Save Log Entry", re.I)).first
    if not await btn.count():
        return
    await r.flash(page, "button:has-text('Save Log Entry')", 1000)
    await r.click(page, btn)
    await page.wait_for_timeout(1800)


async def log_list(r, page):
    try:
        await r.nav(page, "View Logs")
    except Exception:
        await page.goto(r.base + "/logs/", wait_until="load")
        await r.settle(page, 1.0)
        await r.dismiss_overlays(page)
        await r.force_dismiss_overlays(page)
    await r.flash(page, ".modern-card", 2200, pulse=True)


async def ws_add(r, page):
    await r.goto_dashboard(page)
    await r.dismiss_overlays(page)
    await r.force_dismiss_overlays(page)
    try:
        await r.nav(page, "Workshops")
    except Exception:
        await page.goto(r.base + "/workshops/", wait_until="load")
        await r.settle(page, 1.0)
        await r.dismiss_overlays(page)
        await r.force_dismiss_overlays(page)
    await r.set_field(page, "date", date.today().isoformat())
    await r.set_field(page, "activity", "Infection Control Training")
    await r.set_field(page, "type", "Workshop")
    await r.flash(page, "button:has-text('Add Workshop')", 1200)
    btn = page.get_by_role("button", name=re.compile("Add Workshop", re.I)).first
    if await btn.count():
        try:
            await r.click(page, btn)
            await r.settle(page, 1.2)
        except Exception:
            pass


async def report_preview(r, page):
    await r.goto_dashboard(page)
    await r.dismiss_overlays(page)
    await r.force_dismiss_overlays(page)
    try:
        await r.nav(page, "Reports")
    except Exception:
        await page.goto(r.base + "/reports/options/", wait_until="load")
        await r.settle(page, 1.0)
        await r.dismiss_overlays(page)
        await r.force_dismiss_overlays(page)
    await page.wait_for_timeout(1000)


async def report_settings(r, page):
    try:
        close = page.locator("#report-preview-overlay .preview-btn.close").first
        if await close.count() and await close.is_visible():
            await r.click(page, close)
    except Exception:
        pass
    await r.scroll_to(page, "h2:has-text('Cover Page Logo')")
    await r.flash(page, "h2:has-text('Cover Page Logo')", 2000, pulse=True)


async def report_generate(r, page):
    await r.scroll_to(page, "#gen-official-form")
    await r.flash(page, "#gen-official-form", 3000, pulse=True)


async def pptx_templates(r, page):
    await r.goto_dashboard(page)
    await r.dismiss_overlays(page)
    await r.force_dismiss_overlays(page)
    try:
        await r.nav(page, "Presentations")
    except Exception:
        await page.goto(r.base + "/reports/pptx/", wait_until="load")
        await r.settle(page, 1.0)
        await r.dismiss_overlays(page)
        await r.force_dismiss_overlays(page)
    await r.scroll_to(page, "#pptx-grid", "start")
    cards = page.locator(".pptx-card")
    n = await cards.count()
    for i in (2, 4, 0):
        if i < n:
            try:
                await r.click(page, cards.nth(i))
                await page.wait_for_timeout(900)
            except Exception:
                pass
    official = page.locator(".pptx-card[data-key='cohy_classic']").first
    if await official.count():
        try:
            await r.click(page, official)
        except Exception:
            pass
    await r.flash(page, "#live-preview", 2000)


async def pptx_build(r, page):
    await r.scroll_to(page, "#gen-custom-form", "start")
    await r.flash(page, "#gen-custom-form", 3000, pulse=True)


async def ai_open(r, page):
    await r.goto_dashboard(page)
    await r.dismiss_overlays(page)
    await r.force_dismiss_overlays(page)
    btn = page.locator("#mp-ai-btn").first
    if not await btn.count():
        return
    await r.flash(page, "#mp-ai-btn", 2200, pulse=True)
    try:
        await r.click(page, btn)
        await page.wait_for_timeout(600)
    except Exception:
        return
    box = page.locator("#mp-ai-input").first
    if await box.count():
        await r.type_into(page, box, "How many daily logs do I have?")
        if not r.args.skip_ai:
            try:
                await box.press("Enter")
                await page.wait_for_function(
                    "document.querySelectorAll('#mp-ai-body .mp-ai-msg.bot').length >= 2",
                    timeout=40000)
            except Exception:
                pass
            await page.wait_for_timeout(1500)


async def ai_attach(r, page):
    await r.flash(page, "#mp-ai-attach-btn", 1600)
    try:
        hist = page.locator(".mp-ai-hdr-btn", has_text="History").first
        if await hist.count():
            await r.click(page, hist)
            await page.wait_for_timeout(2000)
    except Exception:
        pass
    for sel in ("#mp-ai-history-header .close", ".mp-ai-header__close"):
        try:
            loc = page.locator(sel).first
            if await loc.count():
                await r.click(page, loc)
        except Exception:
            pass


async def sub_plans(r, page):
    await r.goto_dashboard(page)
    await r.dismiss_overlays(page)
    await r.force_dismiss_overlays(page)
    try:
        await r.nav_selector(page, "a.mp-sidebar__subscription")
    except Exception:
        await page.goto(r.base + "/payments/", wait_until="load")
        await r.settle(page, 1.0)
        await r.dismiss_overlays(page)
        await r.force_dismiss_overlays(page)
    await r.scroll_to(page, ".mp-plan-grid")
    await r.flash(page, ".mp-plan-grid", 1400)
    for plan in ("double", "single"):
        loc = page.locator(f"[data-plan-card='{plan}']").first
        if await loc.count():
            try:
                await r.click(page, loc)
                await page.wait_for_timeout(1200)
            except Exception:
                pass


async def sub_pay(r, page):
    await r.scroll_to(page, ".mp-momo-card", "start")
    await r.flash(page, ".mp-momo-card", 1500, pulse=True)
    await r.flash(page, ".mp-copy-btn", 1400)
    ref = page.locator("#mp-reference-input").first
    if await ref.count():
        await r.type_into(page, ref, "MY-MOMO-REFERENCE")
        await page.wait_for_timeout(1200)
        try:
            await ref.fill("")
        except Exception:
            pass


async def all_attachments(r, page):
    await r.goto_dashboard(page)
    await r.dismiss_overlays(page)
    await r.force_dismiss_overlays(page)
    try:
        await r.nav(page, "All Attachments")
    except Exception:
        await page.goto(r.base + "/attachments/", wait_until="load")
        await r.settle(page, 1.0)
        await r.dismiss_overlays(page)
        await r.force_dismiss_overlays(page)
    search = page.locator("#att-search").first
    if await search.count():
        await r.type_into(page, search, "Demo")
        await page.wait_for_timeout(900)
        try:
            await search.fill("")
        except Exception:
            pass
    view_btn = page.locator(".cmp-view-btn").first
    if await view_btn.count():
        try:
            await r.click(page, view_btn)
            await page.wait_for_timeout(2200)
        except Exception:
            pass
    close = page.locator("#cmp-modal-close").first
    if await close.count():
        try:
            await r.click(page, close)
        except Exception:
            pass


async def archive_view(r, page):
    await r.goto_dashboard(page)
    await r.dismiss_overlays(page)
    await r.force_dismiss_overlays(page)
    try:
        await r.nav(page, "Archive")
    except Exception:
        await page.goto(r.base + "/archive/", wait_until="load")
        await r.settle(page, 1.0)
        await r.dismiss_overlays(page)
        await r.force_dismiss_overlays(page)
    sel = page.locator("select[name='type']").first
    if await sel.count():
        await r.move_to(page, sel)
        try:
            await sel.select_option("logs")
            await r.settle(page, 1.5)
            await sel.select_option("attachments")
            await r.settle(page, 1.0)
        except Exception:
            pass


async def settings_page(r, page):
    await r.goto_dashboard(page)
    await r.dismiss_overlays(page)
    await r.force_dismiss_overlays(page)
    try:
        await r.nav(page, "Settings")
    except Exception:
        await page.goto(r.base + "/settings/", wait_until="load")
        await r.settle(page, 1.0)
        await r.dismiss_overlays(page)
        await r.force_dismiss_overlays(page)

    await r.flash(page, ".mp-settings-head h1", 1800, pulse=True)

    await r.scroll_to(page, '[data-setting="theme"]', "center")
    await r.flash(page, '[data-setting="theme"]', 2000, pulse=True)

    dark  = page.locator('[data-setting="theme"] [data-value="dark"]').first
    light = page.locator('[data-setting="theme"] [data-value="light"]').first
    if await dark.count() and await light.count():
        try:
            await r.click(page, dark)
            await page.wait_for_timeout(1500)
            await r.click(page, light)
            await page.wait_for_timeout(1000)
        except Exception:
            pass

    for sel in ('[data-setting="fontSize"]',
                '[data-setting="fontWeight"]',
                '[data-setting="boldness"]',
                '[data-setting="fontFamily"]'):
        await r.flash(page, sel, 1200)

    await r.scroll_to(page, "#mp-kv-version", "center")
    await page.wait_for_timeout(1400)
    await r.scroll_to(page, "#mp-kv-storage-used", "center")
    await page.wait_for_timeout(1200)


async def _needs_admin(r, page):
    raise NotImplementedError(
        "The ambassador chapter needs the admin ambassadors template (File 5). "
        "It is skipped unless you pass --with-admin.")


async def help_contact(r, page):
    await r.goto_dashboard(page)
    await r.dismiss_overlays(page)
    await r.force_dismiss_overlays(page)
    await r.scroll_top(page)
    await r.flash(page, ".mp-header__contact", 2200, pulse=True)
    loc = page.locator(".mp-header__contact").first
    if await loc.count():
        try:
            await r.click(page, loc)
            await r.settle(page, 1.0)
        except Exception:
            await page.goto(r.base + "/accounts/contact/", wait_until="load")
            await r.settle(page, 1.0)
    await r.flash(page, ".mp-wa-btn", 2200)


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
    ap.add_argument("--base-url", default=os.environ.get("TOUR_BASE_URL"))
    ap.add_argument("--devices", default="phone,desktop")
    ap.add_argument("--chapters", default="")
    ap.add_argument("--out", default="tour_out")
    ap.add_argument("--lang", default="en", choices=["en", "en-NG", "twi"])
    ap.add_argument("--voice", default=os.environ.get("TOUR_VOICE", ""))
    ap.add_argument("--rate", default="-4%")
    ap.add_argument("--with-admin", action="store_true")
    ap.add_argument("--skip-ai", action="store_true")
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()

    if not args.base_url:
        sys.exit("Give your site address with --base-url (or set TOUR_BASE_URL).")
    if not args.voice:
        args.voice = "en-NG-EzinneNeural" if args.lang in ("en-NG", "twi") else "en-US-AriaNeural"

    need("ffmpeg"); need("ffprobe")
    try:
        from playwright.async_api import async_playwright
        import edge_tts  # noqa: F401
    except ImportError as e:
        sys.exit(f"Missing package: {e.name}. Run: pip install playwright edge-tts")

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


if __name__ == "__main__":
    asyncio.run(main())