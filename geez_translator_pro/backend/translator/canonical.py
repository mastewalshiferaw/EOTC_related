"""Deterministic lookup of human-approved canonical liturgical translations.

This is NOT a translation cache: nothing here is ever populated from model output.
Only curated, church-approved passages are stored in ApprovedPassage and served
verbatim, so well-known prayers (e.g. the Lord's Prayer) never drift between
requests or get re-translated word by word.
"""
import re
from dataclasses import dataclass
from difflib import SequenceMatcher

_ETHIOPIC_PUNCTUATION = "፡።፣፤፥፦፧፨"
_PUNCTUATION_RE = re.compile(
    r"[" + _ETHIOPIC_PUNCTUATION + r"!?.,;:()\[\]{}\"'«»‹›—–\-_/\\]+"
)

# Orthographic variants that Tesseract / manuscripts commonly confuse.
# Used ONLY for matching, never for producing output.
_MATCH_VARIANT_MAP = str.maketrans({
    "ሠ": "ሰ",
    "ሐ": "ሀ",
    "ሓ": "ሀ",
    "ኃ": "ሀ",
    "ዐ": "አ",
    "ፀ": "ጸ",
})

DEFAULT_MIN_SIMILARITY = 0.85
MIN_ANCHOR_TERMS = 2

CANONICAL_LORDS_PRAYER_AMHARIC = """አባታችን ሆይ በሰማያት የምትኖር ስምህ ይቀደስ።
መንግሥትህ ትምጣ።
ፈቃድህ በሰማይ እንደሆነች እንዲሁም በምድር ትሁን።
የዕለት እንጀራችንን ስጠን ለዛሬ።
በደላችንንም ይቅር በለን እኛም የበደሉንን ይቅር እንደምንል።
አቤቱ ወደ ፈተናም አታግባን ከክፉ ሁሉ አድነን እንጂ።
መንግሥት ያንተ ናትና ኃይል ክብር ምስጋና ለዘላለሙ አሜን።"""


def normalize_for_matching(text: str) -> str:
    """Strip punctuation, unify whitespace and common Ethiopic spelling variants."""
    if not text:
        return ""
    stripped = _PUNCTUATION_RE.sub(" ", text)
    folded = stripped.translate(_MATCH_VARIANT_MAP)
    return re.sub(r"\s+", " ", folded).strip().lower()


@dataclass(frozen=True)
class CanonicalMatch:
    passage: object
    match_type: str
    score: float

    @property
    def approved_translation(self) -> str:
        return self.passage.approved_translation

    @property
    def title(self) -> str:
        return self.passage.title


def find_canonical_match(text: str, source: str, target: str,
                         min_similarity: float = DEFAULT_MIN_SIMILARITY):
    """Return a CanonicalMatch for an approved passage, or None.

    Exact normalized matches win immediately. Fuzzy matches tolerate OCR noise
    and manuscript variants, but require:
      - the input to cover at least half of the canonical source length
        (so a short snippet never returns a whole passage),
      - at least two distinctive signature terms (when defined),
      - character or token similarity >= min_similarity.
    """
    if not text or not text.strip():
        return None
    source = (source or "").strip()
    target = (target or "").strip()
    if not source or not target:
        return None

    from .models import ApprovedPassage

    normalized = normalize_for_matching(text)
    if not normalized:
        return None

    candidates = ApprovedPassage.objects.filter(
        source_lang__iexact=source, target_lang__iexact=target
    )
    best = None
    best_score = 0.0

    for passage in candidates:
        source_normalized = normalize_for_matching(passage.source_text)
        if not source_normalized:
            continue
        if normalized == source_normalized:
            return CanonicalMatch(passage, "exact", 1.0)

        # Never return a whole passage for a short fragment.
        if len(normalized) < 0.5 * len(source_normalized):
            continue

        signature_terms = {
            normalize_for_matching(term)
            for term in (passage.signature_terms or "").split()
            if term.strip()
        }
        matched_anchors = 0
        if signature_terms:
            matched_anchors = sum(1 for term in signature_terms if term in normalized)
            if matched_anchors < MIN_ANCHOR_TERMS:
                continue

        char_similarity = SequenceMatcher(None, normalized, source_normalized).ratio()
        input_tokens = set(normalized.split())
        source_tokens = set(source_normalized.split())
        token_containment = len(input_tokens & source_tokens) / max(
            1, min(len(input_tokens), len(source_tokens))
        )
        score = max(char_similarity, token_containment * 0.95)

        # Different Ge'ez recensions of the same fixed prayer share many roots
        # and distinctive terms even when the wording diverges. Allow a lower
        # similarity when several canonical anchors are present.
        threshold = min_similarity
        if len(signature_terms) >= 6 and matched_anchors >= 4:
            threshold = min(threshold, 0.60)

        if score >= threshold and score > best_score:
            best = passage
            best_score = score

    if best is None:
        return None
    return CanonicalMatch(best, "fuzzy", best_score)


def find_canonical_translation(text: str, source: str, target: str):
    """Convenience wrapper returning only the approved text (verbatim) or None."""
    match = find_canonical_match(text, source, target)
    return match.approved_translation if match else None
