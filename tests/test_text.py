"""Tests for cleaning, tokenizing and stemming."""

from docsearch.text import STOPWORDS, normalize_text, stem, token_spans, tokenize


def test_normalize_text_collapses_whitespace():
    assert normalize_text("  Hello\n\n world\t!  ") == "Hello world !"
    assert normalize_text("") == ""


def test_tokenize_lowercases_and_splits_punctuation():
    assert tokenize("List comprehension: list.append(x), list.pop()!") == [
        "list",
        "comprehension",
        "list",
        "append",
        "x",
        "list",
        "pop",
    ]


def test_tokenize_keeps_language_names():
    assert tokenize("C++ and C# are languages") == ["c++", "and", "c#", "are", "languages"]
    assert tokenize("Use UTF-8 with HTTP/2") == ["use", "utf", "8", "with", "http", "2"]


def test_token_spans_match_original_text():
    text = "Python Lists are useful"
    spans = token_spans(text)
    assert [text[start:end] for _, start, end in spans] == ["Python", "Lists", "are", "useful"]


def test_tokenize_keeps_code_terms_whole():
    assert tokenize("Call __init__ on snake_case, then use C++ or C#") == [
        "call",
        "__init__",
        "on",
        "snake_case",
        "then",
        "use",
        "c++",
        "or",
        "c#",
    ]


def test_stop_words_include_common_words():
    assert "the" in STOPWORDS and "for" in STOPWORDS
    assert "list" not in STOPWORDS


def test_porter_stemmer_known_cases():
    cases = {
        "caresses": "caress",
        "ponies": "poni",
        "cats": "cat",
        "agreed": "agre",
        "plastered": "plaster",
        "motoring": "motor",
        "sing": "sing",
        "conflated": "conflat",
        "troubled": "troubl",
        "hopping": "hop",
        "falling": "fall",
        "filing": "file",
        "happy": "happi",
        "sky": "sky",
        "relational": "relat",
        "conditional": "condit",
        "rational": "ration",
        "vietnamization": "vietnam",
        "predication": "predic",
        "operator": "oper",
        "sensibiliti": "sensibl",
        "triplicate": "triplic",
        "formative": "form",
        "hopeful": "hope",
        "goodness": "good",
        "revival": "reviv",
        "allowance": "allow",
        "adjustment": "adjust",
        "dependent": "depend",
        "adoption": "adopt",
        "effective": "effect",
        "probate": "probat",
        "rate": "rate",
        "cease": "ceas",
        "controll": "control",
        "roll": "roll",
    }
    for word, expected in cases.items():
        assert stem(word) == expected, word


def test_stemmer_handles_programming_words_consistently():
    assert stem("indexing") == stem("indexes") == stem("indexed") == "index"
    assert stem("searching") == stem("searched") == stem("search")
    assert stem("running") == "run"
    # Words with symbols or digits stay unchanged, and are still consistent.
    assert stem("c++") == "c++"
    assert stem("__init__") == "__init__"
    assert stem("utf-8") == "utf-8"
    assert stem("3") == "3"
    assert stem("") == ""


def test_stemmer_is_case_insensitive():
    assert stem("Indexing") == stem("indexing")
