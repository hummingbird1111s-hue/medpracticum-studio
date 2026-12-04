import os, sys, wave
from dotenv import load_dotenv
load_dotenv()

from google import genai
from google.genai import types

key = os.environ.get("GEMINI_API_KEY")
if not key:
    sys.exit("GEMINI_API_KEY not found in .env")

client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})

MODEL = "gemini-3.1-flash-tts-preview"
TEXT  = "Akwaaba ba MedPracticum Studio. Yɛbɛfa wo akwantu mu wɔ ɔkwan biara so."
VOICES = ["Kore", "Zephyr", "Puck", "Charon", "Fenrir"]

config_template = lambda v: types.GenerateContentConfig(
    response_modalities=["AUDIO"],
    speech_config=types.SpeechConfig(
        voice_config=types.VoiceConfig(
            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=v)
        )
    ),
)

for voice in VOICES:
    print(f"\n▶ Generating: {voice}")
    try:
        resp = client.models.generate_content(
            model=MODEL,
            contents=TEXT,
            config=config_template(voice),
        )
    except Exception as e:
        print(f"  ❌ {type(e).__name__}: {e}")
        continue

    audio_bytes = None
    for part in resp.candidates[0].content.parts:
        if hasattr(part, "inline_data") and part.inline_data and part.inline_data.data:
            audio_bytes = part.inline_data.data
            break

    if not audio_bytes:
        print(f"  ❌ no audio in response")
        continue

    out = os.path.abspath(f"twi_voice_{voice.lower()}.wav")
    with wave.open(out, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(audio_bytes)
    print(f"  ✓ saved → {out}  ({os.path.getsize(out)} bytes)")

print("\nDone. Play each file and pick the best-sounding voice.")
