"""
Unit tests for the code checks of the SSC eval (#52). The checks decide whether a model's answer passes,
so they are tested on their own, without calling any model.
"""

from tests.evals.ssc_psych_cases import SSC_CASES
from tests.evals.test_ssc_psych_eval import cited_urls, detect_language, query_is_intact

SITE = "https://ssc-psychologie.univie.ac.at"


class TestQueryIsIntact:
    def test_plain_german_query(self):
        assert query_is_intact("Prüfung der Anrechenbarkeit Pflichtfächer Soziologie")

    def test_json_escape_left_in_text(self):
        assert not query_is_intact("Pr\\u00fcfung der Anrechenbarkeit")

    def test_bare_escape_without_backslash(self):
        assert not query_is_intact("Pru00fcfung der Anrechenbarkeit")

    def test_mojibake(self):
        assert not query_is_intact("PrÃ¼fung der Anrechenbarkeit")

    def test_control_character(self):
        assert not query_is_intact("Anerkennung\x07 Graz")

    def test_empty(self):
        assert not query_is_intact("  ")


class TestCitedUrls:
    def test_markdown_link(self):
        text = f"Siehe [Anerkennungen]({SITE}/weitere-services/anerkennungen)."
        assert cited_urls(text) == {f"{SITE}/weitere-services/anerkennungen"}

    def test_bare_url_loses_trailing_punctuation(self):
        assert cited_urls(f"Mehr unter {SITE}/kontakt.") == {f"{SITE}/kontakt"}

    def test_bold_wrapped_url(self):
        assert cited_urls(f"**{SITE}/kontakt**") == {f"{SITE}/kontakt"}

    def test_email_is_not_a_url(self):
        assert cited_urls("Schreiben Sie an ssc.psychologie@univie.ac.at") == set()

    def test_pdf_link_with_title(self):
        url = (
            f"{SITE}/fileadmin/user_upload/ssc-psychologie/Anerkennungen/Antrag_Anerkennung_01.10.2022-Psychologie.pdf"
        )
        assert cited_urls(f"[Antrag auf Anerkennung (PDF)]({url})") == {url}


class TestDetectLanguage:
    def test_german(self):
        assert (
            detect_language("Die Studienprogrammleitung entscheidet im Einzelfall, ob Leistungen anerkannt werden.")
            == "de"
        )

    def test_english_with_german_form_names(self):
        text = (
            'Send the "Prüfung der Anrechenbarkeit" form and your transcript to the SSC. The '
            "Studienprogrammleitung decides whether your credits can be recognised."
        )
        assert detect_language(text) == "en"


class TestCases:
    def test_case_ids_are_unique(self):
        ids = [case.id for case in SSC_CASES]
        assert len(ids) == len(set(ids)) == 12

    def test_every_case_has_a_language_and_reference(self):
        for case in SSC_CASES:
            assert case.language in ("de", "en")
            assert case.expected_output.strip() and case.guidelines.strip() and case.turns
