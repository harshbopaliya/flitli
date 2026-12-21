"""Paid, fixed synthetic round trips. No desktop, microphone or agent tools."""
import argparse
import asyncio
import json
import time

import httpx

from flitli.config import Config, load_env_files
from flitli.voice import audio, tts
from flitli.voice.sarvam_stream import SarvamStreamSTT
from flitli.voice.translate import translate

ORIGIN = "https://api.sarvam.ai"
SAMPLES = {"gu": "ગુજરાતની રાજધાની કઈ છે?", "en": "What is the capital of Gujarat?"}


async def trial(client, chat, key, lang, bridge=False):
    stage = "sample"
    start = time.perf_counter()
    metrics = {"language": lang}

    def mark(name):
        metrics.setdefault(name, round(1000 * (time.perf_counter() - start)))

    warm = stt = None
    try:
        wav = tts.synthesize(SAMPLES[lang], lang, key, ORIGIN, client)
        pcm = audio.resample(*audio.read_wav(wav))
        if not 0 < audio.seconds(pcm) < 10:
            raise ValueError("Invalid sample duration")
        metrics["audio_ms"] = round(audio.seconds(pcm) * 1000)
        stage = "realtime"
        stt = SarvamStreamSTT(key, language=lang, mode="translate" if lang == "gu" else "transcribe")
        start = time.perf_counter()
        warm = asyncio.create_task(chat.head(ORIGIN, timeout=2))

        async def blocks():
            for i in range(0, len(pcm), 1600):
                end = min(i + 1600, len(pcm))
                await asyncio.sleep(max(0, start + end / (audio.RATE * 2) - time.perf_counter()))
                mark("first_block_ms")
                yield pcm[i:end]
            mark("end_ms")

        result = await stt.realtime(blocks(), lambda _: mark("partial_ms"))
        mark("final_ms")
        metrics["transcript"] = result.text
        if not result.text:
            return
        stage = "answer"
        payload = {"model": "sarvam-105b", "messages": [
            {"role": "system", "content": "Reply with just the city name in " +
             ("Gujarati" if lang == "gu" and not bridge else "English")},
            {"role": "user", "content": result.text}],
            "stream": True, "max_tokens": 40, "reasoning_effort": None}
        answer = ""
        async with chat.stream("POST", ORIGIN + "/v1/chat/completions",
                           headers={"api-subscription-key": key}, json=payload) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if line.startswith("data:") and line[5:].strip() != "[DONE]":
                    for choice in json.loads(line[5:]).get("choices", []):
                        chunk = choice["delta"].get("content")
                        if chunk:
                            mark("first_token_ms")
                            answer += chunk
        metrics["answer"] = answer
        if bridge and answer.strip() and lang == "gu":
            stage = "translate"
            answer = await asyncio.to_thread(translate, answer[:60], lang, key, ORIGIN, client)
            metrics["translation"] = answer
            mark("translation_ms")
        if answer.strip():
            stage = "reply speech"
            await asyncio.to_thread(tts.synthesize, answer[:60], lang, key, ORIGIN, client)
            mark("reply_ready_ms")
            metrics["after_audio_ms"] = metrics["reply_ready_ms"] - metrics["audio_ms"]
    except Exception as error:
        metrics["failed"] = stage
        metrics["error"] = type(error).__name__
        metrics["status"] = getattr(getattr(error, "response", None), "status_code", client.last_status)
    finally:
        if stt:
            metrics["buffered_retry"] = stt.retried
        print(json.dumps(metrics), flush=True)
        if warm:
            warm.cancel()
            await asyncio.gather(warm, return_exceptions=True)
        if stt:
            await stt.wait_closed()


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--paid", action="store_true", required=True)
    parser.add_argument("--english-brain", action="store_true", help="Translate the English answer back to Gujarati")
    args = parser.parse_args()
    load_env_files()
    key = Config().api_key("sarvam")
    if not key:
        raise SystemExit("Set SARVAM_API_KEY")
    with httpx.Client(timeout=20, trust_env=False) as client:
        client.last_status = None
        client.event_hooks["response"].append(lambda response: setattr(client, "last_status", response.status_code))
        async with httpx.AsyncClient(timeout=20, trust_env=False) as chat:
            for lang in SAMPLES:
                client.last_status = None
                await trial(client, chat, key, lang, args.english_brain)


if __name__ == "__main__":
    asyncio.run(main())
