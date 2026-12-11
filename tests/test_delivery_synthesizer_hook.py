"""Natural delivery reaches the voice: other voices get numbers only, Cartesia adds its tags."""

from bolna.synthesizer.cartesia_synthesizer import CartesiaSynthesizer
from bolna.synthesizer.deepgram_synthesizer import DeepgramSynthesizer


def _bare(cls, **attrs):
    synth = object.__new__(cls)  # no connection, no API key: only the rendering methods are used
    synth.__dict__.update(attrs)
    return synth


SOFT_META = {
    "delivery": {"text": "", "soft": True, "sentence_break_at": len("I'm so sorry.")},
}


def test_cartesia_renders_the_soft_reply():
    synth = _bare(CartesiaSynthesizer, model="sonic-3.6")
    sent = synth._render_delivery("I'm so sorry. No pressure.", SOFT_META)
    assert sent.startswith('<speed ratio="0.9"/><volume ratio="0.9"/>I\'m so sorry.')
    assert '<break time="200ms"/>' in sent


def test_other_voices_get_numbers_only():
    synth = _bare(DeepgramSynthesizer)  # Deepgram Aura: no inline tags, the default renderer
    assert synth._render_delivery("It is ₹1,24,500.", {"delivery": {"text": "", "soft": True}}) == (
        "It is one lakh twenty-four thousand five hundred rupees."
    )


def test_text_the_parser_never_saw_is_unchanged():
    synth = _bare(CartesiaSynthesizer, model="sonic-3.6")
    assert synth._render_delivery("Hello, I'm calling from Sunrise Finance.", {}) == (
        "Hello, I'm calling from Sunrise Finance."
    )


def test_shortened_text_drops_a_stale_sentence_break():
    synth = _bare(CartesiaSynthesizer, model="sonic-3.6")
    meta = {"delivery": {"text": "", "soft": True, "sentence_break_at": 50}}
    assert '<break time="200ms"/>' not in synth._render_delivery("Sorry.", meta)
