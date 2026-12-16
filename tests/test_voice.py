"""Voice notes: download from WhatsApp, speech-to-text with an engine of Home Assistant, then the normal text path.

Meta's servers and the speech-to-text engine are stand-ins; the decoding is tested with the real ffmpeg when
this machine has one. Numbers and addresses are fictional.
"""

import json
import shutil
import subprocess
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from homeassistant.components import stt
from homeassistant.components.stt.const import DATA_COMPONENT as STT_COMPONENT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import intent
from homeassistant.setup import async_setup_component

import custom_components.whatsapp_assist as bridge
from custom_components.whatsapp_assist import api, config_flow, voice
from custom_components.whatsapp_assist.const import (
    CONF_SENDERS, CONF_STT_ENTITY, CONF_VOICE, CONF_VOICE_ECHO, EVENT_MESSAGE,
)
from test_scheduler import BOILER, OTHER, SENDER, home, rt_of, sent, texts_of, turn  # noqa: F401 - fixtures

MEDIA_ID = "900100200300"
MEDIA_URL = "https://lookaside.fbsbx.com/whatsapp_business/attachments/?mid=900100200300&ext=1"
OGG = b"OggS" + b"\x01" * 3000  # stands for the bytes of a voice note
TWO_SECONDS = b"\x00\x01" * (2 * voice.PCM_RATE)  # decoded audio: 2 s of 16 kHz, 16 bit, mono


class FakeResponse:
    def __init__(self, status: int, body: bytes) -> None:
        self.status, self._body = status, body
        self.content = SimpleNamespace(iter_chunked=self._chunks)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def text(self) -> str:
        return self._body.decode()

    async def _chunks(self, size: int):
        for i in range(0, len(self._body), size):
            yield self._body[i:i + size]


class FakeMeta:
    """Stands for Meta: the Graph API answer about a media id, and the file itself."""

    def __init__(self, audio: bytes = OGG, url: str = MEDIA_URL, declared: int | None = None, file_status: int = 200):
        self.audio, self.url, self.file_status = audio, url, file_status
        self.declared = len(audio) if declared is None else declared
        self.calls: list[tuple[str, str, dict]] = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, str(url), kwargs))
        if str(url).startswith("https://graph.facebook.com/"):
            return FakeResponse(200, json.dumps({
                "url": self.url, "mime_type": "audio/ogg; codecs=opus", "file_size": self.declared,
                "id": MEDIA_ID, "messaging_product": "whatsapp"}).encode())
        return FakeResponse(self.file_status, self.audio)

    def get(self, url, **kwargs):
        return self.request("GET", url, **kwargs)

    def hosts_that_got_the_token(self) -> set[str]:
        return {url.split("/")[2] for _, url, kw in self.calls if "Authorization" in (kw.get("headers") or {})}


class FakeEngine(stt.SpeechToTextEntity):
    """A speech-to-text engine that 'hears' a fixed sentence and keeps what it was given."""

    def __init__(self, name: str, text: str | None = "turn on the boiler", formats=("wav",)) -> None:
        self._attr_name = name
        self._attr_unique_id = f"fake-stt-{name}"
        self.text, self.formats = text, formats
        self.state_of_result = stt.SpeechResultState.SUCCESS
        self.error: Exception | None = None
        self.heard: list[tuple[stt.SpeechMetadata, bytes]] = []

    supported_languages = ["en-US", "en-GB", "he-IL"]
    supported_bit_rates = [stt.AudioBitRates.BITRATE_16]
    supported_sample_rates = [stt.AudioSampleRates.SAMPLERATE_16000]
    supported_channels = [stt.AudioChannels.CHANNEL_MONO]

    @property
    def supported_formats(self):
        return [stt.AudioFormats(f) for f in self.formats]

    @property
    def supported_codecs(self):
        return [stt.AudioCodecs.PCM if f == "wav" else stt.AudioCodecs.OPUS for f in self.formats]

    async def async_process_audio_stream(self, metadata, stream):
        data = b"".join([chunk async for chunk in stream])
        self.heard.append((metadata, data))
        if self.error:
            raise self.error
        return stt.SpeechResult(self.text, self.state_of_result)


