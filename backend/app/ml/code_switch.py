"""Code-switching helpers. HEURISTIC: language is inferred from SCRIPT (Arabic script => Urdu, Latin => English).
Limits: Roman Urdu (Urdu written in Latin letters) is indistinguishable from English by script and needs a real
language-id model; timings are estimated proportionally to text length unless a provider supplies alignments."""
from app.ml.types import SttSegment

_ARABIC_RANGES = ((0x0600, 0x06FF), (0x0750, 0x077F), (0xFB50, 0xFDFF), (0xFE70, 0xFEFF))


def script_of(ch: str) -> str | None:
    """'arabic' / 'latin' for letters, None for digits/punctuation/space (they inherit the surrounding run)."""
    cp = ord(ch)
    if any(lo <= cp <= hi for lo, hi in _ARABIC_RANGES) and ch.isalpha():
        return "arabic"
    if ("a" <= ch.lower() <= "z") or 0x00C0 <= cp <= 0x024F:
        return "latin"
    return None


def segment_by_script(text: str, *, total_ms: int, confidence: float,
                      arabic_language: str = "ur", latin_language: str = "en") -> list[SttSegment]:
    """Split text into maximal same-script runs. Neutral characters stay with the run they follow."""
    runs: list[list] = []   # [script, text]
    for ch in text:
        sc = script_of(ch)
        if sc is None:
            if runs:
                runs[-1][1] += ch
            continue
        if runs and runs[-1][0] == sc:
            runs[-1][1] += ch
        else:
            runs.append([sc, ch])
    runs = [[sc, t.strip()] for sc, t in runs if t.strip()]
    if not runs:
        return []
    total_chars = sum(len(t) for _, t in runs)
    total_ms = max(total_ms, len(runs))             # every segment needs end_ms > start_ms
    segments, cursor = [], 0
    for i, (sc, t) in enumerate(runs):
        end = total_ms if i == len(runs) - 1 else cursor + max(1, round(total_ms * len(t) / total_chars))
        end = max(end, cursor + 1)
        segments.append(SttSegment(text=t, language=arabic_language if sc == "arabic" else latin_language,
                                   script=sc, start_ms=cursor, end_ms=end, confidence=confidence))
        cursor = end
    return segments


def _letters(segment: SttSegment) -> int:
    return sum(1 for ch in segment.text if ch.isalpha())


def is_code_switched(segments: list[SttSegment], *, min_letters: int = 2) -> bool:
    """True when two or more languages each contribute a meaningful amount (ignores stray single letters)."""
    return len({s.language for s in segments if _letters(s) >= min_letters}) >= 2


def dominant_language(segments: list[SttSegment], fallback: str) -> str:
    totals: dict[str, int] = {}
    for s in segments:
        totals[s.language] = totals.get(s.language, 0) + _letters(s)
    return max(totals, key=totals.get) if totals and max(totals.values()) > 0 else fallback
