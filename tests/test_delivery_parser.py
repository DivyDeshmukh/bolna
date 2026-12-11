"""Natural delivery, streaming parser: cues and numbers split across LLM pieces (rule: works with split pieces)."""

import pytest

from bolna.helpers.delivery import DeliveryParser


def run(pieces, sequence_id=1):
    """Feed pieces as one reply; return the released pieces."""
    parser = DeliveryParser()
    return [parser.feed(text, sequence_id, is_last=(i == len(pieces) - 1)) for i, text in enumerate(pieces)]


def joined(pieces):
    return "".join(piece.text for piece in pieces)


@pytest.mark.parametrize("cue", ["[soft]", "(soft)", "*soft*", "[SOFT]", "[ Soft ]", "( soft )"])
def test_cue_variants_are_stripped_and_mark_the_reply_soft(cue):
    out = run([f"{cue} I'm so sorry to hear that. ", "There's no pressure today."])
    assert joined(out) == "I'm so sorry to hear that. There's no pressure today."
    assert all(piece.soft for piece in out)


@pytest.mark.parametrize(
    "pieces",
    [
        ["[so", "ft] I'm sorry."],
        ["[", "soft] I'm sorry."],
        ["[s", "o", "f", "t", "] I'm sorry."],
        ["(sof", "t) I'm sorry."],
    ],
)
def test_cue_split_across_pieces(pieces):
    out = run(pieces)
    assert joined(out) == "I'm sorry."
    assert out[-1].soft
    assert all("[" not in piece.text and "(" not in piece.text for piece in out)


def test_only_the_unfinished_tail_is_held():
    out = run(["I'm sorry to hear that. [so", "ft] Take your time."])
    assert out[0].text == "I'm sorry to hear that. "  # released at once, not delayed by the tail


def test_not_a_cue_keeps_the_words_and_drops_the_bracket():
    assert joined(run(["Put it on the [sof", "a, please."])) == "Put it on the sofa, please."


def test_real_parentheses_are_kept():
    assert joined(run(["We can (", "if you like) move the date."])) == "We can (if you like) move the date."


def test_unfinished_cue_at_the_end_of_a_reply_is_dropped():
    assert joined(run(["Thank you. [so"])) == "Thank you. "


def test_amount_split_across_pieces_is_released_whole():
    out = run(["Your balance is ₹1,24,", "500. Please pay soon."])
    assert out[0].text == "Your balance is "
    assert out[1].text == "₹1,24,500. Please pay soon."


def test_currency_mark_alone_is_held():
    out = run(["Your balance is Rs. ", "8,500 today."])
    assert out[0].text == "Your balance is "
    assert joined(out) == "Your balance is Rs. 8,500 today."


def test_id_split_across_pieces_is_released_whole():
    out = run(["Your loan ID is LN457", "2219. Keep it handy."])
    assert out[0].text == "Your loan ID is "
    assert out[1].text.startswith("LN4572219.")


def test_ordinary_short_words_are_not_held():
    assert run(["Thank you for your", " patience."])[0].text == "Thank you for your"


def test_held_number_is_spoken_on_the_last_piece():
    assert joined(run(["Your balance is ₹1,24,500"])) == "Your balance is ₹1,24,500"


def test_normal_reply_is_untouched():
    out = run(["Your next installment is due on the 20th. ", "You can pay online."])
    assert joined(out) == "Your next installment is due on the 20th. You can pay online."
    assert not any(piece.soft or piece.sentence_break_at for piece in out)


def test_sentence_break_once():
    out = run(["[soft] I'm so sorry to hear that. ", "There's no pressure. ", "We can talk later."])
    # The first sentence ends exactly at the end of piece 1, so the pause opens piece 2 (the tested placement).
    assert out[0].sentence_break_at is None
    assert out[1].sentence_break_at == 0
    assert out[2].sentence_break_at is None


def test_sentence_break_inside_a_piece_stays_there():
    out = run(["[soft] I'm so sorry. There is no pressure ", "at all."])
    assert out[0].sentence_break_at == len("I'm so sorry.")
    assert out[1].sentence_break_at is None


def test_first_sentence_spanning_pieces():
    out = run(["[soft] I'm so sorry ", "to hear that. There's no pressure."])
    assert out[0].sentence_break_at is None
    assert out[1].sentence_break_at == len("to hear that.")


def test_decimal_point_is_not_a_sentence_end():
    out = run(["[soft] About ₹1.5 lakh is pending. Take ", "your time."])
    assert out[0].sentence_break_at == len("About ₹1.5 lakh is pending.")


def test_cue_in_the_middle_softens_the_rest_without_a_first_pause():
    out = run(["Your payment is due. ", "[soft] I understand it is hard."])
    assert not out[0].soft and out[1].soft
    assert joined(out) == "Your payment is due. I understand it is hard."
    assert out[1].sentence_break_at is None


def run_cut(pieces, sequence_id=1):
    """bolna's real chunking: pieces cut at a space that was dropped."""
    parser = DeliveryParser(cut_space=True)
    return [parser.feed(text, sequence_id, is_last=(i == len(pieces) - 1)) for i, text in enumerate(pieces)]


def bolna_join(pieces):
    """How history rebuilds the reply: " " + each piece (task_manager.py llm_response)."""
    return " ".join(piece.text for piece in pieces if piece.text)


def test_cut_space_currency_split_at_its_space_is_rejoined_with_the_space():
    out = run_cut(["Your balance is Rs.", "8,500 today, thank you."])
    assert out[0].text == "Your balance is"  # no edge space: history and the voice add the cut space back
    assert out[1].text == "Rs. 8,500 today, thank you."
    assert bolna_join(out) == "Your balance is Rs. 8,500 today, thank you."


def test_cut_space_spaced_cue_split_at_its_space():
    out = run_cut(["[", "soft ] I'm so sorry to hear that.", "There is no pressure."])
    assert bolna_join(out) == "I'm so sorry to hear that. There is no pressure."
    assert out[1].soft


def test_cut_space_normal_reply_is_unchanged():
    pieces = ["Your next installment is due on", "the 20th, and you can pay it", "online."]
    assert [piece.text for piece in run_cut(pieces)] == pieces


def test_cut_space_cue_mid_reply_leaves_no_double_space():
    out = run_cut(["Your payment is due.", "[soft] I understand it is hard."])
    assert bolna_join(out) == "Your payment is due. I understand it is hard."


def test_state_resets_on_a_new_sequence():
    parser = DeliveryParser()
    parser.feed("[soft] I'm sorry. [so", 1, is_last=False)
    nxt = parser.feed("Your balance is due.", 2, is_last=True)  # the next reply: back to normal
    assert nxt.text == "Your balance is due."
    assert not nxt.soft and nxt.sentence_break_at is None