async def add_engine(hass: HomeAssistant, engine: FakeEngine) -> FakeEngine:
    assert await async_setup_component(hass, "stt", {})
    await hass.data[STT_COMPONENT].async_add_entities([engine])
    return engine


@pytest.fixture
async def engine(home):
    return await add_engine(home, FakeEngine("Main"))


@pytest.fixture
def meta():
    fake = FakeMeta()
    with patch.object(bridge, "async_get_clientsession", lambda hass: fake):
        yield fake


@pytest.fixture
def decoded():
    """ffmpeg's part, replaced: every audio decodes to two seconds of samples."""
    async def fake_decode(hass, data):
        return TWO_SECONDS

    with patch.object(voice, "decode", fake_decode):
        yield


@pytest.fixture
def agent():
    """Stands for the conversation agent: turns the boiler on when asked, and keeps what it was given."""
    seen = SimpleNamespace(texts=[], prompts=[])

    async def fake_agent(hass, text, conversation_id, context, language=None, agent_id=None, extra_system_prompt=None):
        seen.texts.append(text)
        seen.prompts.append(extra_system_prompt)
        if "boiler" in text:
            await turn(hass, BOILER, True)
        return SimpleNamespace(response=SimpleNamespace(
            speech={"plain": {"speech": "The boiler is on."}}, response_type=intent.IntentResponseType.ACTION_DONE))

    with patch.object(bridge.conversation, "async_converse", fake_agent), patch.object(bridge.asyncio, "sleep", _no_wait):
        yield seen


async def _no_wait(delay, *args, **kwargs):
    return None


def voice_note(sender: str = SENDER, mid: str = "wamid.voice1", is_voice: bool = True) -> dict:
    return {"id": mid, "from": sender, "type": "audio", "timestamp": str(int(time.time())),
            "audio": {"id": MEDIA_ID, "mime_type": "audio/ogg; codecs=opus", "sha256": "x", "voice": is_voice}}


async def set_options(hass, **options) -> None:
    hass.config_entries.async_update_entry(hass.entry, options={**hass.entry.options, **options})
    await hass.async_block_till_done()


# ---------------------------------------------------------------- the whole way


async def test_voice_note_is_answered_like_a_written_message(home, engine, meta, decoded, agent, sent):
    events = []
    home.bus.async_listen(EVENT_MESSAGE, lambda e: events.append(e.data))
    await bridge.handle_message(home, rt_of(home), voice_note())
    await home.async_block_till_done()

    assert agent.texts == ["turn on the boiler"]
    assert "voice note" in agent.prompts[0] and "ScheduleAction" in agent.prompts[0]
    assert home.states.get(BOILER).state == "on"
    assert texts_of(sent) == ["🎤 Heard: turn on the boiler\n\nThe boiler is on."]
    assert events == [{"person": "person.alex", "allowed": True, "type": "audio", "text": "turn on the boiler"}]
    # the engine got what Home Assistant's own voice assistants send: 16 kHz, 16 bit, mono samples
    ((metadata, data),) = engine.heard
    assert data == TWO_SECONDS
    assert (metadata.language, metadata.format, metadata.codec) == ("en-US", stt.AudioFormats.WAV, stt.AudioCodecs.PCM)
    assert (metadata.sample_rate, metadata.bit_rate, metadata.channel) == (16000, 16, 1)
    # Meta was asked where the file is, then the file was fetched; the token went to Meta only
    assert [(m, u) for m, u, _ in meta.calls] == [
        ("GET", f"https://graph.facebook.com/v24.0/{MEDIA_ID}"), ("GET", MEDIA_URL)]
    assert meta.hosts_that_got_the_token() == {"graph.facebook.com", "lookaside.fbsbx.com"}
    assert meta.calls[1][2]["allow_redirects"] is False


