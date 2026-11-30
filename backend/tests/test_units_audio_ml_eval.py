"""Unit tests for the pure modules (no database): WAV validation, storage, code-switching, replier, WER/CER,
provider-call wrapper."""
import io
import time
import wave

import pytest

from app.audio.wav import inspect_wav
from app.core.errors import BadRequestError
from app.eval.metrics import NORMALIZERS, align, char_edits, normalize_urdu, word_edits
from app.ml.calls import call_provider
from app.ml.code_switch import dominant_language, is_code_switched, segment_by_script
from app.ml.providers.fake import FakeTts
from app.ml.replies import RuleBasedReplier, clarification_text
from app.ml.types import ProviderRejected, ProviderTimeout, ProviderUnavailable
from app.storage.base import audio_key
from app.storage.local import LocalAudioStorage

LIMITS = dict(max_seconds=60, min_rate=8000, max_rate=48000)


def make_wav(seconds=1.0, rate=16000, channels=1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * channels * int(rate * seconds))
    return buf.getvalue()


# ---------- WAV ----------
def test_valid_wav_is_measured():
    info = inspect_wav(make_wav(1.5, 16000), **LIMITS)
    assert (info.sample_rate_hz, info.channels, info.duration_ms) == (16000, 1, 1500)


@pytest.mark.parametrize("data,code", [
    (b"", "UNSUPPORTED_AUDIO_FORMAT"),
    (b"ID3" + b"\x00" * 100, "UNSUPPORTED_AUDIO_FORMAT"),          # an MP3 renamed to .wav
    (b"RIFF" + b"\x00" * 4 + b"WAVE" + b"\x00" * 60, "INVALID_AUDIO"),   # right magic, garbage inside
    (make_wav(61), "AUDIO_TOO_LONG"),
    (make_wav(1, rate=4000), "INVALID_AUDIO"),                        # below the minimum sample rate
])
def test_bad_audio_is_rejected_with_specific_code(data, code):
    with pytest.raises(BadRequestError) as exc:
        inspect_wav(data, **LIMITS)
    assert exc.value.code == code


