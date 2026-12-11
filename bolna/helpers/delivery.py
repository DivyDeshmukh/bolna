"""Natural delivery: how a reply should *sound* (soft delivery, amounts, IDs), kept apart from what it *says*.

Part 1, the number layer: rupee amounts become Indian words (lakh / crore) and IDs become short digit groups, so a
voice reads them the way a person would. History and the transcript keep the digits; only the text sent to the
voice is rewritten.
"""

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from bolna.constants import CARTESIA_VOLUME_MAX, CARTESIA_VOLUME_MIN, CARTESIA_VOLUME_MODELS

ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen"
).split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def _below_hundred(n):
    if n < 20:
        return ONES[n]
    tens, ones = divmod(n, 10)
    return TENS[tens] + (f"-{ONES[ones]}" if ones else "")


def _below_thousand(n):
    hundreds, rest = divmod(n, 100)
    parts = []
    if hundreds:
        parts.append(f"{ONES[hundreds]} hundred")
    if rest:
        parts.append(_below_hundred(rest))
    return " ".join(parts)


def indian_number_words(n):
    """124500 -> 'one lakh twenty-four thousand five hundred'. Indian grouping: crore 10^7, lakh 10^5."""
    if n == 0:
        return "zero"
    crore, n = divmod(n, 10**7)
    lakh, n = divmod(n, 10**5)
    thousand, n = divmod(n, 1000)
    parts = []
    if crore:
        parts.append(f"{indian_number_words(crore)} crore")  # recursive: 150 crore is "one hundred fifty crore"
    if lakh:
        parts.append(f"{_below_hundred(lakh)} lakh")
    if thousand:
        parts.append(f"{_below_hundred(thousand)} thousand")
    if n:
        parts.append(_below_thousand(n))
    return " ".join(parts)


# A rupee amount: ₹ / Rs / Rs. / INR, digits with optional commas, optional decimals, optional "lakh" / "crore".
AMOUNT = re.compile(
    r"(?:₹|\bRs\.?|\bINR)\s?(?P<num>\d[\d,]*(?:\.\d+)?)(?:\s?(?P<unit>lakhs?|crores?)\b)?",
    re.IGNORECASE,
)
UNIT_VALUE = {"lakh": 10**5, "crore": 10**7}


def amount_words(number_text, unit=None):
    """'1,24,500' -> 'one lakh twenty-four thousand five hundred rupees'; '1.24', 'lakh' -> exact 1,24,000."""
    try:
        value = Decimal(number_text.replace(",", ""))
    except InvalidOperation:
        return None
    if unit:
        value *= UNIT_VALUE[unit.lower().rstrip("s")]
    rupees = int(value)
    paise = int(((value - rupees) * 100).quantize(Decimal("1")))
    if paise == 100:  # rounding up, e.g. 9.999
        rupees, paise = rupees + 1, 0
    words = f"{indian_number_words(rupees)} {'rupee' if rupees == 1 else 'rupees'}"
    if paise:
        words += f" and {indian_number_words(paise)} paise"
    return words


# An ID: letters followed by at least five digits (LN4572219), or a ten-digit phone number.
ID = re.compile(r"\b(?:(?P<letters>[A-Z]{1,4})(?P<digits>\d{5,})|(?P<phone>\d{10}))\b")


def digit_groups(digits):
    """Short groups, never a lone digit: 7 -> 3+2+2, 8 -> 3+3+2, 10 (phone) -> 5+5."""
    n = len(digits)
    if n == 10:
        sizes = [5, 5]
    else:
        threes, rest = divmod(n, 3)
        sizes = [3] * threes
        if rest == 1:  # 3+1 would leave one digit alone; make it 2+2
            sizes[-1:] = [2, 2] if sizes else [1]
        elif rest == 2:
            sizes.append(2)
    groups, start = [], 0
    for size in sizes:
        groups.append(digits[start:start + size])
        start += size
    return groups


def id_words(letters, digits):
    """'LN', '4572219' -> 'L N, 4 5 7, 2 2, 1 9': each character spoken, commas between groups."""
    parts = [" ".join(letters)] if letters else []
    parts += [" ".join(group) for group in digit_groups(digits)]
    return ", ".join(parts)