async def test_a_text_message_gets_no_voice_wording(home, engine, meta, decoded, agent, sent):
    message = {"id": "wamid.text1", "from": SENDER, "type": "text", "timestamp": str(int(time.time())),
               "text": {"body": "turn on the boiler"}}
    await bridge.handle_message(home, rt_of(home), message)
    assert texts_of(sent) == ["The boiler is on."]
    assert "voice note" not in agent.prompts[0] and meta.calls == [] and engine.heard == []


async def test_answer_without_what_was_heard(home, engine, meta, decoded, agent, sent):
    await set_options(home, **{CONF_VOICE_ECHO: False})
    await bridge.handle_message(home, rt_of(home), voice_note())
    assert texts_of(sent) == ["The boiler is on."]


async def test_voice_note_in_hebrew(home, engine, meta, decoded, agent, sent):
    engine.text = "תדליק את הדוד"
    await set_options(home, language="he")
    await bridge.handle_message(home, rt_of(home), voice_note())
    assert engine.heard[0][0].language == "he-IL"
    assert agent.texts == ["תדליק את הדוד"] and "הודעה קולית" in agent.prompts[0]
    assert texts_of(sent) == ["🎤 שמעתי: תדליק את הדוד\n\nThe boiler is on."]


async def test_starting_a_new_chat_by_voice(home, engine, meta, decoded, agent, sent):
    engine.text = "New chat."  # engines add the full stop
    await bridge.handle_message(home, rt_of(home), voice_note())
    assert agent.texts == [] and texts_of(sent) == ["Started a new conversation."]


async def test_forwarded_audio_file_is_treated_like_a_voice_note(home, engine, meta, decoded, agent, sent):
    await bridge.handle_message(home, rt_of(home), voice_note(is_voice=False))
    assert agent.texts == ["turn on the boiler"]


# ---------------------------------------------------------------- when it cannot be understood


async def test_without_a_speech_to_text_engine_the_old_answer_stays(home, meta, decoded, agent, sent, caplog):
    await bridge.handle_message(home, rt_of(home), voice_note())
    assert texts_of(sent) == ["For now I only understand text messages."]
    assert meta.calls == [] and agent.texts == []  # nothing was even downloaded
    assert "no speech-to-text engine" in caplog.text


async def test_voice_notes_switched_off(home, engine, meta, decoded, agent, sent):
    await set_options(home, **{CONF_VOICE: False})
    await bridge.handle_message(home, rt_of(home), voice_note())
    assert texts_of(sent) == ["For now I only understand text messages."]
    assert meta.calls == [] and engine.heard == [] and agent.texts == []


async def test_engine_without_the_language(home, engine, meta, decoded, agent, sent, caplog):
    await set_options(home, language="fr")
    await bridge.handle_message(home, rt_of(home), voice_note())
    assert texts_of(sent) == [bridge.texts("fr")["text_only"]] and meta.calls == []
    assert "does not support the language 'fr'" in caplog.text


@pytest.mark.parametrize("how", ["error_state", "no_text", "only_spaces", "raises"])
async def test_nothing_is_guessed_when_the_speech_is_not_understood(home, engine, meta, decoded, agent, sent, how,
                                                                    caplog):
    caplog.set_level("DEBUG")
    if how == "error_state":
        engine.state_of_result = stt.SpeechResultState.ERROR
    elif how == "no_text":
        engine.text = None
    elif how == "only_spaces":
        engine.text = "   "
    else:
        engine.error = HomeAssistantError("the engine is down")
    await bridge.handle_message(home, rt_of(home), voice_note())
    assert texts_of(sent) == ["I could not make out the voice note. Please try again, or write it."]
    assert agent.texts == [] and home.states.get(BOILER).state == "off"
    # the owner can see in the log what happened, without the audio or any text
    assert ("speech-to-text failed" if how == "raises" else "nothing understood") in caplog.text


