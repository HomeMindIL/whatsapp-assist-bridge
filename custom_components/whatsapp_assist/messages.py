"""User-facing texts. Add a language by adding a key to TEXTS (falls back to English)."""
from __future__ import annotations

TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "prompt": (
            "This message arrived over WhatsApp. Answer briefly, in plain text without markdown. "
            "Write times and dates in digits (for example 19:31), never in words, and take them from the tool results. "
            "If a message is garbled, cut off or has a typo that changes its meaning, or you are not sure what is asked or which device is meant, "
            "do not guess and do not call any tool: say in one sentence that you did not understand and, if there is one likely meaning, "
            "ask about it as a yes or no question (for example: Not sure I understood. Did you mean to turn off the living room AC?). "
            "If the user answers yes, do exactly what you offered. Never reply with something unrelated to what was written. "
            "You are the assistant of this smart home only: device control, home status, history and schedules. "
            "If asked about anything unrelated to the home, politely say you only answer about the home."
        ),
        "text_only": "For now I only understand text messages.",
        "new_chat": "Started a new conversation.",
        "done": "Done.",
        "busy": "The AI service is busy right now and I could not answer. Please try again in a minute.",
        "acted": (
            "I started carrying out the request, but the AI service stopped before I finished answering. "
            "Please check the home is the way you wanted before sending the same request again."
        ),
        "summary_head": "Done. Only the wording of the answer was interrupted:",
        "action_done": "The action was carried out",
        "verb_default": "Action",
        "HassTurnOff": "Turned off", "HassTurnOn": "Turned on", "HassToggle": "Toggled",
        "HassClimateSetTemperature": "Temperature set", "HassSetPosition": "Position set",
        "HassMediaPause": "Paused", "HassMediaUnpause": "Resumed", "HassSetVolume": "Volume set",
        "HassMediaNext": "Next track", "HassLightSet": "Light set",
        "buttons_in_app": "(The answer buttons are in the Home Assistant app.)",
        "buttons_more": "More options in the Home Assistant app.",
        "chosen": "✅ Sent: {title}",
        "button_expired": "This button is no longer active.",
        "template_body": "Update from home:\n{{1}}\n\nAutomatic message from your smart home.",
        "template_example": "The front door has been open for 10 minutes.",
        "truth_head": "Checked against the devices:",
        "truth_already_on": "{name} was already on, nothing was changed.",
        "truth_already_off": "{name} was already off, nothing was changed.",
        "truth_still_off": "{name} is still off.",
        "truth_still_on": "{name} is still on.",
        "truth_climate_off": "{name} is off: only its temperature was set, it was not turned on.",
    },
    "he": {
        "prompt": (
            "ההודעה הגיעה בוואטסאפ. ענה קצר, בטקסט פשוט בלי עיצוב, ובעברית. "
            "שעות ותאריכים כתוב תמיד בספרות (למשל 19:31), לא במילים, ולפי מה שהכלים החזירו. "
            "אם ההודעה משובשת, קטועה או שיש בה טעות הקלדה שמשנה את המשמעות, או שלא ברור מה מבקשים או לאיזה מכשיר הכוונה, "
            "אל תנחש ואל תפעיל שום כלי: אמור במשפט אחד שלא הבנת, ואם יש פירוש סביר אחד, שאל עליו שאלת כן או לא "
            "(למשל: לא בטוח שהבנתי. התכוונת לכבות את המזגן בסלון?). אם עונים כן, בצע בדיוק את מה שהצעת. "
            "לעולם אל תענה תשובה שלא קשורה למה שנכתב. "
            "אתה עוזר של הבית החכם בלבד: שליטה במכשירים, מצב הבית, היסטוריה ותזמונים. "
            "אם שואלים על נושא שלא קשור לבית, אמור בנימוס שאתה עונה רק על הבית."
        ),
        "text_only": "כרגע אני מבין רק הודעות טקסט.",
        "new_chat": "התחלנו שיחה חדשה.",
        "done": "בוצע.",
        "busy": "שירות הבינה המלאכותית עמוס כרגע ולא הצלחתי לענות. נסה שוב בעוד דקה.",
        "acted": (
            "התחלתי לבצע את הבקשה, אבל שירות הבינה המלאכותית נתקע לפני שסיימתי לענות. "
            "כדאי לבדוק בבית שהמצב כמו שרצית, ולא לשלוח שוב את אותה בקשה לפני שבדקת."
        ),
        "summary_head": "בוצע. השירות נקטע רק בניסוח התשובה:",
        "action_done": "הפעולה בוצעה",
        "verb_default": "פעולה",
        "HassTurnOff": "כיבוי", "HassTurnOn": "הפעלה", "HassToggle": "החלפת מצב",
        "HassClimateSetTemperature": "שינוי טמפרטורה", "HassSetPosition": "שינוי מיקום",
        "HassMediaPause": "השהיה", "HassMediaUnpause": "המשך ניגון", "HassSetVolume": "שינוי עוצמה",
        "HassMediaNext": "שיר הבא", "HassLightSet": "שינוי תאורה",
        "buttons_in_app": "(כפתורי התשובה נמצאים באפליקציית הום אסיסטנט.)",
        "buttons_more": "אפשרויות נוספות באפליקציה.",
        "chosen": "✅ נשלח: {title}",
        "button_expired": "הכפתור הזה כבר לא פעיל.",
        "template_body": "עדכון מהבית:\n{{1}}\n\nהודעה אוטומטית מהבית החכם.",
        "template_example": "דלת הכניסה פתוחה כבר 10 דקות.",
        "truth_head": "בדיקה מול המכשירים:",
        "truth_already_on": "{name} כבר היה דלוק, לא שיניתי כלום.",
        "truth_already_off": "{name} כבר היה כבוי, לא שיניתי כלום.",
        "truth_still_off": "{name} עדיין כבוי.",
        "truth_still_on": "{name} עדיין דולק.",
        "truth_climate_off": "{name} כבוי: רק הטמפרטורה שלו עודכנה, הוא לא הודלק.",
    },
}

RESET_WORDS = {"/new", "/reset", "new chat", "שיחה חדשה"}


def texts(language: str | None) -> dict[str, str]:
    base = (language or "en").split("-")[0].lower()
    return {**TEXTS["en"], **TEXTS.get(base, {})}
