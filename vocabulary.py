"""Vocabulary rules: map the raw tags of Astra to the terms of vocabulary.json."""

import re
from dataclasses import dataclass, field
from typing import Any

CATEGORIES = ("genres", "atmosphere", "movement", "elements")


class VocabularyError(Exception):
    """vocabulary.json is inconsistent."""


@dataclass(frozen=True)
class Term:
    name: str
    definition: str | None


@dataclass
class CategoryRules:
    terms: list[Term] = field(default_factory=lambda: [])
    lookup: dict[str, str] = field(default_factory=lambda: {})
    dropped: set[str] = field(default_factory=lambda: set())


def normalise(word: str) -> str:
    return re.sub(r"\s+", " ", word.strip().lower())


def _check_keys(where: str, data: dict[str, Any], allowed: set[str]) -> None:
    for key in data:
        if key not in allowed:
            raise VocabularyError(f"unknown key {key!r} in {where} of vocabulary.json")


def _check_list(where: str, value: object) -> None:
    if not isinstance(value, list):
        raise VocabularyError(f"{where} of vocabulary.json must be a list")


def _load_category(category: str, data: dict[str, Any]) -> CategoryRules:
    rules = CategoryRules()
    where = f"category {category!r}"
    _check_keys(where, data, {"terms", "dropped"})
    _check_list(f"terms of {where}", data.get("terms", []))
    _check_list(f"dropped of {where}", data.get("dropped", []))
    for entry in data.get("terms", []):
        _check_keys(f"a term of {where}", entry, {"name", "definition", "aliases"})
        _check_list(f"aliases of a term of {where}", entry.get("aliases", []))
        name = normalise(entry["name"])
        duplicate = any(term.name == name for term in rules.terms)
        rules.terms.append(Term(name, entry.get("definition")))
        for word in (name, *map(normalise, entry.get("aliases", []))):
            if duplicate or rules.lookup.setdefault(word, name) != name:
                raise VocabularyError(
                    f"{word!r} appears twice in category {category!r}"
                )
    rules.dropped = {normalise(word) for word in data.get("dropped", [])}
    for word in sorted(rules.dropped & rules.lookup.keys()):
        raise VocabularyError(f"{word!r} appears twice in category {category!r}")
    return rules


def load_vocabulary(data: dict[str, Any]) -> dict[str, CategoryRules]:
    for key in data:
        if key not in CATEGORIES:
            raise VocabularyError(f"unknown category {key!r} in vocabulary.json")
    return {key: _load_category(key, value) for key, value in data.items()}


def resolve_tags(
    tags: list[dict[str, Any]], rules: CategoryRules | None
) -> dict[str, tuple[int, str]]:
    """Return term name -> (intensity, raw word), in order of first appearance.

    Words the vocabulary does not know stand for themselves; of two tags of the
    same term, the more intense one is kept, the first on a tie.
    """
    resolved: dict[str, tuple[int, str]] = {}
    for tag in tags:
        raw = normalise(tag["tag"])
        intensity: int = tag["intensity"]
        if rules is None:
            name = raw
        elif raw in rules.dropped:
            continue
        else:
            name = rules.lookup.get(raw, raw)
        if name not in resolved or intensity > resolved[name][0]:
            resolved[name] = (intensity, raw)
    return resolved


def prompt_section(vocabulary: dict[str, CategoryRules]) -> str:
    """The known terms of each category, as the last section of the prompt."""
    lines = ["## Known terms"]
    for category in CATEGORIES:
        terms = vocabulary[category].terms if category in vocabulary else []
        if not terms:
            continue
        lines += ["", f"### `{category}`", ""]
        lines += [
            f"- {term.name}: {term.definition}" if term.definition else f"- {term.name}"
            for term in terms
        ]
    return "\n".join(lines) + "\n"