async def test_file_that_is_declared_too_large_is_not_downloaded(home, engine, decoded, agent, sent):
    fake = FakeMeta(declared=voice.MAX_VOICE_BYTES + 1)
    with patch.object(bridge, "async_get_clientsession", lambda hass: fake):
        await bridge.handle_message(home, rt_of(home), voice_note())
    assert texts_of(sent) == ["The voice note is too long for me. Up to a minute, please."]
    assert len(fake.calls) == 1 and engine.heard == [] and agent.texts == []


async def test_file_that_is_larger_than_declared_is_cut_off(home, engine, decoded, agent, sent):
    fake = FakeMeta(audio=b"OggS" + b"\x00" * (voice.MAX_VOICE_BYTES + 70000), declared=1000)
    with patch.object(bridge, "async_get_clientsession", lambda hass: fake):
        await bridge.handle_message(home, rt_of(home), voice_note())
    assert texts_of(sent) == ["The voice note is too long for me. Up to a minute, please."]
    assert engine.heard == [] and agent.texts == []


async def test_voice_note_longer_than_a_minute(home, engine, meta, agent, sent):
    async def long_audio(hass, data):
        return b"\x00\x00" * (61 * voice.PCM_RATE)

    with patch.object(voice, "decode", long_audio):
        await bridge.handle_message(home, rt_of(home), voice_note())
    assert texts_of(sent) == ["The voice note is too long for me. Up to a minute, please."]
    assert engine.heard == [] and agent.texts == []


async def test_download_that_fails(home, engine, decoded, agent, sent, caplog):
    fake = FakeMeta(file_status=404)
    with patch.object(bridge, "async_get_clientsession", lambda hass: fake):
        await bridge.handle_message(home, rt_of(home), voice_note())
    assert texts_of(sent) == ["I could not make out the voice note. Please try again, or write it."]
    assert engine.heard == [] and "test-token" not in caplog.text


# ---------------------------------------------------------------- who is served, and where the token goes


async def test_voice_note_from_a_number_that_is_not_allowed(home, engine, meta, decoded, agent, sent):
    await bridge.handle_message(home, rt_of(home), voice_note(sender=OTHER))
    assert sent == [] and meta.calls == [] and engine.heard == [] and agent.texts == []


async def test_voice_note_from_a_person_whose_user_was_deactivated(home, engine, meta, decoded, agent, sent):
    user = await home.auth.async_get_user(home.user_id)
    await home.auth.async_update_user(user, is_active=False)
    await bridge.handle_message(home, rt_of(home), voice_note())
    assert sent == [] and meta.calls == [] and engine.heard == [] and agent.texts == []


@pytest.mark.parametrize("url", [
    "https://files.example.com/voice.ogg",
    "http://lookaside.fbsbx.com/voice.ogg",
    "https://lookaside.fbsbx.com.example.com/voice.ogg",
    "https://notfbsbx.com/voice.ogg",
    "https://user:pw@lookaside.fbsbx.com/voice.ogg",
    "https://lookaside.fbsbx.com:8443/voice.ogg",
    "",
])
async def test_token_is_never_sent_to_an_address_that_is_not_metas(home, engine, decoded, agent, sent, url):
    assert not api.is_media_url(url)
    fake = FakeMeta(url=url)
    with patch.object(bridge, "async_get_clientsession", lambda hass: fake):
        await bridge.handle_message(home, rt_of(home), voice_note())
    assert fake.hosts_that_got_the_token() == {"graph.facebook.com"} and len(fake.calls) == 1
    assert texts_of(sent) == ["I could not make out the voice note. Please try again, or write it."]
    assert engine.heard == []


