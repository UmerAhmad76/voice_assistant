"""Deterministic keyword-intent replier for the healthcare / customer-support demo. It is intentionally simple
and fully testable; the ReplyGenerator interface lets you plug an LLM in later without touching the pipeline.
SAFETY: the healthcare demo never gives medical advice; emergency wording gets a fixed 'call emergency services' reply."""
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
        "en": "Sure, I can help you book an appointment. Which day and time suit you?",
        "ur": "جی ضرور، میں آپ کی اپوائنٹمنٹ بک کرنے میں مدد کر سکتا ہوں۔ آپ کو کون سا دن اور وقت مناسب ہے؟"},
    "cancel_appointment": {
        "en": "I can cancel your appointment. Could you tell me the date it is booked for?",
        "ur": "میں آپ کی اپوائنٹمنٹ منسوخ کر سکتا ہوں۔ براہ کرم بتائیں کہ وہ کس تاریخ کی ہے؟"},
    "opening_hours": {
        "en": "We are open from nine in the morning to five in the evening, Monday to Saturday.",
        "ur": "ہم پیر سے ہفتے تک صبح نو بجے سے شام پانچ بجے تک کھلے ہیں۔"},
    "human_agent": {
        "en": "I will connect you to a human agent. Please hold for a moment.",
        "ur": "میں آپ کو ہمارے نمائندے سے ملاتا ہوں۔ براہ کرم ایک لمحہ انتظار کریں۔"},
    "refund": {
        "en": "I can help with your refund. Could you share your order number?",
        "ur": "میں آپ کے ریفنڈ میں مدد کر سکتا ہوں۔ براہ کرم اپنا آرڈر نمبر بتائیں۔"},
    "order_status": {
        "en": "I can check your order. Could you share your order number?",
        "ur": "میں آپ کا آرڈر چیک کر سکتا ہوں۔ براہ کرم اپنا آرڈر نمبر بتائیں۔"},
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
    "en": "I am having trouble understanding. I will pass you to a team member.",
    "ur": "مجھے بات سمجھنے میں دقت ہو رہی ہے۔ میں آپ کو ہماری ٹیم کے رکن سے ملاتا ہوں۔"}


def handoff_text(language: str) -> str:
    """Used instead of asking yet another clarification once the per-conversation limit is reached."""
    return _HANDOFF[_lang(language)]
