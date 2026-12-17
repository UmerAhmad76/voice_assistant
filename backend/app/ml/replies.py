"""Deterministic keyword-intent replier for the healthcare / customer-support assistant. It is intentionally simple
and fully testable; the ReplyGenerator interface lets you plug an LLM in later without touching the pipeline.
SAFETY: the healthcare assistant never gives medical advice; emergency wording gets a fixed 'call emergency services' reply."""
import unicodedata

from app.db.enums import Domain
from app.ml.types import ReplyOutput

# intent -> keywords (Urdu script, Roman Urdu, English). Order in each domain list = priority.
_INTENTS = {
    Domain.HEALTHCARE.value: [
        ("emergency", ["emergency", "ایمرجنسی", "ہنگامی", "chest pain", "سینے میں درد", "بے ہوش", "bachao", "بچاؤ"]),
        ("cancel_appointment", ["cancel", "کینسل", "منسوخ"]),
        ("book_appointment", ["appointment", "book", "اپوائنٹمنٹ", "ملاقات", "booking", "چیک اپ", "checkup"]),
        ("opening_hours", ["timing", "timings", "hours", "open", "اوقات", "کھلا", "کھلتا"]),
    ],
    Domain.CUSTOMER_SUPPORT.value: [
        ("human_agent", ["agent", "human", "representative", "انسان", "نمائندے", "نمائندہ"]),
        ("refund", ["refund", "ریفنڈ", "پیسے واپس", "رقم واپس"]),
        ("order_status", ["order", "track", "tracking", "آرڈر", "ٹریک", "status"]),
    ],
}

_REPLIES = {
    "emergency": {
        "en": "If this is a medical emergency, please call your local emergency number right now. I cannot give medical advice.",
        "ur": "اگر یہ طبی ایمرجنسی ہے تو براہ کرم فوراً اپنے علاقے کا ایمرجنسی نمبر ملائیں۔ میں طبی مشورہ نہیں دے سکتا۔"},
    "book_appointment": {
        "en": "Sure, I can help you prepare an appointment request. Please contact your clinic to confirm the date and time.",
        "ur": "جی ضرور، میں آپ کی اپوائنٹمنٹ کی درخواست میں مدد کر سکتا ہوں۔ تاریخ اور وقت کی تصدیق کے لیے کلینک سے رابطہ کریں۔"},
    "cancel_appointment": {
        "en": "To cancel an appointment, contact your clinic directly with your appointment details. I cannot cancel it here.",
        "ur": "اپوائنٹمنٹ منسوخ کرنے کے لیے اپنی تفصیلات کے ساتھ کلینک سے رابطہ کریں۔ میں یہاں اسے منسوخ نہیں کر سکتا۔"},
    "opening_hours": {
        "en": "I do not have verified clinic hours. Please check with your clinic.",
        "ur": "میرے پاس کلینک کے تصدیق شدہ اوقات نہیں ہیں۔ براہ کرم اپنے کلینک سے معلوم کریں۔"},
    "human_agent": {
        "en": "Please contact a human agent through your support channel. I cannot transfer calls.",
        "ur": "براہ کرم اپنے سپورٹ چینل کے نمائندے سے رابطہ کریں۔ میں کال منتقل نہیں کر سکتا۔"},
    "refund": {
        "en": "For a refund, contact the store support team with your order number. I cannot issue refunds here.",
        "ur": "ریفنڈ کے لیے اپنے آرڈر نمبر کے ساتھ متعلقہ اسٹور کی سپورٹ سے رابطہ کریں۔ میں یہاں ریفنڈ جاری نہیں کر سکتا۔"},
    "order_status": {
        "en": "Check your order confirmation for its tracking link, or contact the store support team. I cannot access your orders.",
        "ur": "اپنے آرڈر کی تصدیق میں ٹریکنگ لنک دیکھیں یا متعلقہ اسٹور کی سپورٹ سے رابطہ کریں۔ مجھے آپ کے آرڈرز تک رسائی نہیں ہے۔"},
}

_CLARIFY = {
    "low_stt_confidence": {
        "en": "Sorry, I could not hear that clearly. Could you please say it again?",
        "ur": "معاف کیجیے، آپ کی بات واضح سنائی نہیں دی۔ کیا آپ دوبارہ بتا سکتے ہیں؟"},
    "low_language_confidence": {
        "en": "Sorry, I am not sure which language you used. Could you please repeat that?",
        "ur": "معاف کیجیے، مجھے یقین نہیں کہ آپ نے کون سی زبان استعمال کی۔ کیا آپ دوبارہ کہہ سکتے ہیں؟"},
    "ambiguous_intent": {
        "en": "Could you tell me a little more about what you need help with?",
        "ur": "کیا آپ تھوڑا مزید بتا سکتے ہیں کہ آپ کو کس بارے میں مدد چاہیے؟"},
}


def _lang(language: str) -> str:
    return language if language in ("ur", "en") else "en"


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).lower()


def clarification_text(reason: str, language: str) -> str:
    return _CLARIFY[reason][_lang(language)]


class RuleBasedReplier:
    def reply(self, *, domain: str, language: str, user_text: str, history: list[tuple[str, str]]) -> ReplyOutput:
        text, lang = _normalize(user_text), _lang(language)
        for intent, keywords in _INTENTS.get(domain, []):
            matches = sum(1 for k in keywords if _normalize(k) in text)
            if matches:
                return ReplyOutput(_REPLIES[intent][lang], lang, intent, min(0.95, 0.6 + 0.2 * matches))
        return ReplyOutput(_CLARIFY["ambiguous_intent"][lang], lang, "unknown", 0.2)


_HANDOFF = {
    "en": "I am having trouble understanding. Please contact a team member directly.",
    "ur": "مجھے بات سمجھنے میں دقت ہو رہی ہے۔ براہ کرم ٹیم کے رکن سے براہ راست رابطہ کریں۔"}


def handoff_text(language: str) -> str:
    """Used instead of asking yet another clarification once the per-conversation limit is reached."""
    return _HANDOFF[_lang(language)]
