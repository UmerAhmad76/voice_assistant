"""WER / CER with explicit text normalization. Results are only comparable within the SAME normalization recipe,
which is why every eval run stores its recipe name. Counts (S/D/I) are returned, not just the rate, so a corpus
WER can be computed correctly as sum(edits) / sum(reference words) instead of averaging per-sample rates."""
import re
import unicodedata
from dataclasses import dataclass

# Arabic-script variants that Urdu keyboards/ASR emit inconsistently, mapped to the canonical Urdu letter.
_URDU_LETTER_MAP = str.maketrans({"\u064A": "\u06CC", "\u0649": "\u06CC", "\u06D0": "\u06CC",   # yeh forms -> ی
                                  "\u0643": "\u06A9"})                                          # arabic kaf -> ک
_DROP = re.compile(r"[\u064B-\u065F\u0670\u0640\u200B-\u200F\u202A-\u202E]")   # harakat, tatweel, zero-width, bidi marks
_SPACES = re.compile(r"\s+")


def _basic(text: str) -> str:
    out = []
    for ch in unicodedata.normalize("NFKC", text):
        cat = unicodedata.category(ch)
        if cat == "Nd":
            out.append(str(unicodedata.decimal(ch)))        # Arabic-Indic / Persian digits -> ASCII
        elif cat[0] in ("P", "S"):
            out.append(" ")                                   # punctuation incl. Urdu full stop ۔ and comma ،
        else:
            out.append(ch)
    return _SPACES.sub(" ", "".join(out).lower()).strip()


def normalize_basic(text: str) -> str:
    return _basic(text)


def normalize_urdu(text: str) -> str:
    return _basic(_DROP.sub("", unicodedata.normalize("NFKC", text)).translate(_URDU_LETTER_MAP))


NORMALIZERS = {"basic-v1": normalize_basic, "urdu-v1": normalize_urdu}


@dataclass(frozen=True)
class Edits:
    substitutions: int
    deletions: int
    insertions: int
    ref_len: int

    @property
    def errors(self) -> int:
        return self.substitutions + self.deletions + self.insertions

    @property
    def rate(self) -> float:
        return self.errors / self.ref_len if self.ref_len else 0.0


def align(ref: list, hyp: list) -> Edits:
    """Levenshtein distance with S/D/I counts (two-row DP: memory is O(len(hyp)))."""
    prev = [(j, 0, 0, j) for j in range(len(hyp) + 1)]            # (cost, subs, dels, ins)
    for i in range(1, len(ref) + 1):
        cur = [(i, 0, i, 0)]
        for j in range(1, len(hyp) + 1):
            if ref[i - 1] == hyp[j - 1]:
                cur.append(prev[j - 1])
                continue
            sub, dele, ins = prev[j - 1], prev[j], cur[j - 1]
            options = [(sub[0] + 1, sub[1] + 1, sub[2], sub[3]),
                       (dele[0] + 1, dele[1], dele[2] + 1, dele[3]),
                       (ins[0] + 1, ins[1], ins[2], ins[3] + 1)]
            cur.append(min(options, key=lambda t: t[0]))
        prev = cur
    _, s, d, i = prev[-1]
    return Edits(s, d, i, len(ref))


def word_edits(reference: str, hypothesis: str, normalization: str) -> Edits:
    norm = NORMALIZERS[normalization]
    return align(norm(reference).split(), norm(hypothesis).split())


def char_edits(reference: str, hypothesis: str, normalization: str) -> Edits:
    norm = NORMALIZERS[normalization]
    return align(list(norm(reference)), list(norm(hypothesis)))
