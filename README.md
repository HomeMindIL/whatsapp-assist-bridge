# WhatsApp Assist Bridge

Chat with your Home Assistant voice assistant (Assist) over **WhatsApp**: ask questions about your home and control
devices in plain language, from anywhere.

- Uses the **official WhatsApp Cloud API** from Meta. No unofficial "linked device" bridges, no risk of the number being banned
  for using an unofficial client, no paid third-party gateway in the middle.
- Works with **any Home Assistant conversation agent**: Google Gemini, OpenAI, Anthropic Claude, Ollama or the built-in agent.
- **Only the people you allow** can talk to it. Each person acts as their own Home Assistant user, so a non-admin user stays non-admin.
- Every message from Meta is **verified with your app secret** (HMAC-SHA256 signature). Unsigned or forged requests are rejected.
- Built-in **retry**: if the AI service is busy (for example HTTP 503 "high demand"), the bridge waits a moment and tries again.
  Optionally it can then ask a **backup agent** (for example a second Gemini agent with a different model, same free API key).
  It never repeats an action that was already carried out, and never sends raw error text to the user.
- **Alerts with nothing extra to set up**: every notification your automations already send to a person's Home Assistant
  phone app also arrives on WhatsApp, **buttons included** (tapping a WhatsApp button works like tapping it on the phone).
  Each allowed person is also a notification target (`notify.whatsapp_<name>`) you can pick in the automation editor.
  Outside WhatsApp's 24-hour window alerts use a message template that the integration creates for you.
- The **one-time Meta steps** (registering the number, connecting the app to your WhatsApp account, the alert template)
  are done by the setup form.
