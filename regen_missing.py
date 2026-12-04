import os, sys, wave, time
from pathlib import Path
from dotenv import load_dotenv
load_dotenv(dotenv_path=Path(__file__).parent / ".env")
sys.path.insert(0, str(Path(__file__).parent / "tour"))
from script_twi import CHAPTERS
from google import genai
from google.genai import types

MODEL = "gemini-2.5-flash-preview-tts"
VOICE = "Zephyr"
OUT_DIR = Path("tour_out/twi/audio")
GAP = 60  # guaranteed safe spacing

key = os.environ.get("GEMINI_API_KEY")
if not key: sys.exit("GEMINI_API_KEY not found in .env")
client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})

def synth(text):
    cfg = types.GenerateContentConfig(
        response_modalities=["AUDIO"],
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=VOICE)
            )
        ),
    )
    resp = client.models.generate_content(model=MODEL, contents=text, config=cfg)
    for part in resp.candidates[0].content.parts:
        if hasattr(part, "inline_data") and part.inline_data and part.inline_data.data:
            return part.inline_data.data
    raise RuntimeError("No audio returned")

missing = []
for ch in CHAPTERS:
    for sc in ch["scenes"]:
        text = sc.get("say", "").strip()
        out = OUT_DIR / f"{ch['id']}_{sc['id']}.wav"
        if text and (not out.exists() or out.stat().st_size < 1000):
            missing.append((ch["id"], sc["id"], text, out))

if not missing:
    print("✓ Nothing missing — all files present")
    sys.exit(0)

print(f"Missing: {len(missing)} files. Generating with {GAP}s pauses...")
for i, (ch_id, sc_id, text, out) in enumerate(missing, 1):
    print(f"[{i}/{len(missing)}] {ch_id}/{sc_id} ... ", end="", flush=True)
    try:
        pcm = synth(text)
        with wave.open(str(out), "wb") as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(24000)
            wf.writeframes(pcm)
        print("✓")
    except Exception as e:
        print(f"❌ {str(e)[:100]}")
    if i < len(missing):
        time.sleep(GAP)