def find_spans(text):
    """Amounts and IDs in text, as (start, end, spoken words), in order. Everything else is left alone."""
    spans = []
    for match in AMOUNT.finditer(text):
        number = match["num"].rstrip(",")  # "₹1,24,500, due" -- the last comma belongs to the sentence
        words = amount_words(number, match["unit"])
        if words:
            end = match.end() if match["unit"] else match.start("num") + len(number)
            spans.append((match.start(), end, words))
    for match in ID.finditer(text):
        if any(start <= match.start() < end for start, end, _ in spans):
            continue
        if match["phone"]:
            spans.append((match.start(), match.end(), id_words("", match["phone"])))
        else:
            spans.append((match.start(), match.end(), id_words(match["letters"], match["digits"])))
    return sorted(spans)


# ---------------------------------------------------------------------------------------------------------------
# Part 2, the streaming parser. The LLM writes a neutral cue, [soft], at the start of a reply that should be spoken
# softly. Replies arrive in pieces, and a cue or a number can be cut between two pieces ("[so" + "ft]",
# "₹1,24," + "500"). The parser strips the cue and holds back only such an unfinished tail, so no markup reaches
# history, the transcript or the voice, and text before the tail is never delayed.
# ---------------------------------------------------------------------------------------------------------------

# A complete cue: [soft], (soft) or *soft*, any case, spaces allowed inside.
CUE = re.compile(r"\s*[\[(*]\s*soft\s*[\])*]", re.IGNORECASE)
# The end of a piece that may still become a cue: "[", "[ so", "(sof", "*soft".
CUE_START = re.compile(r"[\[(*]\s*(?:s(?:o(?:f(?:t\s*)?)?)?)?$", re.IGNORECASE)
# The end of a piece that may still be part of an amount or an ID.
NUMBER_TAIL = re.compile(
    r"(?:(?:₹|\bRs\.?|\bINR)\s?)?\d[\d,.]*$"  # "₹1,24," "8,500." "45"
    r"|(?:₹|\bRs\.?|\bINR)\s?$",  # "₹" "Rs. " -- the amount is in the next piece
    re.IGNORECASE,
)
ID_TAIL = re.compile(r"\b[A-Z]{1,4}\d*$")  # "LN" "LN457" -- an ID may continue; upper case only
# The end of a sentence: . ? or ! not inside a number ("1.5"), followed by a space or the end of the text.
SENTENCE_END = re.compile(r"[.?!](?=\s|$)")


@dataclass
class DeliveryPiece:
    """What the parser releases for one LLM piece: clean text, plus how it should sound."""

    text: str
    soft: bool = False
    # Where the pause after the first sentence of a soft reply goes (an index in text). There is deliberately no
    # pause before the first word: the caller already waits through the turn gap, and the first word must arrive
    # no later than it does today.
    sentence_break_at: int | None = None


