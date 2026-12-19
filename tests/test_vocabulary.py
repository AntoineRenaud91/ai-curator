from typing import Any

import pytest

from vocabulary import (
    VocabularyError,
    load_vocabulary,
    normalise,
    prompt_section,
    proposed_terms,
    resolve_tags,
)

VOC: dict[str, Any] = {
    "elements": {
        "terms": [
            {
                "name": "vocal samples",
                "definition": "Short voice fragments",
                "aliases": ["vocal sample", "vocal chops"],
            }
        ],
        "dropped": ["hi-hats"],
    }
}


def test_normalise() -> None:  # rule 1
    assert normalise("  Vocal   Chops ") == "vocal chops"


def test_alias_maps_to_term() -> None:  # rule 2
    rules = load_vocabulary(VOC)["elements"]
    tags = [{"tag": "Vocal Chops", "intensity": 3}]
    assert resolve_tags(tags, rules) == {"vocal samples": (3, "vocal chops")}


def test_dropped_word_is_removed() -> None:  # rule 3
    rules = load_vocabulary(VOC)["elements"]
    assert resolve_tags([{"tag": "hi-hats", "intensity": 4}], rules) == {}


def test_unknown_word_becomes_candidate() -> None:  # rule 4
    assert resolve_tags([{"tag": "Flute", "intensity": 2}], None) == {
        "flute": (2, "flute")
    }


def test_same_term_keeps_highest() -> None:  # rule 5
    rules = load_vocabulary(VOC)["elements"]
    tags = [
        {"tag": "vocal sample", "intensity": 2},
        {"tag": "vocal chops", "intensity": 4},
    ]
    assert resolve_tags(tags, rules) == {"vocal samples": (4, "vocal chops")}


def test_same_term_tie_keeps_first() -> None:  # rule 5
    rules = load_vocabulary(VOC)["elements"]
    tags = [
        {"tag": "vocal sample", "intensity": 3},
        {"tag": "vocal chops", "intensity": 3},
    ]
    assert resolve_tags(tags, rules) == {"vocal samples": (3, "vocal sample")}


def test_word_under_two_terms_stops() -> None:  # rule 6
    bad: dict[str, Any] = {
        "movement": {
            "terms": [
                {"name": "rolling", "definition": None, "aliases": ["driving"]},
                {"name": "driving", "definition": None, "aliases": []},
            ]
        }
    }
    with pytest.raises(VocabularyError, match=r"driving.*movement|movement.*driving"):
        load_vocabulary(bad)


def test_word_in_term_and_dropped_stops() -> None:  # rule 6
    bad: dict[str, Any] = {
        "elements": {
            "terms": [{"name": "hi-hats", "definition": None, "aliases": []}],
            "dropped": ["Hi-Hats"],
        }
    }
    with pytest.raises(VocabularyError, match="hi-hats"):
        load_vocabulary(bad)


def test_unknown_category_stops() -> None:
    with pytest.raises(VocabularyError, match="genre"):
        load_vocabulary({"genre": {"terms": []}})


def test_optional_fields_default() -> None:
    rules = load_vocabulary({"genres": {"terms": [{"name": "Techno"}]}})["genres"]
    assert [(t.name, t.definition) for t in rules.terms] == [("techno", None)]
    assert rules.dropped == set()


@pytest.mark.parametrize(
    "bad",
    [
        {"elements": {"terms": [{"name": "x", "alias": ["y"]}]}},
        {"elements": {"droped": ["z"]}},
        {"elements": {"terms": [{"name": "x", "aliases": "deep house"}]}},
        {"elements": {"dropped": "z"}},
    ],
)
def test_misspelt_or_misshapen_key_stops(bad: dict[str, Any]) -> None:
    with pytest.raises(VocabularyError):
        load_vocabulary(bad)


def test_prompt_section_lists_terms_by_category() -> None:
    vocabulary = load_vocabulary(
        {
            "movement": {
                "terms": [
                    {
                        "name": "swung",
                        "definition": "Delayed off-beats.",
                        "aliases": ["swing"],
                    },
                    {"name": "rolling"},
                ],
                "dropped": ["percussive"],
            },
            "genres": {"terms": [{"name": "deep house"}]},
            "elements": {"dropped": ["claps"]},
        }
    )
    assert prompt_section(vocabulary, {}) == (
        "## Known terms\n\n### `genres`\n\n- deep house\n\n"
        "### `movement`\n\n- swung: Delayed off-beats.\n- rolling\n"
    )


def test_proposed_terms_are_the_unknown_words() -> None:
    vocabulary = load_vocabulary(
        {
            "elements": {
                "terms": [{"name": "brass", "aliases": ["sax"]}],
                "dropped": ["claps"],
            }
        }
    )
    outputs: list[dict[str, Any]] = [
        {
            "genres": [{"tag": "Metal", "intensity": 5}],
            "atmosphere": [],
            "movement": [],
            "elements": [
                {"tag": "sax", "intensity": 4},
                {"tag": "claps", "intensity": 2},
                {"tag": "oud", "intensity": 5},
            ],
        },
        {
            "genres": [{"tag": "metal", "intensity": 3}],
            "atmosphere": [],
            "movement": [],
            "elements": [{"tag": "flute", "intensity": 4}],
        },
    ]
    proposed = proposed_terms(vocabulary, outputs)
    assert proposed["genres"] == ["metal"]
    assert proposed["elements"] == ["oud", "flute"]
    assert "- oud\n- flute\n" in prompt_section(vocabulary, proposed)


def test_intensity_zero_is_left_out() -> None:
    tags: list[dict[str, Any]] = [
        {"tag": "swung", "intensity": 0},
        {"tag": "rolling", "intensity": 3},
    ]
    assert resolve_tags(tags, None) == {"rolling": (3, "rolling")}
