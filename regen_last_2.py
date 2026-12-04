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
GAP = 60

key = os.environ.get("GEMINI_API_KEY")
if not key: sys.exit("GEMINI_API_KEY not found in .env")
client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})

def synth(text):
    # We remove system_instruction because some API versions reject it for TTS
    cfg = types.GenerateContentConfig(
        response_modalities=["AUDIO"],
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=VOICE)
            )
        )
    )
    
    # TRICK: If the text looks like a command, prepend "Narration: "
    # so the model reads it instead of trying to execute it.
    if "Hwɛ sɛ" in text or "Ka" in text:
        text = "Narration: " + text
        
    resp = client.models.generate_content(model=MODEL, contents=text, config=cfg)
    
    if not resp.candidates or not resp.candidates[0].content.parts:
        raise RuntimeError("Empty response")
        
    for part in resp.candidates[0].content.parts:
        if hasattr(part, "inline_data") and part.inline_data and part.inline_data.data:
            return part.inline_data.data
    raise RuntimeError("No audio")

missing = []
for ch in CHAPTERS:
    for sc in ch["scenes"]:
        text = sc.get("say", "").strip()
        out = OUT_DIR / f"{ch['id']}_{sc['id']}.wav"
        if text and (not out.exists() or out.stat().st_size < 1000):
            missing.append((ch["id"], sc["id"], text, out))

if not missing:
    print("✓ All files are already present!")
    sys.exit(0)

print(f"Found {len(missing)} missing files. Generating now...\n")

for i, (ch_id, sc_id, text, out) in enumerate(missing, 1):
    print(f"[{i}/{len(missing)}] {ch_id}/{sc_id} ... ", end="", flush=True)
    success = False
    
    for attempt in range(3):
        try:
            pcm = synth(text)
            with wave.open(str(out), "wb") as wf:
                wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(24000)
                wf.writeframes(pcm)
            print("✓")
            success = True
            break
        except Exception as e:
            err = str(e).split("'")[1] if "'" in str(e) else str(e)[:50]
            print(f"(attempt {attempt+1} failed: {err}) ", end="", flush=True)
            if attempt < 2:
                print("waiting 60s... ", end="", flush=True)
                time.sleep(60)
                
    if not success:
        print("❌ FAILED")
        
    if i < len(missing):
        time.sleep(GAP)
