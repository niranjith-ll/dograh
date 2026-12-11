"""Pick the key that reaches a person from a phone menu's transcript.

Conservative on purpose: a digit is pressed only when the menu names a person-facing
destination next to it. No match means no press (the call is hung up as before), never
a guess. Bounded gaps, no nested quantifiers.
"""

import re

# Destinations that put a person on the line, best first.
_DESTINATIONS = (
    r"front desk|reception(?:ist)?|guest services?|guest relations|operator|"
    r"reservations?|a representative|an agent|a person|speak (?:to|with) (?:someone|the front)|"
    r"la r[eé]ception|r[eé]servations?|un agent|r[eé]ceptionniste"
)
_DIGIT = r"(?:zero|one|two|three|four|five|six|seven|eight|nine|oh|[0-9])"
_WORDS = {
    "zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
}
# "for the front desk, press 3" / "front desk, dial 3"
_DEST_THEN_DIGIT = re.compile(
    rf"\b(?:{_DESTINATIONS})\b[^.0-9]{{0,40}}?\b(?:press|dial|enter|appuyez(?: sur)?|composez)\s+(?:le\s+)?({_DIGIT})\b",
    re.IGNORECASE,
)
# "press 3 for the front desk" / "3 to speak with the front desk" / "dial 0 for the operator"
_DIGIT_THEN_DEST = re.compile(
    rf"\b(?:press|dial|enter|appuyez(?: sur)?|composez)?\s*(?:le\s+)?({_DIGIT})\s+(?:for|to|pour)\b[^.0-9]{{0,40}}?\b(?:{_DESTINATIONS})\b",
    re.IGNORECASE,
)
# A bare "dial an extension now or dial 0 for assistance"
_ZERO_ASSIST = re.compile(
    r"\b(?:dial|press)\s+(?:0|zero)\s+(?:for|to)\s+(?:assistance|help|the operator|an operator)\b",
    re.IGNORECASE,
)
_CANCEL_ONLY = re.compile(r"\bcancel\b|\bnew reservation\b|\bmake a reservation\b", re.IGNORECASE)


def _to_digit(token: str) -> str:
    token = token.lower()
    return _WORDS.get(token, token)


def choose_ivr_digit(transcript: str) -> str | None:
    """The key to press, or None when the menu names no way to reach a person."""
    text = " ".join((transcript or "").split())
    if not text:
        return None
    best: tuple[int, str] | None = None
    for pattern in (_DIGIT_THEN_DEST, _DEST_THEN_DIGIT):
        for m in pattern.finditer(text):
            # A booking menu also says "reservations": skip a match that is for a new
            # reservation or a cancellation unless it also names the front desk.
            span = text[max(0, m.start() - 20) : m.end() + 20]
            if _CANCEL_ONLY.search(span) and not re.search(
                r"front desk|reception|operator|guest services?", span, re.IGNORECASE
            ):
                continue
            # Front desk and operator beat reservations.
            rank = 0 if re.search(r"front desk|reception|operator|guest", m.group(0), re.IGNORECASE) else 1
            if best is None or rank < best[0]:
                best = (rank, _to_digit(m.group(1)))
    if best is not None:
        return best[1]
    if _ZERO_ASSIST.search(text):
        return "0"
    return None


_LOUDENED: set = set()
_TARGET_PEAK = 20000


async def loudened_tone(digit: str, sample_rate: int) -> None:
    """Raise the bundled keypad tone to a level a phone menu's detector hears.

    The stock tone peaks near 12% of full scale, which is marginal after the
    carrier's codec. The cache is shared by pipecat's keypad output, so this runs
    once per digit and sample rate.
    """
    import numpy as np
    from pipecat.audio.dtmf import utils
    from pipecat.audio.dtmf.types import KeypadEntry

    button = KeypadEntry(digit)
    key = (button, sample_rate)
    audio = await utils.load_dtmf_audio(button, sample_rate=sample_rate)
    if key in _LOUDENED:
        return
    samples = np.frombuffer(audio, dtype=np.int16).astype(np.float64)
    peak = float(np.abs(samples).max()) if samples.size else 0.0
    if peak > 0:
        louder = np.clip(samples * (_TARGET_PEAK / peak), -32768, 32767)
        getattr(utils, "__DTMF_AUDIO__")[key] = louder.astype(np.int16).tobytes()
    _LOUDENED.add(key)
