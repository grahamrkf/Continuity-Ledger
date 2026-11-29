from continuity_ledger.domain.languages import normalize_language


def test_aliases_fold_to_one_code():
    assert normalize_language("ja") == "jpn"
    assert normalize_language("JPN") == "jpn"
    assert normalize_language("fra") == normalize_language("fre") == normalize_language("fr") == "fre"
    assert normalize_language("en-US") == "eng"


def test_missing_is_und_and_unknown_kept():
    assert normalize_language(None) == "und"
    assert normalize_language("  ") == "und"
    assert normalize_language("und") == "und"
    assert normalize_language("qaa") == "qaa"
