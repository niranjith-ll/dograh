"""Which key reaches a person on a hotel phone menu. No match must mean no press."""

import pytest

from api.services.pipecat.ivr_digit import choose_ivr_digit


@pytest.mark.parametrize(
    ("menu", "digit"),
    [
        (
            "Thank you for calling. To make a new reservation, please press 1. To cancel a "
            "reservation, please press 2. To modify an existing reservation or to speak to "
            "the front desk, please press 3.",
            "3",
        ),
        ("Please dial an extension now or dial 0 for assistance.", "0"),
        ("For the front desk, press 0. For reservations, press 1.", "0"),
        ("To reach reservations press two.", "2"),
        ("Pour la réception, composez le 0.", "0"),
        ("Press nine for guest services.", "9"),
    ],
)
def test_presses_the_key_that_reaches_a_person(menu, digit):
    assert choose_ivr_digit(menu) == digit


@pytest.mark.parametrize(
    "menu",
    [
        "",
        "Press 1 for sales, press 2 for billing.",
        "To make a new reservation press 1. To cancel press 2.",
        "Your call is important to us. Please stay on the line.",
    ],
)
def test_presses_nothing_when_no_person_is_offered(menu):
    assert choose_ivr_digit(menu) is None


@pytest.mark.asyncio
async def test_tone_is_loudened_once_to_a_usable_level():
    import numpy as np
    from pipecat.audio.dtmf import utils
    from pipecat.audio.dtmf.types import KeypadEntry

    from api.services.pipecat.ivr_digit import loudened_tone

    await loudened_tone("3", 8000)
    audio = await utils.load_dtmf_audio(KeypadEntry("3"), sample_rate=8000)
    peak = int(np.abs(np.frombuffer(audio, dtype=np.int16)).max())
    assert 19000 <= peak <= 21000
    await loudened_tone("3", 8000)
    again = await utils.load_dtmf_audio(KeypadEntry("3"), sample_rate=8000)
    assert again == audio