def test_metas_media_addresses_are_accepted():
    assert api.is_media_url(MEDIA_URL)
    assert api.is_media_url("https://mmg.whatsapp.net/v/t62/voice.enc?x=1")
    assert api.is_media_url("https://scontent.xx.fbcdn.net/v/file")


async def test_media_id_must_be_a_number(home):
    fake = FakeMeta()
    with pytest.raises(HomeAssistantError):
        await api.media(fake, "v24.0", "test-token", "../me", 1000)
    assert fake.calls == []


async def test_nothing_about_the_audio_or_the_token_is_logged(home, engine, meta, decoded, agent, sent, caplog):
    caplog.set_level("DEBUG")
    await bridge.handle_message(home, rt_of(home), voice_note())
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("custom_components.whatsapp_assist"))
    assert "test-token" not in ours and "OggS" not in ours and MEDIA_URL not in ours and SENDER not in ours


# ---------------------------------------------------------------- which engine, and which kind of audio


async def test_engine_from_the_options_wins(home, engine, meta, decoded, agent, sent):
    other = await add_engine(home, FakeEngine("Other", text="turn on the boiler please"))
    await set_options(home, **{CONF_STT_ENTITY: other.entity_id})
    await bridge.handle_message(home, rt_of(home), voice_note())
    assert agent.texts == ["turn on the boiler please"] and engine.heard == []


async def test_engine_from_the_options_that_is_gone_falls_back(home, engine, meta, decoded, agent, sent):
    await set_options(home, **{CONF_STT_ENTITY: "stt.removed"})
    await bridge.handle_message(home, rt_of(home), voice_note())
    assert agent.texts == ["turn on the boiler"]


async def test_engine_and_dialect_of_the_preferred_voice_assistant(home, engine, meta, decoded, agent, sent):
    chosen = await add_engine(home, FakeEngine("Assistant", text="turn on the boiler now"))
    pipeline = SimpleNamespace(stt_engine=chosen.entity_id, stt_language="en-GB")
    with patch.object(voice, "_preferred_pipeline", lambda hass: pipeline):
        await bridge.handle_message(home, rt_of(home), voice_note())
    assert agent.texts == ["turn on the boiler now"] and chosen.heard[0][0].language == "en-GB"


async def test_without_ffmpeg_an_engine_that_takes_ogg_gets_the_file_as_it_is(home, meta, agent, sent):
    engine = await add_engine(home, FakeEngine("Cloudlike", formats=("wav", "ogg")))
    with patch.object(voice, "_ffmpeg", lambda hass: None):
        await bridge.handle_message(home, rt_of(home), voice_note())
    ((metadata, data),) = engine.heard
    assert data == OGG and (metadata.format, metadata.codec) == (stt.AudioFormats.OGG, stt.AudioCodecs.OPUS)
    assert agent.texts == ["turn on the boiler"]


async def test_without_ffmpeg_an_engine_that_takes_only_samples_cannot_be_used(home, engine, meta, agent, sent, caplog):
    with patch.object(voice, "_ffmpeg", lambda hass: None):
        await bridge.handle_message(home, rt_of(home), voice_note())
    assert texts_of(sent) == ["I could not make out the voice note. Please try again, or write it."]
    assert engine.heard == [] and "ffmpeg is missing or failed" in caplog.text


# ---------------------------------------------------------------- the real ffmpeg

FFMPEG = shutil.which("ffmpeg")


def real_voice_note(seconds: int) -> bytes:
    """A tone as OGG/Opus, 16 kHz mono: the kind of file WhatsApp sends for a voice note."""
    return subprocess.run(
        [FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
         "-ac", "1", "-ar", "16000", "-c:a", "libopus", "-b:a", "16k", "-f", "ogg", "pipe:1"],
        capture_output=True, check=True).stdout


