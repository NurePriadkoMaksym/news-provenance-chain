"""Input checks for texts that go to the model. The model is trained on long English news articles, so anything
else is rejected explicitly instead of receiving a meaningless score (negative scenario of lab 3)."""
import re

from ml.common import normalize

MIN_CHARS, MIN_WORDS, MAX_CHARS_UPLOAD = 200, 40, 200_000
MIN_LATIN_SHARE = 0.6


def validate_text(text: str) -> list[dict]:
    t = normalize(text)
    issues = []
    if len(t) > MAX_CHARS_UPLOAD:
        issues.append({"code": "too_long", "message": f"Text is {len(t)} characters, the limit is {MAX_CHARS_UPLOAD}."})
    if len(t) < MIN_CHARS:
        issues.append({"code": "too_short", "message": f"Text has {len(t)} characters, at least {MIN_CHARS} are needed: the model is trained on full articles."})
    words = re.findall(r"\w+", t)
    if len(words) < MIN_WORDS:
        issues.append({"code": "too_few_words", "message": f"Text has {len(words)} words, at least {MIN_WORDS} are needed."})
    letters = [c for c in t if c.isalpha()]
    if letters:
        latin = sum(c.isascii() for c in letters) / len(letters)
        if latin < MIN_LATIN_SHARE:
            issues.append({"code": "not_english", "message": f"Only {latin:.0%} of letters are Latin: the model supports English texts only."})
    elif t:
        issues.append({"code": "no_letters", "message": "Text contains no letters."})
    return issues
