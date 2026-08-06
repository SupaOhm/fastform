import unittest

from fastform import match
from fastform.parse import (
    TYPE_FILE_UPLOAD,
    TYPE_MULTIPLE_CHOICE,
    TYPE_SHORT_ANSWER,
    FormSpec,
    Question,
)


def spec(*questions):
    return FormSpec(
        form_id="X", action_path="/p", page_count=1, questions=list(questions)
    )


BANK = [
    {"match": ["full name", "your name"], "value": "Test Person"},
    {"match": ["email address"], "regex": "e-?mail", "value": "test@example.com"},
    {"match": ["which city"], "value": "Bangkok"},
]


class TestNormalize(unittest.TestCase):
    def test_casefolds_and_strips_punctuation(self):
        self.assertEqual(match.normalize("What is your Name?"), "what is your name")

    def test_collapses_whitespace(self):
        self.assertEqual(match.normalize("a   b\n c"), "a b c")


class TestFill(unittest.TestCase):
    def test_exact_text_match_fills(self):
        s = spec(Question("111", "full name", TYPE_SHORT_ANSWER, True))
        filled = match.fill(s, BANK)
        self.assertEqual(filled.pairs, [("111", "Test Person")])
        self.assertEqual(filled.gaps, [])

    def test_regex_wins_and_scores_one(self):
        s = spec(Question("222", "Your E-Mail", TYPE_SHORT_ANSWER, True))
        filled = match.fill(s, BANK)
        self.assertEqual(filled.pairs, [("222", "test@example.com")])
        self.assertEqual(filled.confidence, 1.0)

    def test_unmatched_required_becomes_a_gap(self):
        s = spec(Question("333", "Favourite dinosaur", TYPE_SHORT_ANSWER, True))
        filled = match.fill(s, BANK)
        self.assertEqual(filled.pairs, [])
        self.assertEqual([q.entry_id for q in filled.gaps], ["333"])

    def test_unmatched_optional_is_omitted_not_a_gap(self):
        s = spec(Question("444", "Favourite dinosaur", TYPE_SHORT_ANSWER, False))
        filled = match.fill(s, BANK)
        self.assertEqual(filled.pairs, [])
        self.assertEqual(filled.gaps, [])

    def test_choice_value_must_exist_in_options(self):
        s = spec(
            Question(
                "555",
                "Which city?",
                TYPE_MULTIPLE_CHOICE,
                True,
                options=["Bangkok Metropolitan Region", "Phuket"],
            )
        )
        filled = match.fill(s, BANK)
        self.assertEqual(filled.pairs, [])
        self.assertEqual([q.entry_id for q in filled.gaps], ["555"])

    def test_choice_value_present_in_options_fills(self):
        s = spec(
            Question(
                "666",
                "Which city?",
                TYPE_MULTIPLE_CHOICE,
                True,
                options=["Bangkok", "Phuket"],
            )
        )
        filled = match.fill(s, BANK)
        self.assertEqual(filled.pairs, [("666", "Bangkok")])

    def test_blockers_are_reported_separately(self):
        s = spec(Question("777", "Upload", TYPE_FILE_UPLOAD, False))
        filled = match.fill(s, BANK)
        self.assertEqual([q.entry_id for q in filled.blockers], ["777"])

    def test_confidence_is_min_over_required_questions(self):
        s = spec(
            Question("111", "full name", TYPE_SHORT_ANSWER, True),
            Question("333", "Favourite dinosaur", TYPE_SHORT_ANSWER, True),
        )
        filled = match.fill(s, BANK)
        self.assertEqual(filled.confidence, 0.0)

    def test_confidence_is_one_when_no_required_questions(self):
        s = spec(Question("444", "Anything", TYPE_SHORT_ANSWER, False))
        self.assertEqual(match.fill(s, BANK).confidence, 1.0)


if __name__ == "__main__":
    unittest.main()