class DeliveryParser:
    def __init__(self, cut_space=False):
        """cut_space: pieces were cut at a space that was dropped (bolna's LLM wrappers: buffer.rsplit(" ", 1)).
        A held tail is then rejoined with that space, and released text has no space at its edges, because
        history (" " + data) and the synthesizers (with_cut_space) put the cut space back themselves."""
        self._cut_space = cut_space
        self._sequence_id = None
        self._reset()

    def _reset(self):
        self._held = ""
        self._soft = False
        self._released_any = False
        self._released_ends_in_space = False
        self._first_sentence_done = False
        self._break_next_piece = False

    def feed(self, text, sequence_id, is_last):
        """Take one LLM piece; return what may be released now (possibly empty text)."""
        if sequence_id != self._sequence_id:  # a new reply starts clean
            self._sequence_id = sequence_id
            self._reset()

        joiner = " " if (self._cut_space and self._held) else ""
        held, text = self._held, self._held + joiner + (text or "")
        self._held = ""

        # Only "[": a held "(" that turns out to be "(see below)" is real text and keeps its bracket.
        if held.startswith("[") and CUE_START.match(held) and not CUE.match(text) and not CUE_START.fullmatch(text):
            # A held "[sof" became "[sofa": not a cue after all. Keep the words, drop the bracket.
            text = text[1:]

        if CUE.search(text):
            self._soft = True
            text = CUE.sub("", text)
            if not self._released_any or self._released_ends_in_space:
                text = text.lstrip()  # "[soft] I'm sorry" -> "I'm sorry"; "due. " + " I" -> one space

        if is_last:
            cue_start = CUE_START.search(text)
            if cue_start:  # an unfinished cue at the very end is markup, never speech
                text = text[: cue_start.start()]
        else:
            text, self._held = self._split_tail(text)

        if self._cut_space:
            text = text.strip()
        return self._piece(text)

    def _split_tail(self, text):
        # Hold from the earliest point any check matches: in "LN457" the ID starts before the digits do.
        starts = [m.start() for p in (CUE_START, NUMBER_TAIL, ID_TAIL) if (m := p.search(text)) and m.start() < len(text)]
        if not starts:
            return text, ""
        cut = min(starts)
        return text[:cut], text[cut:]

    def _piece(self, text):
        piece = DeliveryPiece(text=text, soft=self._soft)
        if text and self._break_next_piece:
            # The first sentence ended exactly where the previous piece ended: the pause opens this piece, the
            # placement tested by ear (a break as the last thing in a Cartesia message was never tested).
            piece.sentence_break_at = 0
            self._break_next_piece = False
        end = None if self._first_sentence_done else SENTENCE_END.search(text)
        if end:
            self._first_sentence_done = True  # also when not soft: a cue later in the reply gets no "first" pause
            if self._soft:
                if end.end() < len(text.rstrip()):
                    piece.sentence_break_at = end.end()
                else:
                    self._break_next_piece = True
        if text:
            self._released_any = True
            # In cut_space mode a space always follows a released piece (the cut).
            self._released_ends_in_space = self._cut_space or text[-1].isspace()
        return piece


# ---------------------------------------------------------------------------------------------------------------
# Part 3, the renderers: what each voice receives. Values come from the step 7 listening tests (NOTES.md).
# ---------------------------------------------------------------------------------------------------------------

CARTESIA_SPEED_MIN, CARTESIA_SPEED_MAX = 0.6, 1.5  # Cartesia's documented range for <speed ratio>
SLOW = 0.9  # soft replies, amounts and IDs: one speed for every slowed span
SOFT_VOLUME = 0.9
NORMAL = 1.0  # an inline ratio overrides the configured speed (step 7, run 3), so 1.0 means normal pace
SENTENCE_PAUSE_MS = 200


def _clamp(value, low, high):
    return max(low, min(high, value))


def _speed(ratio):
    return f'<speed ratio="{_clamp(ratio, CARTESIA_SPEED_MIN, CARTESIA_SPEED_MAX):.1f}"/>'  # "1.0", as tested


def _volume(ratio):
    return f'<volume ratio="{_clamp(ratio, CARTESIA_VOLUME_MIN, CARTESIA_VOLUME_MAX):.1f}"/>'


def _break(ms):
    return f'<break time="{ms}ms"/>'


def _spoken(text, wrap=None):
    """Amounts and IDs replaced by their words; wrap(words) may add markup around each one."""
    out, last = [], 0
    for start, end, words in find_spans(text):
        out += [text[last:start], wrap(words) if wrap else words]
        last = end
    return "".join(out + [text[last:]])


def render_plain(piece):
    """Any voice without inline tags: numbers as words, nothing else. The cue was already stripped."""
    return _spoken(piece.text)


def render_cartesia(piece, model):
    """Cartesia sonic-3 family: pauses, soft speed and volume on every piece, slowed amount and ID spans."""
    if model not in CARTESIA_VOLUME_MODELS:  # older models: tags are not supported and could be read out
        return render_plain(piece)
    if not piece.text:
        return ""

    base = SLOW if piece.soft else NORMAL

    def slowed(words):
        if base == SLOW:  # already slow inside a soft reply: no extra tags
            return words
        return f"{_speed(SLOW)}{words}{_speed(base)}"

    text = piece.text
    if piece.sentence_break_at is not None:
        cut = piece.sentence_break_at
        body = _spoken(text[:cut], slowed) + _break(SENTENCE_PAUSE_MS) + _spoken(text[cut:], slowed)
    else:
        body = _spoken(text, slowed)

    # Soft tags open every piece (a tag on the first piece only drifts back, step 7 run 2). They add no silence,
    # so the first word starts when it does today.
    prefix = _speed(SLOW) + _volume(SOFT_VOLUME) if piece.soft else ""
    return prefix + body
