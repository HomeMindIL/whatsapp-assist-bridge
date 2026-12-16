"""Voice notes: the audio of a WhatsApp message -> text, with a speech-to-text engine of Home Assistant.

The audio lives in memory only, for the length of one message. It is never written to disk and never logged.
It is sent to one place: the speech-to-text engine that is set up in Home Assistant (the one of the preferred
voice assistant, unless another one was picked in the options of the integration).
"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterable
import logging
import shutil

from homeassistant.core import HomeAssistant
from homeassistant.util import language as language_util

_LOGGER = logging.getLogger(__name__)

MAX_VOICE_BYTES = 2 * 1024 * 1024  # a minute of a voice note is about 0.2 MB
MAX_VOICE_SECONDS = 60
MAX_TRANSCRIPT = 1000  # characters
DECODE_TIMEOUT = 20  # seconds
STT_TIMEOUT = 45  # seconds
PCM_RATE = 16000  # what every engine gets from Home Assistant's own voice assistants: 16 kHz, 16 bit, mono
PCM_BYTES_PER_SECOND = PCM_RATE * 2
CHUNK = 4096

OK, NO_ENGINE, TOO_LONG, FAILED = "ok", "no_engine", "too_long", "failed"


def _stt(hass: HomeAssistant):
    """Home Assistant's speech-to-text component, or None when it is not set up."""
    if "stt" not in hass.config.components:
        return None
    from homeassistant.components import stt  # noqa: PLC0415 - optional: the bridge works without it
    return stt


def _preferred_pipeline(hass: HomeAssistant):
    """The preferred voice assistant (Settings > Voice assistants), or None."""
    if "assist_pipeline" not in hass.config.components:
        return None
    try:
        from homeassistant.components import assist_pipeline  # noqa: PLC0415
        return assist_pipeline.async_get_pipeline(hass)
    except Exception:  # noqa: BLE001 - no pipeline yet, or an older layout: the default engine is used
        return None


def find_engine(hass: HomeAssistant, configured: str | None, language: str) -> tuple[object | None, str | None]:
    """(engine, language tag for that engine).

    The engine: the one picked in the options; else the one of the preferred voice assistant; else Home
    Assistant's default. (None, None) = there is no engine. (engine, None) = it cannot do this language.
    """
    stt = _stt(hass)
    if stt is None:
        return None, None
    pipeline = _preferred_pipeline(hass)
    engine = None
    for engine_id in (configured, getattr(pipeline, "stt_engine", None), stt.async_default_engine(hass)):
        if engine_id and (engine := stt.async_get_speech_to_text_engine(hass, engine_id)) is not None:
            break
    if engine is None:
        return None, None
    supported = list(engine.supported_languages)
    fits = language_util.matches(language, supported, hass.config.country)
    wanted = getattr(pipeline, "stt_language", None)
    if wanted in fits:
        return engine, wanted  # the dialect the owner chose for the voice assistant
    return engine, (fits[0] if fits else None)


def _ffmpeg(hass: HomeAssistant) -> str | None:
    if "ffmpeg" in hass.config.components:
        try:
            from homeassistant.components.ffmpeg import get_ffmpeg_manager  # noqa: PLC0415
            return get_ffmpeg_manager(hass).binary
        except Exception:  # noqa: BLE001
            pass
    return shutil.which("ffmpeg")


async def decode(hass: HomeAssistant, data: bytes) -> bytes | None:
    """Any audio WhatsApp sends -> raw 16 kHz, 16 bit, mono samples. Through pipes: nothing touches the disk.

    Stops a little after the allowed length, so a long file cannot fill the memory. None = could not decode.
    """
    binary = _ffmpeg(hass)
    if not binary:
        return None
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            # only the pipe may be read: a file that names other files or addresses inside it gets nowhere
            binary, "-hide_banner", "-loglevel", "error", "-nostdin", "-protocol_whitelist", "pipe", "-i", "pipe:0", "-vn",
            "-t", str(MAX_VOICE_SECONDS + 2), "-f", "s16le", "-acodec", "pcm_s16le", "-ac", "1", "-ar", str(PCM_RATE),
            "pipe:1",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(data), DECODE_TIMEOUT)
    except (OSError, asyncio.TimeoutError, ValueError) as err:
        _LOGGER.warning("WhatsApp voice note: the audio could not be decoded (%s)", type(err).__name__)
        if proc is not None and proc.returncode is None:
            proc.kill()
        return None
    return out or None


async def _chunks(data: bytes) -> AsyncIterable[bytes]:
    for i in range(0, len(data), CHUNK):
        yield data[i:i + CHUNK]


def _metadata(stt, engine, language: str, fmt: str):
    """The description of the audio for the engine, or None when the engine does not take that kind."""
    wav = fmt == "wav"
    meta = stt.SpeechMetadata(
        language=language,
        format=stt.AudioFormats.WAV if wav else stt.AudioFormats.OGG,
        codec=stt.AudioCodecs.PCM if wav else stt.AudioCodecs.OPUS,
        bit_rate=stt.AudioBitRates.BITRATE_16, sample_rate=stt.AudioSampleRates.SAMPLERATE_16000,
        channel=stt.AudioChannels.CHANNEL_MONO)
    return meta if engine.check_metadata(meta) else None


async def to_text(hass: HomeAssistant, audio: bytes, mime_type: str, engine, language: str) -> tuple[str, str]:
    """(status, transcript). status: OK, TOO_LONG or FAILED. Never guesses: no clear text = FAILED."""
    stt = _stt(hass)
    if stt is None or engine is None or not audio:
        return FAILED, ""
    meta, payload = None, b""
    pcm = await decode(hass, audio)
    if pcm:
        if len(pcm) > MAX_VOICE_SECONDS * PCM_BYTES_PER_SECOND:
            return TOO_LONG, ""
        meta, payload = _metadata(stt, engine, language, "wav"), pcm
    if meta is None and "ogg" in (mime_type or "").lower():
        # no ffmpeg here (or the engine wants no raw samples): some engines take WhatsApp's own OGG/Opus as it is
        meta, payload = _metadata(stt, engine, language, "ogg"), audio
    if meta is None:
        _LOGGER.warning("WhatsApp voice note: no way to hand the audio to the speech-to-text engine "
                        "(ffmpeg %s, engine takes %s)", "decoded it" if pcm else "is missing or failed",
                        [str(f) for f in engine.supported_formats])
        return FAILED, ""
    # entities count the use in their state; old-style providers only have the plain method
    process = getattr(engine, "internal_async_process_audio_stream", None) or engine.async_process_audio_stream
    try:
        result = await asyncio.wait_for(process(meta, _chunks(payload)), STT_TIMEOUT)
    except Exception as err:  # noqa: BLE001 - whatever the engine raises, the person gets a clear answer
        _LOGGER.warning("WhatsApp voice note: speech-to-text failed (%s)", type(err).__name__)
        return FAILED, ""
    text = " ".join((result.text or "").split())
    if result.result != stt.SpeechResultState.SUCCESS or not text:
        _LOGGER.debug("WhatsApp voice note: nothing understood (engine result: %s)", result.result)
        return FAILED, ""
    _LOGGER.debug("WhatsApp voice note: understood %d characters from %.1f s of audio (%s, %s)", len(text),
                  len(payload) / PCM_BYTES_PER_SECOND if meta.format == stt.AudioFormats.WAV else 0.0,
                  meta.format, meta.language)
    return OK, text[:MAX_TRANSCRIPT]
