import os, sys, wave
from pathlib import Path
from dotenv import load_dotenv

# Explicit path — works from file OR stdin
load_dotenv(dotenv_path=Path(".env").resolve())

from google import genai
from google.genai import types

key = os.environ.get("GEMINI_API_KEY")
if not key:
    sys.exit("GEMINI_API_KEY not found in .env")

print(f"Key: {len(key)} chars, starts with {key[:4]}...")
client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})

try:
    resp = client.models.generate_content(
        model="gemini-2.5-flash-preview-tts",
        contents="Akwaaba ba MedPracticum Studio.",
        config=types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Zephyr")
                )
            ),
        ),
    )
    audio = None
    for part in resp.candidates[0].content.parts:
        if hasattr(part, "inline_data") and part.inline_data and part.inline_data.data:
            audio = part.inline_data.data
            break
    if not audio:
        print("⚠ No audio returned — try Option A or C")
        sys.exit(2)

    out = Path("quota_test.wav").resolve()
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(24000)
        wf.writeframes(audio)
    print(f"✅ 2.5 model WORKS — saved {out.stat().st_size} bytes → {out}")
    print("   → 2.5 has separate quota. Finish the tour today.")
    sys.exit(0)

except Exception as e:
    msg = str(e)
    if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
        print(f"❌ 2.5 model also quota-exhausted (shared bucket).")
        print(f"   {msg[:200]}")
        print("   → Go to Option A (billing) or Option C (wait 3 days).")
    else:
        print(f"❌ 2.5 model failed: {type(e).__name__}: {msg[:300]}")
    sys.exit(1)
