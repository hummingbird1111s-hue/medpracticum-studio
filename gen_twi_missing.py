"""
Regenerate ONLY the missing Twi narration WAVs.

Reads tour/script_twi.py, compares against tour_out/twi/audio/,
and calls gemini-2.5-flash-preview-tts for each missing file.
Prints each generation so you can watch progress.
"""
import os
import sys
import time
import wave
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(dotenv_path=ROOT / ".env")
sys.path.insert(0, str(ROOT / "tour"))

from script_twi import CHAPTERS  # noqa: E402
from google import genai          # noqa: E402
from google.genai import types    # noqa: E402

MODEL = "gemini-2.5-flash-preview-tts"
VOICE = "Zephyr"
OUT_DIR = ROOT / "tour_out" / "twi" / "audio"
GAP_SECONDS = 60   # free-tier friendly: pause between calls

OUT_DIR.mkdir(parents=True, exist_ok=True)

key = os.environ.get("GEMINI_API_KEY")
if not key:
    sys.exit("GEMINI_API_KEY not found in .env")

client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})

CFG = types.GenerateContentConfig(
    response_modalities=["AUDIO"],
    speech_config=types.SpeechConfig(
        voice_config=types.VoiceConfig(
            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=VOICE)
        )
    ),
)


def synth(text: str) -> bytes:
    resp = client.models.generate_content(model=MODEL, contents=text, config=CFG)
    if not resp.candidates or not resp.candidates[0].content.parts:
        raise RuntimeError("empty response")
    for part in resp.candidates[0].content.parts:
        if getattr(part, "inline_data", None) and part.inline_data.data:
            return part.inline_data.data
    raise RuntimeError("no audio in response")


def write_wav(pcm: bytes, out: Path) -> None:
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(pcm)


# Collect what needs regenerating
missing = []
for ch in CHAPTERS:
    for sc in ch["scenes"]:
        out = OUT_DIR / f"{ch['id']}_{sc['id']}.wav"
        if not out.exists() or out.stat().st_size < 1000:
            missing.append((ch["id"], sc["id"], sc["say"], out))

if not missing:
    print("✓ All Twi audio files are already present. Nothing to do.")
    sys.exit(0)

print(f"Found {len(missing)} missing file(s). Generating now...\n")

for i, (ch_id, sc_id, text, out) in enumerate(missing, 1):
    print(f"[{i}/{len(missing)}] {ch_id}/{sc_id} ... ", end="", flush=True)
    for attempt in range(3):
        try:
            pcm = synth(text)
            write_wav(pcm, out)
            print(f"✓ ({len(pcm)} bytes)")
            break
        except Exception as e:
            err = str(e).splitlines()[0][:120]
            print(f"(attempt {attempt + 1} failed: {err}) ", end="", flush=True)
            if attempt < 2:
                print("waiting 60s... ", end="", flush=True)
                time.sleep(60)
    else:
        print("❌ FAILED")

    if i < len(missing):
        print(f"   sleeping {GAP_SECONDS}s before next file (free-tier safety)...")
        time.sleep(GAP_SECONDS)

print("\nDone.")