"""Text handling for the job search, done in Python so every database behaves alike.

The search is plain SQL on the normalised columns ``JobPosting.search_title``,
``search_location`` and ``search_text`` (see ``employers.models``). Both sides go
through :func:`normalize`, so the same word is found however it was typed:

* case and Latin accents: ``Résumé`` finds ``resume`` (NFKD, accents dropped);
* Arabic and Persian letter variants: Arabic ``ي``/``ك`` and Persian ``ی``/``ک`` are
  one letter, ``آ أ إ`` are ``ا``, ``ة`` is ``ه``; short vowels and tatweel are dropped;
* the zero-width non-joiner (``می‌خواهم``) counts as a space;
* Persian and Arabic-Indic digits become ASCII digits.

A query is split into terms (:func:`tokenize`); a posting matches when it contains
every term, in any order.
"""

import unicodedata
from collections.abc import Iterable

#: Most terms of one query that are used; the rest is ignored (keeps the SQL small).
MAX_TERMS = 8
#: Longest query text that is looked at.
MAX_QUERY_LENGTH = 200

_LETTERS = {
    "\u064a": "\u06cc",  # Arabic yeh -> Persian yeh
    "\u0649": "\u06cc",  # alef maksura -> Persian yeh
    "\u0643": "\u06a9",  # Arabic kaf -> Persian keheh
    "\u0629": "\u0647",  # teh marbuta -> heh
    "\u06c0": "\u0647",  # heh with yeh above -> heh
    "\u0640": "",  # tatweel
    "\u200c": " ",  # zero-width non-joiner
    "\u200d": "",  # zero-width joiner
    "\u200e": "",  # left-to-right mark
    "\u200f": "",  # right-to-left mark
}
_PERSIAN_DIGITS = "\u06f0\u06f1\u06f2\u06f3\u06f4\u06f5\u06f6\u06f7\u06f8\u06f9"
_ARABIC_DIGITS = "\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669"
_DIGITS = {ord(d): str(i) for i, d in enumerate(_PERSIAN_DIGITS)}
_DIGITS.update({ord(d): str(i) for i, d in enumerate(_ARABIC_DIGITS)})
_TABLE = {ord(src): dst for src, dst in _LETTERS.items()} | _DIGITS
# Punctuation at the edge of a word that is not part of it ("python," "(remote)").
_EDGE = "\"'`\u201c\u201d\u2018\u2019\u00ab\u00bb.,;:!?()[]{}<>\u060c\u061b\u061f"


def normalize(text: str) -> str:
    """Lower case, accent-free, Persian/Arabic-unified text with single spaces."""
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", text).translate(_TABLE)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(stripped.casefold().split())


def tokenize(query: str) -> list[str]:
    """The distinct search terms of ``query``, normalised, at most ``MAX_TERMS``.

    ``c++``, ``c#`` and ``node.js`` stay whole; quotes, brackets and trailing
    punctuation are cut off the edges of a word.
    """
    terms: list[str] = []
    for raw in normalize(query[:MAX_QUERY_LENGTH]).split():
        word = raw.strip(_EDGE)
        if word and word not in terms:
            terms.append(word)
        if len(terms) == MAX_TERMS:
            break
    return terms


def build_search_title(title: str) -> str:
    return normalize(title)


def build_search_location(location: str, country: str) -> str:
    return normalize(f"{location} {country}")


def build_search_text(  # noqa: PLR0913 - one keyword per searched field
    *,
    title: str,
    employer_name: str,
    skills: Iterable[str],
    location: str,
    country: str,
    description: str,
    schedule: str = "",
    requirements: str = "",
) -> str:
    """Everything a search looks through, in one normalised string."""
    return normalize(
        " ".join(
            [
                title,
                employer_name,
                *skills,
                location,
                country,
                schedule,
                description,
                requirements,
            ]
        )
    )
