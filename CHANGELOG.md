# Changelog

## 1.4.0

Voice notes.

**On by default after the update.** If your Home Assistant already has a speech-to-text engine, the bot starts
understanding voice notes as soon as you update, with no setup. If that engine is a cloud service, the recordings of
the voice notes are sent to that service. To turn it off: Settings > Devices & services > WhatsApp Assist Bridge >
Configure, and switch off "Understand voice notes" (or pick a local engine there).

- A voice note sent to the bot is turned into text by a speech-to-text engine of Home Assistant and handled like a
  written message: same allowed-people checks, same conversation, scheduling, truth check and fallback.
- The engine is the one of the preferred voice assistant, or the one picked in the options. No extra key.
- The answer starts with what was heard ("🎤 Heard: ..."). Can be switched off.
- Up to about a minute and 2 MB per voice note. Speech that is not understood is answered with a short message and
  nothing is done.
- The audio stays in memory only: not written to disk, not logged. It is decoded with ffmpeg and sent to the
  speech-to-text engine only.
- The access token is sent to Meta's media hosts only (address checked, no redirects).
- New options: "Understand voice notes", "Speech-to-text engine for voice notes", "Start the answer to a voice note
  with what was heard".
- The `whatsapp_assist_message` event of a voice note has `type: audio` and the recognised text.
- Without a speech-to-text engine nothing changes: the bot answers that it understands text only.
- Not included: voice answers.

## 1.3.0

Scheduled actions: "turn on the boiler for 5 minutes", "turn off the AC in an hour", list and cancel. See the
[release notes](https://github.com/HomeMindIL/whatsapp-assist-bridge/releases/tag/v1.3.0).

## Earlier versions

See the [releases page](https://github.com/HomeMindIL/whatsapp-assist-bridge/releases).
