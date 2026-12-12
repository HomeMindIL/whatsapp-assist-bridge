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
        "prompt_schedule": (
            "To turn a device on or off later (up to 24 hours ahead) use the ScheduleAction tool: it survives a restart "
            "and reports in this chat when the action was carried out. Use any other scheduling or timer tool only for "
            "commands that are not turning something on or off. "
            "When asked to turn something on for a limited time (for example: turn on the boiler for 5 minutes), "
            "turn it on now and also schedule turning it off. Never promise a later action unless the scheduling "
            "call succeeded, and take the time from its result. "
            "Use GetScheduledActions when asked what is scheduled, and CancelScheduledActions to cancel."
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
        "sched_tomorrow": "tomorrow {time}",
        "sched_set_on": "Scheduled: turn on {name} at {time}.",
        "sched_set_off": "Scheduled: turn off {name} at {time}.",
        "sched_none": "Nothing is scheduled.",
        "sched_list_head": "Scheduled:",
        "sched_item_on": "Turn on {name} at {time}",
        "sched_item_off": "Turn off {name} at {time}",
        "sched_cancelled": "Cancelled:",
        "sched_cancel_none": "There was nothing scheduled to cancel.",
        "sched_done_on": "⏰ As scheduled, I turned on {name}.",
        "sched_done_off": "⏰ As scheduled, I turned off {name}.",
        "sched_already_on": "⏰ It was time to turn on {name}, but it was already on.",
        "sched_already_off": "⏰ It was time to turn off {name}, but it was already off.",
        "sched_sent_on": "⏰ As scheduled, I sent the turn-on command to {name}.",
        "sched_sent_off": "⏰ As scheduled, I sent the turn-off command to {name}.",
        "sched_failed_on": "⚠️ I tried to turn on {name} as scheduled, but it is still off. Please check.",
        "sched_failed_off": "⚠️ I tried to turn off {name} as scheduled, but it is still on. Please check.",
        "sched_error_on": "⚠️ I could not turn on {name} as scheduled. Please check.",
        "sched_error_off": "⚠️ I could not turn off {name} as scheduled. Please check.",
        "sched_late": "(Carried out late: Home Assistant was not running at the scheduled time.)",
        "sched_missed_on": "⚠️ The scheduled turn-on of {name} at {time} was skipped: Home Assistant was not running at that time.",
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
        "prompt_schedule": (
            "כדי להדליק או לכבות מכשיר בזמן מאוחר יותר (עד 24 שעות קדימה) השתמש בכלי ScheduleAction: "
            "הוא נשמר גם אחרי הפעלה מחדש ומדווח בצ'אט הזה כשהפעולה בוצעה. בכלי תזמון או טיימר אחר השתמש רק "
            "לפקודות שאינן הדלקה או כיבוי. "
            "כשמבקשים להדליק משהו לזמן מוגבל (למשל: תדליק את הדוד ל-5 דקות), הדלק אותו עכשיו וגם תזמן את הכיבוי שלו. "
            "לעולם אל תבטיח פעולה עתידית אם הקריאה לכלי התזמון לא הצליחה, ואת שעת הביצוע קח מהתשובה של הכלי. "
            "כששואלים מה מתוזמן השתמש ב-GetScheduledActions, ולביטול ב-CancelScheduledActions."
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
        "sched_tomorrow": "מחר {time}",
        "sched_set_on": "תזמנתי הדלקה של {name} לשעה {time}.",
        "sched_set_off": "תזמנתי כיבוי של {name} לשעה {time}.",
        "sched_none": "אין פעולות מתוזמנות.",
        "sched_list_head": "מתוזמן:",
        "sched_item_on": "הדלקה של {name} בשעה {time}",
        "sched_item_off": "כיבוי של {name} בשעה {time}",
        "sched_cancelled": "ביטלתי:",
        "sched_cancel_none": "לא היה תזמון לבטל.",
        "sched_done_on": "⏰ כמתוזמן, הדלקתי את {name}.",
        "sched_done_off": "⏰ כמתוזמן, כיביתי את {name}.",
        "sched_already_on": "⏰ הגיע הזמן להדליק את {name}, אבל הוא כבר היה דלוק.",
        "sched_already_off": "⏰ הגיע הזמן לכבות את {name}, אבל הוא כבר היה כבוי.",
        "sched_sent_on": "⏰ כמתוזמן, שלחתי פקודת הדלקה אל {name}.",
        "sched_sent_off": "⏰ כמתוזמן, שלחתי פקודת כיבוי אל {name}.",
        "sched_failed_on": "⚠️ ניסיתי להדליק את {name} כמתוזמן, אבל הוא עדיין כבוי. כדאי לבדוק.",
        "sched_failed_off": "⚠️ ניסיתי לכבות את {name} כמתוזמן, אבל הוא עדיין דולק. כדאי לבדוק.",
        "sched_error_on": "⚠️ לא הצלחתי להדליק את {name} כמתוזמן. כדאי לבדוק.",
        "sched_error_off": "⚠️ לא הצלחתי לכבות את {name} כמתוזמן. כדאי לבדוק.",
        "sched_late": "(בוצע באיחור: הום אסיסטנט לא פעל בזמן המתוזמן.)",
        "sched_missed_on": "⚠️ ההדלקה המתוזמנת של {name} לשעה {time} לא בוצעה: הום אסיסטנט לא פעל באותו זמן.",
    },
}

RESET_WORDS = {"/new", "/reset", "new chat", "שיחה חדשה"}


def texts(language: str | None) -> dict[str, str]:
    base = (language or "en").split("-")[0].lower()
    return {**TEXTS["en"], **TEXTS.get(base, {})}