- **Truth check**: AI assistants sometimes say "turned off" for a device that was already off, or "turned on" after only
  setting an AC's temperature, because Home Assistant reports that the command was sent, not what the device did. The bridge
  compares the device states before and after each answer and tells the user what really happened ("the heater was already
  off, nothing was changed", "the AC is off: only its temperature was set"). It uses each device's first alias as its name.
- **Do it later, or only for a while**: "turn the boiler on for 5 minutes", "turn off the light for an hour",
  "turn off the AC in an hour", "turn on the light in half an hour, for 40 minutes".
  The built-in Assist tools can only act right now, so an AI would turn the boiler on and never turn it off. The bridge gives
  the AI its own scheduling tool, keeps the schedule across restarts, and reports in the chat what really happened when
  the time came. See [Scheduled actions](#scheduled-actions).
- **Voice notes**: record instead of typing. The bridge turns the voice note into text with a speech-to-text engine
  that you already have in Home Assistant, and handles it like a written message. See [Voice notes](#voice-notes).
- English and Hebrew built in; other languages are easy to add.

## What you need

| Item | Notes |
|---|---|
| Home Assistant 2025.8 or newer | With a conversation agent set up (Settings > Voice assistants). Recommended: **Google Gemini** (a free API key from Google AI Studio is enough); it is suggested automatically in the setup form. |
| A public HTTPS URL for Home Assistant | Meta's servers must reach your Home Assistant from the internet. Any of these works: **Home Assistant Cloud (Nabu Casa)** remote access (paid, one click, supports the Home Assistant project), **Tailscale Funnel** (free; note that plain Tailscale is private to your own devices and Meta cannot reach it, so Funnel must be on), or your own reverse proxy / Cloudflare Tunnel. |
| A Meta (Facebook) account | Used to create a free Meta developer app and a business portfolio. |
| A phone number for the bot | A number that is **not** registered in the WhatsApp or WhatsApp Business app (a new SIM is easiest). |
| HACS | To install this integration. |

Costs: replying to messages that people send to the bot is free within WhatsApp's customer-service window. Proactive
alerts outside that window use a "utility" template, which Meta may charge for depending on your country. Your AI
provider may charge for usage.

## Installation

1. In HACS: three-dot menu > **Custom repositories** > add `https://github.com/HomeMindIL/whatsapp-assist-bridge` as type **Integration**.
2. Install **WhatsApp Assist Bridge** and restart Home Assistant.

## Setup

### 1. Meta app and WhatsApp number
1. Go to <https://developers.facebook.com/apps> and create an app with the use case **Connect with customers through WhatsApp**.
2. In **WhatsApp > API Setup**, add your bot phone number and verify it by SMS or call.
3. Note the **Phone number ID** and the **WhatsApp Business Account ID**.
4. Create a **permanent access token**: Business settings > Users > **System users** > add an admin system user >
   assign your app and WhatsApp account > **Generate token** with the permissions `whatsapp_business_messaging` and
   `whatsapp_business_management`. (The temporary token on the API Setup page expires after 24 hours.)
5. In **App settings > Basic**, copy the **App secret**.

### 2. Add the integration in Home Assistant
Settings > Devices & services > **Add integration** > *WhatsApp Assist Bridge*, and fill in:
- Phone number ID, WhatsApp Business Account ID, access token and app secret from step 1.
- Two-step verification PIN (optional): 6 digits. Registers the number for the bot. If the number has no PIN yet, choose
  any 6 digits and keep them. Leave it empty if the number is already registered. It is used once and not stored.
- Verify token: keep the random value that is filled in and copy it for step 3.
- Allowed people, one per line: `0500000000=person.alex`. A leading 0 is treated as an Israeli number (972); for other countries use the international format, e.g. `+15551234567=person.alex`.
  The person must be linked to a Home Assistant user (Settings > People).
- Conversation agent (your Gemini agent) and, optionally, a backup agent. A simple free backup: in the Google Gemini integration
  add a second conversation agent with a different (lighter) model and pick it here.
- **Also send phone notifications to WhatsApp** (on by default). See *Alerts* below.

When you submit, the integration registers the number (if you gave a PIN), connects your Meta app to the WhatsApp Business
Account, and submits the alert template for Meta's review.

### 3. Connect Meta's webhook
In your Meta app: **WhatsApp > Configuration > Webhook > Edit**:
- Callback URL: `https://<your external Home Assistant URL>/api/whatsapp_assist/webhook`
- Verify token: the value from step 2. Click **Verify and save**.
- Under **Webhook fields**, subscribe to `messages`.

### 4. Publish the Meta app
Publish the Meta app (Meta asks for a privacy policy URL and a category). Until it is published Meta delivers only
dashboard test messages. Then send the bot a message from an allowed phone. Write `new chat` to start a fresh conversation.

## Alerts

Nothing to set up:

- **Phone notifications are copied.** With *Also send phone notifications to WhatsApp* on, every `notify.mobile_app_*`
  notification sent to an allowed person's phone also goes to that person on WhatsApp. The phone is matched to the person
  through its device tracker (Settings > People). Phone-app commands (`clear_notification`, `command_*` ...) are skipped,
  and the same text is not sent twice within a minute.
- **Buttons work.** Actionable notification buttons become WhatsApp reply buttons (up to 3). Tapping one fires the same
  `mobile_app_notification_action` event as tapping it on the phone, so automations that wait for that button keep working.
  Only buttons sent to that person in the last 24 hours (and since Home Assistant last started) are accepted.
- **Notification targets.** Each allowed person is a notification entity, for example `notify.whatsapp_alex`: in the
  automation editor choose *Notifications > Send a notification message* and pick it.
- For YAML users there is also an action:

```yaml
action: whatsapp_assist.alert
data:
  person: person.alex
  title: Garage
  message: The garage door has been open for 10 minutes.
```

Within 24 hours of the person's last message an alert is sent as a normal message (with buttons). Outside that window
WhatsApp requires an approved template: the integration creates one named `home_alert` when it starts, and Meta reviews it
(minutes to a day). Template messages need a payment method in your Meta business account and may be charged; buttons are
not included in them. `whatsapp_assist.list_templates` shows the template's status.

The one-time actions `register_number`, `subscribe_app` and `create_template` are still available for advanced use.

## Scheduled actions

Ask in plain language, in the WhatsApp chat:

- "Turn on the boiler for 5 minutes" - it is turned on now and turned off 5 minutes later.
- "Turn off the light for an hour" - the other way round: off now, on again an hour later.
- "Turn off the living room AC in an hour", "Turn on the boiler at 06:00".
- "Turn on the light in half an hour, for 40 minutes" - both kinds of time in one request: on in 30 minutes,
  off 40 minutes after that. "Turn on the heater at 06:30 for an hour" works the same way.
- "Turn on the boiler until 19:00", "Turn on the AC from 20:00 until 22:00".
- "What is scheduled?", "Cancel the boiler schedule".

No special word such as "schedule" or "timer" is needed: any request to turn something on or off that mentions a
time is handled this way.

How it behaves:

- A device can be turned on or off after a number of minutes or at a clock time, up to 24 hours ahead, and it
  can stay that way for a limited time or until a clock time (up to 24 hours), after which the opposite is done
  by itself. For anything that repeats, use a Home Assistant automation.
- A "for a while" request is one step for the AI: the bridge itself switches the device and plans the opposite
  action, so the second half cannot be forgotten.
- If the device is already on when you ask to turn it on "for 30 minutes", nothing is switched now and it is
  still turned off after the 30 minutes; the answer says so ("already on, so it will be turned off at 18:10").
  The same holds the other way round.
- When the time comes you get a WhatsApp message with the real outcome: "As scheduled, I turned off Boiler",
  "it was already off", or "I tried, but it is still on. Please check".
- Schedules are stored by Home Assistant and survive a restart. If Home Assistant was down at the scheduled time, a
  turn-off is still carried out when it is back (and the message says it was late); a turn-on that is more than
  15 minutes late is skipped, and you are told.
- It works for lights, switches, fans, air conditioners, humidifiers and on/off helpers that are exposed to Assist.
  Locks, gates, covers and alarms cannot be scheduled, on purpose.
- The action runs as the person who asked, with that person's Home Assistant permissions. Each person sees and
  cancels only their own schedules.
- If a person is taken off the allowed list (or their Home Assistant user is changed or deactivated) while
  something is still scheduled for them, it is dropped and nothing is sent to that number. The one exception: what
  they turned on "for a while" is still turned off at its time, so that nothing is left on.
- It needs an AI conversation agent (Gemini, OpenAI, Claude, Ollama ...). Home Assistant's built-in sentence agent
  cannot use tools.

## Voice notes

Send the bot a voice note instead of typing: "turn on the boiler for half an hour". The answer starts with what was
understood ("🎤 Heard: turn on the boiler for half an hour"), so a wrong word is noticed at once, and continues like
the answer to a written message.

**On by default after the update.** If your Home Assistant already has a speech-to-text engine, the bot starts
understanding voice notes as soon as you update, with no setup. If that engine is a cloud service, the recordings of
the voice notes are sent to that service. To turn it off: Settings > Devices & services > WhatsApp Assist Bridge >
Configure, and switch off "Understand voice notes" (or pick a local engine there).

What it needs:

- A **speech-to-text engine in Home Assistant** (Settings > Voice assistants). Any engine works, for example
  Home Assistant Cloud, a Whisper add-on (local), or the speech-to-text of an AI integration. No extra key is entered
  in this integration. By default the engine of your preferred voice assistant is used; another one can be picked in
  the options of the integration.
- The engine must support the language of the integration. How well speech is understood depends on the engine and
  on the language.
- **ffmpeg** (part of Home Assistant OS and of the official container). It turns WhatsApp's audio into the format
  every engine accepts. Without ffmpeg only engines that accept OGG/Opus directly can be used.
- Nothing new in the Meta app.

How it behaves:

- Up to about one minute per voice note (and 2 MB). A longer one gets a short answer asking for a shorter note.
- If the speech is not understood, the bot says so and does nothing. It never guesses a command.
- The "Heard" line shows the text exactly as the engine returned it. An engine can get a word wrong or put a full stop
  in the middle of a sentence; the AI is told that the text came from speech and usually still understands the request.
  If the answer does not fit what you said, say it again or write it.
- Without a speech-to-text engine the bot answers, as before, that it understands text only.
- Only people on the allowed list are served, with the same checks as for a written message. A voice note from another
  number is not even downloaded.
- The audio is downloaded from Meta into memory, handed to your speech-to-text engine and dropped. It is not written to
  disk and not logged. The recognised text is treated like a typed message from then on.
- Audio files that are forwarded to the bot are treated the same way.
- The bot answers in text. Voice answers are not supported.
- Options: "Understand voice notes" (on by default), the engine, and "Start the answer with what was heard".

Cost: depends on your speech-to-text engine. A local engine is free, Home Assistant Cloud includes it in the
subscription, and an AI provider may charge for usage.

## Security notes

- Only numbers on the allow-list are answered. Messages from other numbers are ignored and logged without the number.
- A person without a linked, active Home Assistant user is ignored, so the agent never runs with system permissions.
- Anything your conversation agent can control (the entities exposed to Assist) can be controlled from WhatsApp. Review
  Settings > Voice assistants > **Expose** and do not expose locks, alarms or gates unless you really want that.
- Message text passes through Meta (WhatsApp) and through your AI provider. Read their privacy terms.
- A voice note is sent to the speech-to-text engine you set up in Home Assistant. If that engine is a cloud service,
  the recording leaves your home to that service. Use a local engine, or switch voice notes off in the options, if
  you do not want that.
- To download a voice note the integration sends your access token to Meta's media servers, as Meta's API requires.
  The download address is checked to be one of Meta's hosts first, and redirects are not followed.
- Your credentials are stored only in Home Assistant's config entry storage.
- Deleting the integration also deletes what it saved in Home Assistant's storage (when each person last wrote,
  schedules that were still waiting).
- Incoming message text (for a voice note: the recognised text) is fired as the `whatsapp_assist_message` event, so it is kept in your Home Assistant database
  like other events (exclude it in the recorder settings if you prefer).
- Meta's WhatsApp Business terms do not allow general-purpose AI chatbots. The bridge tells the agent to answer only
  about the home.

## Events

- `whatsapp_assist_message` for each incoming message (`person`, `text`, `allowed`, `type`). For a voice note
  `type` is `audio` and `text` is what was understood.
- `whatsapp_assist_agent_fallback` when the main agent failed and the retry or backup path was used.

## License

MIT