@pytest.mark.skipif(not FFMPEG, reason="needs ffmpeg")
async def test_real_ffmpeg_decodes_a_voice_note_in_memory(home, engine, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    try:
        ogg = real_voice_note(3)
    except subprocess.CalledProcessError:
        pytest.skip("this ffmpeg has no Opus encoder")
    assert ogg[:4] == b"OggS"
    status, text = await voice.to_text(home, ogg, "audio/ogg; codecs=opus", engine, "en-US")
    assert (status, text) == (voice.OK, "turn on the boiler")
    seconds = len(engine.heard[0][1]) / voice.PCM_BYTES_PER_SECOND
    assert 2.8 < seconds < 3.3
    assert list(tmp_path.iterdir()) == []  # nothing was written next to the process


@pytest.mark.skipif(not FFMPEG, reason="needs ffmpeg")
async def test_real_ffmpeg_stops_at_the_limit(home, engine):
    try:
        ogg = real_voice_note(75)
    except subprocess.CalledProcessError:
        pytest.skip("this ffmpeg has no Opus encoder")
    pcm = await voice.decode(home, ogg)
    assert voice.MAX_VOICE_SECONDS < len(pcm) / voice.PCM_BYTES_PER_SECOND <= voice.MAX_VOICE_SECONDS + 2.5
    assert await voice.to_text(home, ogg, "audio/ogg", engine, "en-US") == (voice.TOO_LONG, "")
    assert engine.heard == []


@pytest.mark.skipif(not FFMPEG, reason="needs ffmpeg")
async def test_real_ffmpeg_and_a_file_that_is_not_audio(home, engine):
    assert await voice.decode(home, b"this is not audio at all") is None
    assert await voice.to_text(home, b"this is not audio at all", "audio/mpeg", engine, "en-US") == (voice.FAILED, "")


@pytest.mark.skipif(not FFMPEG, reason="needs ffmpeg")
async def test_real_ffmpeg_does_not_open_what_a_file_points_to(home, tmp_path):
    """A playlist that names a local file is not followed: the decoder may read the pipe only."""
    try:
        (tmp_path / "local.ogg").write_bytes(real_voice_note(2))
    except subprocess.CalledProcessError:
        pytest.skip("this ffmpeg has no Opus encoder")
    playlist = f"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:0\n#EXTINF:2.0,\nfile://{tmp_path}/local.ogg\n#EXT-X-ENDLIST\n".encode()
    assert await voice.decode(home, playlist) is None


# ---------------------------------------------------------------- the options form


async def test_options_form_has_the_voice_settings(home, engine):
    async def meta_says_ok(hass, data):
        return None, "Test"

    flow = await home.config_entries.options.async_init(home.entry.entry_id)
    assert flow["type"] == FlowResultType.FORM
    keys = {str(k) for k in flow["data_schema"].schema}
    assert {CONF_VOICE, CONF_STT_ENTITY, CONF_VOICE_ECHO} <= keys
    with patch.object(config_flow, "_check", meta_says_ok):
        done = await home.config_entries.options.async_configure(flow["flow_id"], {
            CONF_SENDERS: f"{SENDER}=person.alex", "mirror_phone": False, "language": "en",
            CONF_VOICE: True, CONF_STT_ENTITY: engine.entity_id, CONF_VOICE_ECHO: False})
    assert done["type"] == FlowResultType.CREATE_ENTRY
    assert done["data"][CONF_STT_ENTITY] == engine.entity_id and done["data"][CONF_VOICE_ECHO] is False
    # and the engine can be cleared again
    flow = await home.config_entries.options.async_init(home.entry.entry_id)
    with patch.object(config_flow, "_check", meta_says_ok):
        done = await home.config_entries.options.async_configure(flow["flow_id"], {
            CONF_SENDERS: f"{SENDER}=person.alex", "mirror_phone": False, "language": "en",
            CONF_VOICE: True, CONF_VOICE_ECHO: True})
    assert done["data"][CONF_STT_ENTITY] == ""
