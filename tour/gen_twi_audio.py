"""
Generate Twi narration audio for the tour using Gemini TTS (voice: Zephyr).
Outputs one WAV per scene to <out>/twi/audio/<chapter_id>_<scene_id>.wav

Usage:
    python tour/gen_twi_audio.py
    python tour/gen_twi_audio.py --out tour_out
"""
import os, sys, wave, time, argparse
from pathlib import Path
from dotenv import load_dotenv
_env_file = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(dotenv_path=_env_file)

from google import genai
from google.genai import types

# Make imports work whether run as `python tour/gen_twi_audio.py` or `python -m tour.gen_twi_audio`
sys.path.insert(0, str(Path(__file__).parent))
from script_twi import CHAPTERS

MODEL = "gemini-2.5-flash-preview-tts"
VOICE = "Zephyr"

def text_to_pcm(client, text):
    config = types.GenerateContentConfig(
        response_modalities=["AUDIO"],
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=VOICE)
            )
        ),
    )
    resp = client.models.generate_content(model=MODEL, contents=text, config=config)
    for part in resp.candidates[0].content.parts:
        if hasattr(part, "inline_data") and part.inline_data and part.inline_data.data:
            return part.inline_data.data
    raise RuntimeError("No audio in response")

def write_wav(path, pcm_bytes):
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(pcm_bytes)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="tour_out", help="Base output folder (default: tour_out)")
    args = ap.parse_args()

    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        sys.exit("GEMINI_API_KEY not found in .env")

    out_dir = Path(args.out) / "twi" / "audio"
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"Output: {out_dir.resolve()}")
    print(f"Voice:  {VOICE}   Model: {MODEL}\n")

    client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})

    total = sum(len(ch["scenes"]) for ch in CHAPTERS)
    done, skipped, failed = 0, 0, []

    for chapter in CHAPTERS:
        for scene in chapter["scenes"]:
            ch_id, sc_id = chapter["id"], scene["id"]
            text = scene.get("say", "").strip()
            if not text:
                print(f"  ⊘ {ch_id}/{sc_id}  (no text)")
                skipped += 1
                continue

            out_path = out_dir / f"{ch_id}_{sc_id}.wav"
            if out_path.exists() and out_path.stat().st_size > 1000:
                print(f"  ✓ {ch_id}/{sc_id}  (exists, {out_path.stat().st_size} b)")
                skipped += 1
                continue

            print(f"  ▶ {ch_id}/{sc_id}  ({len(text)} chars)")
            try:
                pcm = text_to_pcm(client, text)
                write_wav(out_path, pcm)
                done += 1
                print(f"    ✓ {out_path.stat().st_size} bytes")
            except Exception as e:
                print(f"    ❌ {type(e).__name__}: {e}")
                failed.append(f"{ch_id}/{sc_id}")

            time.sleep(0.5)

    print(f"\n{'='*55}")
    print(f"Done: {done}  Skipped: {skipped}  Failed: {len(failed)}  Total: {total}")
    if failed:
        print("Failed:", ", ".join(failed))
        sys.exit(1)

if __name__ == "__main__":
    main()
