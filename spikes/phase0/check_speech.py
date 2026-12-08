"""Phase 0 check: text-to-speech samples and a speech-to-text round trip.

Part A synthesises the sentences the agent will actually say (read-back,
filler, numbers) with Bulbul v3 and v4 Flash, in Hindi (Devanagari vs
romanised), English and Telugu. The WAV files are for a person to listen to:
pronunciation of brand names, numbers and ₹ amounts can only be judged by ear.

Part B sends synthesised speech back through Saaras v4 (REST) in transcribe and
codemix modes, and records the transcript, the detected language and whether
numbers come back as digits or words. This is clean synthetic speech, so it says
nothing about accuracy on real callers; it answers format questions only.

Usage:
    .venv/bin/python spikes/phase0/check_speech.py
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import time

from sarvamai import AsyncSarvamAI

import common as c

TTS_SAMPLES = [
    ("readback_hi_devanagari", "hi-IN",
     "तो आपका ऑर्डर है: Parachute Coconut Oil 500 ml, 15 पीस; Saffola Gold 1 litre, 10 पैक। कुल ₹4,320। क्या मैं ये ऑर्डर प्लेस कर दूँ?"),
    ("readback_hi_all_devanagari", "hi-IN",
     "तो आपका ऑर्डर है: पैराशूट कोकोनट ऑयल 500 ml, 15 पीस; सफ़ोला गोल्ड 1 लीटर, 10 पैक। कुल ₹4,320। क्या मैं ये ऑर्डर प्लेस कर दूँ?"),
    ("readback_hi_romanised", "hi-IN",
     "To aapka order hai: Parachute Coconut Oil 500 ml, 15 piece; Saffola Gold 1 litre, 10 pack. Kul ₹4,320. Kya main ye order place kar doon?"),
    ("readback_en", "en-IN",
     "So your order is: Parachute Coconut Oil 500 ml, 15 pieces; Saffola Gold 1 litre, 10 packs. Total ₹4,320. Shall I place this order?"),
    ("readback_te", "te-IN",
     "మీ ఆర్డర్: Parachute Coconut Oil 500 ml, 15 పీసులు; Saffola Gold 1 litre, 10 ప్యాక్‌లు. మొత్తం ₹4,320. ఈ ఆర్డర్ ప్లేస్ చేయమంటారా?"),
    ("numbers_hi", "hi-IN", "Saffola Gold 5 litre का रेट ₹820 है, और 1,25,000 रुपये का ऑर्डर 12 पैक का है।"),
    ("opening_hi", "hi-IN",
     "नमस्ते! मैं Marico डिस्ट्रीब्यूटर की तरफ़ से AI असिस्टेंट बोल रहा हूँ। क्या मैं नेशनल स्टोर्स से बात कर रहा हूँ?"),
    ("filler_hi", "hi-IN", "बस एक सेकंड।"),
    ("filler_te", "te-IN", "ఒక్క సెకను."),
]

# Retailer-style utterances with numbers spoken as words, to see how Saaras writes them.
STT_ONLY = [
    ("qty_words_hi", "hi-IN", "पैराशूट पाँच सौ एम एल के पंद्रह पीस दे दीजिए"),
    ("qty_words_hinglish", "hi-IN", "Parachute पाँच सौ ml के पचास piece भेज दो"),
    ("qty_words_en", "en-IN", "Send fifteen pieces of Parachute five hundred ml"),
    ("qty_words_te", "te-IN", "పారాచూట్ ఐదు వందల ఎం ఎల్ పదిహేను పీసులు పంపండి"),
    ("affirm_hi", "hi-IN", "हाँ जी, कन्फर्म कर दीजिए"),
    ("switch_en", "en-IN", "Actually, can we continue in English please?"),
]

TTS_MODELS = {"bulbul:v3": {"speaker": c.TTS_VOICE}, "bulbul:v4-flash": {}}


async def tts(client: AsyncSarvamAI, text: str, lang: str, model: str, extra: dict) -> tuple[bytes | None, float, str | None]:
    t0 = time.perf_counter()
    try:
        resp = await client.text_to_speech.convert(text=text, target_language_code=lang, model=model,
                                                   speech_sample_rate=16000, **extra)
        return base64.b64decode(resp.audios[0]), time.perf_counter() - t0, None
    except Exception as e:
        return None, time.perf_counter() - t0, f"{type(e).__name__}: {str(e)[:300]}"


async def stt(client: AsyncSarvamAI, wav: bytes, mode: str) -> dict:
    t0 = time.perf_counter()
    try:
        resp = await client.speech_to_text.transcribe(file=("audio.wav", wav, "audio/wav"), model=c.STT_MODEL,
                                                      mode=mode, language_code="unknown")
        return {"transcript": resp.transcript, "language": resp.language_code,
                "language_probability": resp.language_probability, "seconds": round(time.perf_counter() - t0, 3),
                "has_digits": bool(re.search(r"\d", resp.transcript or ""))}
    except Exception as e:
        return {"error": f"{type(e).__name__}: {str(e)[:300]}", "seconds": round(time.perf_counter() - t0, 3)}


async def main() -> None:
    client = AsyncSarvamAI(api_subscription_key=c.sarvam_key())
    out = c.OUT_DIR / "speech"
    out.mkdir(parents=True, exist_ok=True)
    results = {"tts": [], "stt": []}

    print("Part A: text-to-speech samples")
    v3_audio = {}
    for sid, lang, text in TTS_SAMPLES:
        for model, extra in TTS_MODELS.items():
            wav, secs, err = await tts(client, text, lang, model, extra)
            path = out / f"{sid}__{model.replace(':', '_')}.wav"
            if wav:
                path.write_bytes(wav)
                if model == "bulbul:v3":
                    v3_audio[sid] = (lang, text, wav)
            results["tts"].append({"sample": sid, "model": model, "lang": lang, "seconds": round(secs, 3),
                                   "file": path.name if wav else None, "error": err})
            print(f"  {sid:28} {model:16} {secs:5.2f}s  {'saved ' + path.name if wav else 'ERROR ' + str(err)}")

    print("\nPart B: speech-to-text round trip (Saaras, synthetic speech)")
    for sid, lang, text in STT_ONLY:
        wav, _, err = await tts(client, text, lang, "bulbul:v3", TTS_MODELS["bulbul:v3"])
        if wav:
            (out / f"{sid}__input.wav").write_bytes(wav)
            v3_audio[sid] = (lang, text, wav)
        else:
            print(f"  {sid}: TTS failed {err}")
    for sid, (lang, text, wav) in v3_audio.items():
        for mode in ("transcribe", "codemix"):
            r = await stt(client, wav, mode)
            row = {"sample": sid, "spoken_language": lang, "mode": mode, "source_text": text, **r}
            results["stt"].append(row)
            if "error" in r:
                print(f"  {sid:28} {mode:10} ERROR {r['error']}")
            else:
                print(f"  {sid:28} {mode:10} {r['seconds']:5.2f}s lang={r['language']} p={r['language_probability']} "
                      f"digits={r['has_digits']}  {r['transcript']}")

    (c.OUT_DIR / "speech_results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False))
    print(f"\nSaved WAVs to {out} and results to {c.OUT_DIR / 'speech_results.json'}")


if __name__ == "__main__":
    asyncio.run(main())
