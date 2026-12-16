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
            "When a request to turn a device on or off includes a time, use the ScheduleAction tool: once, with the "
            "action that was asked for, and without calling another on/off tool or a script for that request. "
            "delay_minutes = the action starts that many minutes from now (in 20 minutes, in an hour). "
            "at_time = the action starts at a clock time (at 18:30). "
            "for_minutes = the action lasts only that long (for half an hour, for 40 minutes), and "
            "until_time = it lasts until a clock time (until 19:00): when that time is over the tool does the "
            "opposite by itself. Without delay_minutes and at_time the action starts now. "
            "In name write the device's name exactly as it appears in the overview of the devices, also when the "
            "user worded it differently. "
            "Examples: 'turn on the boiler for half an hour' = turn_on, for_minutes 30. "
            "'turn off the light for an hour' = turn_off, for_minutes 60. "
            "'turn off the AC in 20 minutes' = turn_off, delay_minutes 20. "
            "'turn on the light in half an hour, for 40 minutes' = turn_on, delay_minutes 30, for_minutes 40. "
            "'turn on the AC from 20:00 until 22:00' = turn_on, at_time 20:00, until_time 22:00. "
            "The tool works up to 24 hours ahead, survives a restart and reports in this chat when each action was "
            "carried out. Use any other scheduling or timer tool only for commands that are not turning something "
            "on or off. Never promise a later action unless the call succeeded, and write in your answer the "
            "times that the tool returned. When the tool answers that the device was already on (or already off), "
            "say exactly that, and when it will be turned off (or on). "
            "Use GetScheduledActions when asked what is scheduled, and CancelScheduledActions to cancel."
        ),
        "text_only": "For now I only understand text messages.",
        "voice_heard": "🎤 Heard: {text}",
        "voice_failed": "I could not make out the voice note. Please try again, or write it.",
        "voice_too_long": "The voice note is too long for me. Up to a minute, please.",
        "prompt_voice": (
            "This message was spoken as a voice note and turned into text automatically, so a word may be wrong. "
            "If it does not make sense for this home, do not guess: ask."
        ),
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
        "sched_now_done_on": "Turned on {name}.",
        "sched_now_done_off": "Turned off {name}.",
        "sched_now_already_on": "{name} was already on.",
        "sched_now_already_off": "{name} was already off.",
        "sched_now_already_on_then": "{name} was already on, so it will be turned off at {time}.",
        "sched_now_already_off_then": "{name} was already off, so it will be turned on at {time}.",
        "sched_now_sent_on": "Sent the turn-on command to {name}.",
        "sched_now_sent_off": "Sent the turn-off command to {name}.",
        "sched_now_failed_on": "Tried to turn on {name}, but it is still off.",
        "sched_now_failed_off": "Tried to turn off {name}, but it is still on.",
        "sched_now_error_on": "Could not turn on {name}.",
        "sched_now_error_off": "Could not turn off {name}.",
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
            "כשבקשה להדליק או לכבות מכשיר כוללת זמן, השתמש בכלי ScheduleAction: פעם אחת, עם הפעולה שביקשו, "
            "ובלי להפעיל בשביל אותה בקשה כלי הדלקה או כיבוי אחר או סקריפט. "
            "delay_minutes = הפעולה מתחילה בעוד כך וכך דקות (עוד 20 דקות, בעוד שעה). "
            "at_time = הפעולה מתחילה בשעה מסוימת (ב-18:30). "
            "for_minutes = הפעולה נמשכת רק כך וכך דקות (לחצי שעה, למשך 40 דקות), "
            "ו-until_time = היא נמשכת עד שעה מסוימת (עד 19:00): בסוף הזמן הכלי מבצע לבד את הפעולה ההפוכה. "
            "בלי delay_minutes ובלי at_time הפעולה מתחילה עכשיו. "
            "ב-name כתוב את שם המכשיר בדיוק כפי שהוא מופיע ברשימת המכשירים, גם אם המשתמש ניסח אותו אחרת. "
            "דוגמאות: 'תדליק את הדוד לחצי שעה' = turn_on, for_minutes 30. "
            "'כבה את האור לשעה' = turn_off, for_minutes 60. "
            "'כבה את המזגן בעוד 20 דקות' = turn_off, delay_minutes 20. "
            "'תדליק את האור עוד חצי שעה, למשך 40 דקות' = turn_on, delay_minutes 30, for_minutes 40. "
            "'תדליק את המזגן מ-20:00 עד 22:00' = turn_on, at_time 20:00, until_time 22:00. "
            "הכלי עובד עד 24 שעות קדימה, נשמר גם אחרי הפעלה מחדש ומדווח בצ'אט הזה כשכל פעולה בוצעה. "
            "בכלי תזמון או טיימר אחר השתמש רק לפקודות שאינן הדלקה או כיבוי. "
            "לעולם אל תבטיח פעולה עתידית אם הקריאה לכלי לא הצליחה, ובתשובה שלך כתוב את השעות שהכלי החזיר. "
            "כשהכלי עונה שהמכשיר כבר במצב דלוק (או כבר במצב כבוי), כתוב בדיוק את זה, ומתי הוא יכבה (או יידלק). "
            "כששואלים מה מתוזמן השתמש ב-GetScheduledActions, ולביטול ב-CancelScheduledActions."
        ),
        "text_only": "כרגע אני מבין רק הודעות טקסט.",
        "voice_heard": "🎤 שמעתי: {text}",
        "voice_failed": "לא הצלחתי להבין את ההודעה הקולית. אפשר לנסות שוב, או לכתוב.",
        "voice_too_long": "ההודעה הקולית ארוכה מדי בשבילי. עד דקה, בבקשה.",
        "prompt_voice": (
            "ההודעה הזאת נאמרה כהודעה קולית והומרה לטקסט אוטומטית, ולכן ייתכן שמילה בה שגויה. "
            "אם היא לא הגיונית לבית הזה, אל תנחש: שאל."
        ),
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
        "truth_already_on": "{name} כבר במצב דלוק, לא שיניתי כלום.",
        "truth_already_off": "{name} כבר במצב כבוי, לא שיניתי כלום.",
        "truth_still_off": "{name} עדיין במצב כבוי.",
        "truth_still_on": "{name} עדיין במצב דלוק.",
        "truth_climate_off": "{name} כבוי: רק הטמפרטורה שלו עודכנה, הוא לא הודלק.",
        "sched_tomorrow": "מחר {time}",
        "sched_now_done_on": "הדלקתי את {name}.",
        "sched_now_done_off": "כיביתי את {name}.",
        "sched_now_already_on": "{name} כבר במצב דלוק.",
        "sched_now_already_off": "{name} כבר במצב כבוי.",
        "sched_now_already_on_then": "{name} כבר במצב דלוק, לכן הכיבוי יתבצע בשעה {time}.",
        "sched_now_already_off_then": "{name} כבר במצב כבוי, לכן ההדלקה תתבצע בשעה {time}.",
        "sched_now_sent_on": "שלחתי פקודת הדלקה אל {name}.",
        "sched_now_sent_off": "שלחתי פקודת כיבוי אל {name}.",
        "sched_now_failed_on": "ניסיתי להדליק את {name}, אבל המצב עדיין כבוי.",
        "sched_now_failed_off": "ניסיתי לכבות את {name}, אבל המצב עדיין דלוק.",
        "sched_now_error_on": "לא הצלחתי להדליק את {name}.",
        "sched_now_error_off": "לא הצלחתי לכבות את {name}.",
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
        "sched_already_on": "⏰ הגיע הזמן להדליק את {name}, אבל לא היה צורך: כבר במצב דלוק.",
        "sched_already_off": "⏰ הגיע הזמן לכבות את {name}, אבל לא היה צורך: כבר במצב כבוי.",
        "sched_sent_on": "⏰ כמתוזמן, שלחתי פקודת הדלקה אל {name}.",
        "sched_sent_off": "⏰ כמתוזמן, שלחתי פקודת כיבוי אל {name}.",
        "sched_failed_on": "⚠️ ניסיתי להדליק את {name} כמתוזמן, אבל המצב עדיין כבוי. כדאי לבדוק.",
        "sched_failed_off": "⚠️ ניסיתי לכבות את {name} כמתוזמן, אבל המצב עדיין דלוק. כדאי לבדוק.",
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