def test_truncated_wav_is_rejected():
    good = make_wav(1.0)
    with pytest.raises(BadRequestError):
        inspect_wav(good[: len(good) // 2], **LIMITS)   # header promises 1s, file holds 0.5s


# ---------- storage ----------
def test_storage_is_content_addressed_idempotent_and_safe(tmp_path):
    store = LocalAudioStorage(tmp_path)
    key = audio_key("a" * 64)
    assert store.put(key, b"one") == f"local://{key}"
    store.put(key, b"two")                            # same key again: no-op, never overwritten
    assert store.get(key) == b"one" and store.exists(key)
    assert [k for k, _ in store.iter_keys()] == [key]
    store.delete(key)
    assert not store.exists(key)
    for evil in ("../../etc/passwd", "audio/aa/../../x.wav", "/abs/path.wav", "audio/zz/" + "a" * 64 + ".wav"):
        with pytest.raises(ValueError):
            store.put(evil, b"x")


# ---------- code switching ----------
def test_script_segmentation_splits_urdu_and_english():
    segs = segment_by_script("مجھے ڈاکٹر سے appointment چاہیے", total_ms=2000, confidence=0.9)
    assert [(s.language, s.script) for s in segs] == [("ur", "arabic"), ("en", "latin"), ("ur", "arabic")]
    assert segs[0].start_ms == 0 and segs[-1].end_ms == 2000
    assert all(a.end_ms == b.start_ms and a.end_ms > a.start_ms for a, b in zip(segs, segs[1:]))   # gapless, valid
    assert is_code_switched(segs) and dominant_language(segs, "en") == "ur"


def test_single_language_and_stray_letter_are_not_code_switching():
    assert not is_code_switched(segment_by_script("I need help", total_ms=1000, confidence=1))
    assert not is_code_switched(segment_by_script("مجھے a مدد چاہیے", total_ms=1000, confidence=1))   # lone "a"
    assert segment_by_script("123 ... ؟", total_ms=500, confidence=1) == []
    assert dominant_language([], "ur") == "ur"


# ---------- replier ----------
@pytest.mark.parametrize("domain,text,lang,intent", [
    ("healthcare", "I want to book an appointment", "en", "book_appointment"),
    ("healthcare", "مجھے اپوائنٹمنٹ چاہیے", "ur", "book_appointment"),
    ("healthcare", "please cancel it", "en", "cancel_appointment"),
    ("healthcare", "what are your timings", "en", "opening_hours"),
    ("customer_support", "I want a refund", "en", "refund"),
    ("customer_support", "میرا آرڈر کہاں ہے", "ur", "order_status"),
    ("customer_support", "connect me to a human", "en", "human_agent"),
])
def test_replier_detects_intents(domain, text, lang, intent):
    out = RuleBasedReplier().reply(domain=domain, language=lang, user_text=text, history=[])
    assert out.intent == intent and out.intent_confidence >= 0.6 and out.language == lang


def test_emergency_wins_over_everything_and_never_gives_medical_advice():
    out = RuleBasedReplier().reply(domain="healthcare", language="en",
                                   user_text="I have chest pain, book an appointment", history=[])
    assert out.intent == "emergency" and "emergency number" in out.text and "cannot give medical advice" in out.text


def test_unknown_intent_has_low_confidence_so_pipeline_will_clarify():
    out = RuleBasedReplier().reply(domain="healthcare", language="ur", user_text="hmm okay", history=[])
    assert out.intent == "unknown" and out.intent_confidence < 0.5
    assert clarification_text("low_stt_confidence", "xx") == clarification_text("low_stt_confidence", "en")   # unknown lang -> en


# ---------- WER / CER ----------
def test_wer_counts_substitution_deletion_insertion():
    e = align("a b c d".split(), "a x c".split())
    assert (e.substitutions, e.deletions, e.insertions, e.ref_len) == (1, 1, 0, 4) and e.rate == 0.5
    assert align(["a"], "a b c".split()).rate == 2.0            # WER can exceed 1.0
    assert align([], []).rate == 0.0 and align("a b".split(), "a b".split()).errors == 0


def test_corpus_wer_is_not_the_average_of_sample_wers():
    short = align(["a"], ["b"])                                   # 1/1 = 100%
    long = align(("w " * 99 + "w").split(), ("w " * 99 + "w").split())   # 0/100 = 0%
    corpus = (short.errors + long.errors) / (short.ref_len + long.ref_len)
    assert abs(corpus - 1 / 101) < 1e-9 and (short.rate + long.rate) / 2 == 0.5   # the trap this design avoids


def test_urdu_normalization_ignores_punctuation_diacritics_and_letter_variants():
    assert normalize_urdu("پاکستان زندہ باد۔") == normalize_urdu("پاکستان زندہ باد")
    assert normalize_urdu("عِلم") == normalize_urdu("علم")                   # diacritics removed
    assert normalize_urdu("كتاب") == normalize_urdu("کتاب")                   # arabic kaf == urdu kaf
    assert normalize_urdu("علي") == normalize_urdu("علی")                     # arabic yeh == urdu yeh
    assert normalize_urdu("۱۲۳ Hello،  WORLD!") == "123 hello world"        # digits, case, spacing
    assert word_edits("میں ٹھیک ہوں۔", "میں ٹھیک ہوں", "urdu-v1").errors == 0
    assert word_edits("میں ٹھیک ہوں", "میں ٹھیک نہیں ہوں", "urdu-v1").insertions == 1


def test_char_error_rate_and_recipes_registry():
    assert char_edits("abcd", "abxd", "basic-v1").rate == 0.25
    assert set(NORMALIZERS) == {"basic-v1", "urdu-v1"}


# ---------- provider call wrapper ----------
def test_provider_timeout_is_classified_as_transient():
    with pytest.raises(ProviderTimeout):
        call_provider("stt", "slow", lambda: time.sleep(0.5), timeout=0.05)


def test_provider_crash_becomes_transient_unavailable_and_rejection_stays_permanent():
    def boom():
        raise RuntimeError("secret internal detail")

    def reject():
        raise ProviderRejected("no speech")

    with pytest.raises(ProviderUnavailable) as crash:
        call_provider("stt", "buggy", boom, timeout=1)
    assert crash.value.transient and "secret" not in str(crash.value)
    with pytest.raises(ProviderRejected) as rej:
        call_provider("stt", "strict", reject, timeout=1)
    assert not rej.value.transient


def test_provider_call_returns_result_and_latency():
    result, ms = call_provider("tts", "fake", FakeTts().synthesize, "hello", language="en", timeout=5)
    assert result.duration_ms >= 300 and ms >= 0
    inspect_wav(result.audio_wav, **LIMITS)                      # the fake TTS emits a genuinely valid WAV
