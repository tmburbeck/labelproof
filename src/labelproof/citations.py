"""Exact-substring citation matching.

The model returns a verbatim quote; code finds it and computes the offsets. Offsets reported by a
model are never trusted.

Normalisation only undoes typography that text extraction introduces. It must never change a digit,
a decimal point or a unit. That rules out Unicode NFKC, which turns "10⁹" into "109".
"""

from __future__ import annotations

from dataclasses import dataclass

_DROP = {"\u00ad", "\u200b", "\u200c", "\u200d", "\ufeff"}  # soft hyphen, zero-width characters
_MAP = {
    "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl",
    "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2212": "-",
    "\u00b5": "\u03bc",  # micro sign to Greek mu: same meaning, never to "m"
}


def normalise(text: str, *, join_hyphens: bool = True) -> tuple[str, list[int]]:
    """Return normalised text and, for each output character, its index in the input."""
    chars: list[str] = []
    index: list[int] = []
    for i, ch in enumerate(text):
        if ch in _DROP:
            continue
        for c in _MAP.get(ch, " " if ch.isspace() else ch):
            if c == " " and chars and chars[-1] == " ":
                continue
            chars.append(c)
            index.append(i)
    if not join_hyphens:
        return "".join(chars), index
    # Remove hyphens between letters, with or without a line break after them, so "contra-\nindicated"
    # matches "contraindicated". Hyphens next to digits stay: "5-\n10 mg" must not become "510 mg".
    out: list[str] = []
    pos: list[int] = []
    i = 0
    while i < len(chars):
        if chars[i] == "-" and out and out[-1].isalpha():
            j = i + 1
            if j < len(chars) and chars[j] == " ":
                j += 1
            if j < len(chars) and chars[j].isalpha():
                i = j
                continue
        out.append(chars[i])
        pos.append(index[i])
        i += 1
    return "".join(out), pos


@dataclass(frozen=True)
class Match:
    start: int  # offsets into the original source text
    end: int
    exact: bool
    clean: bool  # False when every occurrence cuts through a number or word


def _cuts_token(text: str, start: int, end: int) -> bool:
    """True if text[start:end] begins or ends inside a number or word ("5 mg" inside "2.5 mg")."""

    def joined(a: int) -> bool:
        if a <= 0 or a >= len(text):
            return False
        left, right = text[a - 1], text[a]
        # A letter against a digit is a boundary, not a cut: labels print "10mg" and "68645-300-59Store".
        if (left.isdigit() and right.isdigit()) or (left.isalpha() and right.isalpha()):
            return True
        if right.isdigit() and left in ".," and a >= 2 and text[a - 2].isdigit():
            return True
        # ".5 mg" quoted without its leading point, or "1" quoted out of "1.5" / "1,000"
        if right.isdigit() and left == ".":
            return True
        return left.isdigit() and right in ".," and a + 1 < len(text) and text[a + 1].isdigit()

    return joined(start) or joined(end)


def _without_stop(quote: str) -> str | None:
    """A model ends "None" with a full stop the label does not print. Only that last stop may go."""
    q = quote.rstrip()
    return q[:-1] if q.endswith(".") and q[:-1][-1:].isalpha() else None


class Source:
    """A source document prepared once for many quote lookups."""

    def __init__(self, text: str):
        self.text = text
        self._norm, self._index = normalise(text)

    def find(self, quote: str) -> Match | None:
        return self._find(quote) or (self._find(short) if (short := _without_stop(quote)) else None)

    def _find(self, quote: str) -> Match | None:
        if not quote.strip():
            return None
        hit = self._scan(self.text, quote.strip())
        if hit:
            start, end, clean = hit
            if clean:
                return Match(start, end, True, True)
        needle = normalise(quote)[0].strip()
        if not needle:
            return None
        nhit = self._scan(self._norm, needle)
        if nhit is None:
            return Match(hit[0], hit[1], True, False) if hit else None
        start, end, clean = nhit
        return Match(self._index[start], self._index[end - 1] + 1, False, clean)

    def places(self, quote: str) -> list[tuple[int, int]]:
        """Every place the quote stands without cutting a token, as offsets into the original text."""
        return self._places(quote) or (self._places(short) if (short := _without_stop(quote)) else [])

    def _places(self, quote: str) -> list[tuple[int, int]]:
        needle, out = normalise(quote)[0].strip(), []
        at = self._norm.find(needle) if needle else -1
        while at != -1:
            end = at + len(needle)
            if not _cuts_token(self._norm, at, end):
                out.append((self._index[at], self._index[end - 1] + 1))
            at = self._norm.find(needle, at + 1)
        return out

    def has_in_other_capitals(self, quote: str) -> bool:
        needle = normalise(quote)[0].strip().lower()
        hit = self._scan(self._norm.lower(), needle) if needle else None
        return bool(hit and hit[2])

    @staticmethod
    def _scan(haystack: str, needle: str) -> tuple[int, int, bool] | None:
        """First occurrence that does not cut a token, else the first occurrence."""
        first = None
        at = haystack.find(needle)
        while at != -1:
            end = at + len(needle)
            if not _cuts_token(haystack, at, end):
                return at, end, True
            first = first or (at, end, False)
            at = haystack.find(needle, at + 1)
        return first
