"""Constants for WhatsApp Assist Bridge (official WhatsApp Cloud API <-> Home Assistant conversation agent)."""

DOMAIN = "whatsapp_assist"

CONF_PHONE_NUMBER_ID = "phone_number_id"
CONF_ACCESS_TOKEN = "access_token"
CONF_APP_SECRET = "app_secret"
CONF_VERIFY_TOKEN = "verify_token"
CONF_SENDERS = "senders"  # one per line: 15551234567=person.alex
CONF_AGENT_ID = "agent_id"
CONF_FALLBACK_AGENT_ID = "fallback_agent_id"
CONF_LANGUAGE = "language"
CONF_GRAPH_VERSION = "graph_version"
CONF_SESSION_MINUTES = "session_minutes"
CONF_TEMPLATE_NAME = "template_name"
CONF_TEMPLATE_LANGUAGE = "template_language"
CONF_EXTRA_PROMPT = "extra_prompt"
CONF_WABA_ID = "waba_id"  # WhatsApp Business Account ID (for the app subscription and the alert template)
CONF_PIN = "pin"  # two-step verification PIN: used once to register the number, never stored
CONF_VOICE = "voice_notes"  # understand voice notes (needs a speech-to-text engine in Home Assistant)
CONF_STT_ENTITY = "stt_entity"  # empty = the engine of the preferred voice assistant
CONF_VOICE_ECHO = "voice_echo"  # start the answer with what was heard
CONF_MIRROR_PHONE = "mirror_phone"  # also send every phone notification (notify.mobile_app_*) to WhatsApp

DEFAULT_GRAPH_VERSION = "v24.0"
DEFAULT_LANGUAGE = "en"
DEFAULT_COUNTRY_CODE = "972"  # local numbers (leading 0) are treated as Israeli
DEFAULT_SESSION_MINUTES = 30
DEFAULT_TEMPLATE_NAME = "home_alert"
DEFAULT_MIRROR_PHONE = True
DEFAULT_VOICE = True
DEFAULT_VOICE_ECHO = True

WEBHOOK_PATH = "/api/whatsapp_assist/webhook"
EVENT_MESSAGE = "whatsapp_assist_message"
EVENT_FALLBACK = "whatsapp_assist_agent_fallback"
EVENT_PHONE_ACTION = "mobile_app_notification_action"  # what a tapped phone-notification button fires
# phone-app commands that are not messages for a person
MIRROR_SKIP = {"clear_notification", "request_location_update", "remove_channel", "update_complications",
               "update_widgets", "TTS"}
MIRROR_DEDUP_SECONDS = 60  # the same text to the same person within this time is sent once
ACTION_ID_PREFIX = "ha:"  # WhatsApp reply-button ids that stand for a phone-notification action
MAX_BUTTONS = 3  # WhatsApp reply buttons per message
MAX_TEXT = 4000  # WhatsApp text body limit is 4096
MAX_MESSAGE_AGE = 600  # seconds; older (re-delivered) messages are ignored
WINDOW_SECONDS = 23 * 3600 + 30 * 60  # stay a little inside Meta's 24 h customer-service window
