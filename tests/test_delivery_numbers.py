"""Natural delivery, number layer: rupee amounts in Indian words, IDs in short digit groups."""

import pytest

from bolna.helpers.delivery import amount_words, digit_groups, find_spans, id_words, indian_number_words


@pytest.mark.parametrize(
    "n, words",
    [
        (0, "zero"),
        (7, "seven"),
        (19, "nineteen"),
        (40, "forty"),
        (45, "forty-five"),
        (100, "one hundred"),
        (105, "one hundred five"),
        (12433, "twelve thousand four hundred thirty-three"),
        (24000, "twenty-four thousand"),
        (100000, "one lakh"),
        (124500, "one lakh twenty-four thousand five hundred"),
        (1000500, "ten lakh five hundred"),  # empty groups are skipped
        (10000000, "one crore"),
        (1500000000, "one hundred fifty crore"),
    ],
)
def test_indian_number_words(n, words):
    assert indian_number_words(n) == words


@pytest.mark.parametrize(
    "number, unit, words",
    [
        ("1,24,500", None, "one lakh twenty-four thousand five hundred rupees"),
        ("124500", None, "one lakh twenty-four thousand five hundred rupees"),
        ("1", None, "one rupee"),
        ("8,500.50", None, "eight thousand five hundred rupees and fifty paise"),
        ("1.24", "lakh", "one lakh twenty-four thousand rupees"),  # exact amount, never "point"
        ("2", "crore", "two crore rupees"),
    ],
)
def test_amount_words(number, unit, words):
    assert amount_words(number, unit) == words


@pytest.mark.parametrize(
    "digits, groups",
    [
        ("4572219", ["457", "22", "19"]),  # 7: no lone last digit
        ("12345678", ["123", "456", "78"]),
        ("1234", ["12", "34"]),
        ("123456", ["123", "456"]),
        ("9876543210", ["98765", "43210"]),  # phone: 5 + 5
    ],
)
def test_digit_groups(digits, groups):
    assert digit_groups(digits) == groups


def test_id_words():
    assert id_words("LN", "4572219") == "L N, 4 5 7, 2 2, 1 9"


def _spoken(text):
    out, last = [], 0
    for start, end, words in find_spans(text):
        out += [text[last:start], words]
        last = end
    return "".join(out + [text[last:]])


@pytest.mark.parametrize(
    "text, spoken",
    [
        (
            "Your balance is ₹1,24,500.",
            "Your balance is one lakh twenty-four thousand five hundred rupees.",
        ),
        (
            "It is ₹1,24,500, due on the 5th.",
            "It is one lakh twenty-four thousand five hundred rupees, due on the 5th.",
        ),
        ("Pay Rs. 8,500 today.", "Pay eight thousand five hundred rupees today."),
        ("About ₹1.24 lakh is pending.", "About one lakh twenty-four thousand rupees is pending."),
        ("Your loan ID is LN4572219.", "Your loan ID is L N, 4 5 7, 2 2, 1 9."),
        ("Call 9876543210 now.", "Call 9 8 7 6 5, 4 3 2 1 0 now."),
        # Left alone: small plain numbers, dates, non-rupee amounts, years.
        ("Due on the 5th, in 3 days.", "Due on the 5th, in 3 days."),
        ("That is $500.", "That is $500."),
        ("By December 16, 2026.", "By December 16, 2026."),
    ],
)
def test_find_spans(text, spoken):
    assert _spoken(text) == spoken
