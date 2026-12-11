"""Natural delivery, renderers: what Cartesia (and every other voice) receives for a released piece."""

from bolna.helpers.delivery import DeliveryPiece, _clamp, render_cartesia, render_plain

SOFT = '<speed ratio="0.9"/><volume ratio="0.9"/>'
AMOUNT_WORDS = "one lakh twenty-four thousand five hundred rupees"


def test_normal_reply_without_numbers_is_unchanged():
    piece = DeliveryPiece(text="Your next installment is due on the 20th. ")
    assert render_cartesia(piece, "sonic-3.6") == piece.text
    assert render_plain(piece) == piece.text


def test_first_soft_piece_starts_with_no_silence_and_pauses_after_the_first_sentence():
    piece = DeliveryPiece(
        text="I'm so sorry to hear that. There's no pressure. ",
        soft=True,
        sentence_break_at=len("I'm so sorry to hear that."),
    )
    sent = render_cartesia(piece, "sonic-3.6")
    assert sent == SOFT + 'I\'m so sorry to hear that.<break time="200ms"/> There\'s no pressure. '
    assert not sent.startswith("<break")  # rule 4: nothing delays the first word


def test_sentence_pause_can_open_a_piece():
    piece = DeliveryPiece(text="There's no pressure.", soft=True, sentence_break_at=0)
    assert render_cartesia(piece, "sonic-3.6") == SOFT + '<break time="200ms"/>There\'s no pressure.'


def test_later_soft_pieces_repeat_the_soft_tags_without_pauses():
    piece = DeliveryPiece(text="We can look at options together.", soft=True)
    assert render_cartesia(piece, "sonic-3.6") == SOFT + "We can look at options together."


def test_amount_in_a_normal_reply_is_slowed_and_closed_to_normal():
    piece = DeliveryPiece(text="Your balance is ₹1,24,500, due Friday.")
    assert render_cartesia(piece, "sonic-3.6") == (
        f'Your balance is <speed ratio="0.9"/>{AMOUNT_WORDS}<speed ratio="1.0"/>, due Friday.'
    )


def test_id_in_a_normal_reply_is_grouped_and_slowed():
    piece = DeliveryPiece(text="Your loan ID is LN4572219.")
    assert render_cartesia(piece, "sonic-3.6") == (
        'Your loan ID is <speed ratio="0.9"/>L N, 4 5 7, 2 2, 1 9<speed ratio="1.0"/>.'
    )


def test_amount_inside_a_soft_reply_stays_at_the_soft_speed():
    piece = DeliveryPiece(text="The balance is ₹1,24,500.", soft=True)
    assert render_cartesia(piece, "sonic-3.6") == SOFT + f"The balance is {AMOUNT_WORDS}."


def test_other_voices_get_numbers_only():
    piece = DeliveryPiece(text="I'm sorry. It is ₹1,24,500.", soft=True, sentence_break_at=10)
    assert render_plain(piece) == f"I'm sorry. It is {AMOUNT_WORDS}."


def test_older_cartesia_models_get_numbers_only():
    piece = DeliveryPiece(text="I'm sorry. It is ₹1,24,500.", soft=True, sentence_break_at=10)
    assert render_cartesia(piece, "sonic-2") == f"I'm sorry. It is {AMOUNT_WORDS}."


def test_empty_piece_renders_nothing():
    assert render_cartesia(DeliveryPiece(text="", soft=True), "sonic-3.6") == ""


def test_clamp():
    assert _clamp(0.3, 0.6, 1.5) == 0.6
    assert _clamp(2.0, 0.6, 1.5) == 1.5
    assert _clamp(0.9, 0.6, 1.5) == 0.9
