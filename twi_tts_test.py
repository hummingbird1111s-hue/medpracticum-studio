import os, sys, wave
from dotenv import load_dotenv
load_dotenv()

from google import genai
from google.genai import types

key = os.environ.get("GEMINI_API_KEY")
if not key:
    sys.exit("GEMINI_API_KEY not found in .env")

print(f"Key loaded: {len(key)} chars, starts with {key[:4]}...")

client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})

MODEL = "gemini-3.1-flash-tts-preview"
TEXT  = "Akwaaba ba MedPracticum Studio. Yɛbɛfa wo akwantu mu wɔ ɔkwan biara so."
VOICE = "Kore"

print(f"Model: {MODEL}  Voice: {VOICE}")
print(f"Text:  {TEXT}")

config = types.GenerateContentConfig(
    response_modalities=["AUDIO"],
    speech_config=types.SpeechConfig(
        voice_config=types.VoiceConfig(
            prebuilt_voice_config=types.PrebuiltVoiceConfig(
                voice_name=VOICE
            )
        )
    ),
)

try:
    resp = client.models.generate_content(
        model=MODEL,
        contents=TEXT,
        config=config,
    )
except Exception as e:
    print(f"❌ API call failed: {type(e).__name__}: {e}")
    sys.exit(1)

audio_bytes = None
for part in resp.candidates[0].content.parts:
    if hasattr(part, "inline_data") and part.inline_data and part.inline_data.data:
        audio_bytes = part.inline_data.data
        mime = getattr(part.inline_data, "mime_type", "unknown")
        print(f"✓ Got audio: mime={mime}, bytes={len(audio_bytes)}")
        break

if not audio_bytes:
    print("❌ No audio in response")
    print(resp)
    sys.exit(1)

# Save INSIDE the project folder — path Python and Explorer both understand
out = os.path.abspath("twi_test.wav")
with wave.open(out, "wb") as wf:
    wf.setnchannels(1)
    wf.setsampwidth(2)
    wf.setframerate(24000)
    wf.writeframes(audio_bytes)

print(f"✓ Saved WAV → {out}  ({os.path.getsize(out)} bytes)")
print(f"  Play:  explorer twi_test.wav")
