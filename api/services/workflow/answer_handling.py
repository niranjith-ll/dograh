"""Engine actions for the answer supervisor; no pipeline policy in Pipecat."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from loguru import logger
from pipecat.audio.dtmf.types import KeypadEntry
from pipecat.frames.frames import (
    OutputDTMFUrgentFrame,
    OutputTransportMessageUrgentFrame,
    TTSSpeakFrame,
)

from api.enums import AnswerAction
from api.schemas.answer_supervisor import AnswerMessage
from api.services.pipecat.audio_playback import play_audio
from api.services.pipecat.ivr_digit import loudened_tone

if TYPE_CHECKING:
    from api.services.workflow.pipecat_engine import PipecatEngine

ANSWER_TERMINAL_REASONS = (
    "machine_timeout",
    "voicemail_no_message",
    "ivr_detected",
    "screening_timeout",
    "screening_limit",
    "screening_message_missing",
    "answer_message_failed",
)


async def _speak(engine: "PipecatEngine", message: AnswerMessage) -> bool:
    """Use the existing org-scoped recording fetcher and transport playback tracker."""
    if not message.configured:
        return False
    engine._queued_speech_mute_state = "waiting"
    engine.arm_speech_playback()
    try:
        if message.recording_pk or message.recording_id:
            if not engine._fetch_recording_audio or engine._transport_output is None:
                return False
            async with asyncio.timeout(10):
                recording = await engine._fetch_recording_audio(
                    **(
                        {"recording_pk": message.recording_pk}
                        if message.recording_pk
                        else {"recording_id": message.recording_id}
                    )
                )
            if recording is None:
                return False
            await play_audio(
                recording.audio,
                sample_rate=(
                    engine._audio_config.pipeline_sample_rate
                    if engine._audio_config
                    else 16000
                ),
                queue_frame=engine._transport_output.queue_frame,
                transcript=recording.transcript,
                persist_to_logs=True,
            )
        else:
            await engine.call_worker.queue_frame(
                TTSSpeakFrame(engine._format_prompt(message.text))
            )
        return await engine.wait_for_speech_playback()
    except Exception:
        logger.warning("Answer message could not be played")
        return False
    finally:
        engine._queued_speech_mute_state = "idle"


def _twilio_stream_sid(output) -> str | None:
    serializer = getattr(getattr(output, "_params", None), "serializer", None)
    return getattr(serializer, "_stream_sid", None)


async def _press_digit(engine: "PipecatEngine", digit: str) -> bool:
    """Send one key down the call. Digits only; nothing else is ever sent.

    Twilio ignores keypad tones sent as audio (in-band), so on a Twilio stream the
    key goes as Twilio's own dtmf message, which Twilio plays into the call and
    orders with the audio. Other transports get the bundled tone.
    """
    output = engine._transport_output
    if output is None:
        return False
    try:
        stream_sid = _twilio_stream_sid(output)
        if stream_sid:
            await output.queue_frame(
                OutputTransportMessageUrgentFrame(
                    message={
                        "event": "dtmf",
                        "streamSid": stream_sid,
                        "dtmf": {"digits": digit},
                    }
                )
            )
            return True
        await loudened_tone(digit, getattr(output, "_sample_rate", None) or 8000)
        await output.queue_frame(OutputDTMFUrgentFrame(button=KeypadEntry(digit)))
    except Exception as error:
        logger.warning("Keypad press failed ({})", type(error).__name__)
        return False
    return True


async def _handle_answer(engine: "PipecatEngine", supervisor, update_idle_timeout):
    rearms = 0
    presses = 0
    last_digit = None
    # Also guarded in UserIdleHandler, covering an already-dispatched idle event.
    await update_idle_timeout(0)
    while not engine.is_call_disposed():
        verdict = await supervisor.wait_for_verdict()
        if verdict.action == AnswerAction.CANCELLED:
            return
        supervisor.commit()
        engine._gathered_context.setdefault("answer_supervisor", []).append(
            {
                "action": verdict.action.value,
                "reason": verdict.reason,
                "subtype": verdict.subtype.value if verdict.subtype else None,
                "screening_rearms": rearms,
            }
        )
        if verdict.action == AnswerAction.RELEASE:
            engine._queued_speech_mute_state = "waiting"
            engine.arm_speech_playback()
            try:
                async with asyncio.timeout(45):
                    opening = await engine.queue_node_opening(
                        node_id=engine.active_agent.workflow.start_node_id,
                        previous_node_id=None,
                        generate_if_no_greeting=True,
                    )
                    if opening != "none":
                        await engine.wait_for_speech_playback()
            except TimeoutError:
                logger.warning("Supervised opening timed out; releasing the workflow")
            except Exception as error:
                logger.warning(
                    "Supervised opening failed ({}); releasing the workflow",
                    type(error).__name__,
                )
            finally:
                engine._queued_speech_mute_state = "idle"
            supervisor.release()
            await update_idle_timeout(None)
            return
        if verdict.action == AnswerAction.PRESS_DIGIT:
            # The same key again means the menu did not react to it: stop rather
            # than talk into a menu.
            repeated = verdict.digit is not None and verdict.digit == last_digit
            if (
                verdict.digit is not None
                and not repeated
                and presses < supervisor.config.ivr_max_presses
            ):
                last_digit = verdict.digit
                presses += 1
                # Only the digit is recorded, never the menu text.
                engine._gathered_context.setdefault("ivr_navigation", []).append(
                    {"press": presses, "digit": verdict.digit}
                )
                if await _press_digit(engine, verdict.digit):
                    # Wait for the next prompt or a person. A person's reply
                    # releases the call; another menu presses again.
                    supervisor.begin_screening_wait()
                    continue
            reason = "ivr_detected"
        elif verdict.action == AnswerAction.SCREEN_THEN_REARM:
            if rearms >= supervisor.config.max_screening_rearms:
                reason = "screening_limit"
            elif not supervisor.config.screening_message.configured:
                reason = "screening_message_missing"
            elif await _speak(engine, supervisor.config.screening_message):
                rearms += 1
                supervisor.begin_screening_wait()
                continue
            else:
                reason = "answer_message_failed"
        elif verdict.action == AnswerAction.LEAVE_MESSAGE:
            played = await _speak(engine, supervisor.config.voicemail_message)
            reason = "voicemail_detected" if played else "answer_message_failed"
        else:
            reason = {
                "voicemail": "voicemail_detected",
                "no_message": "voicemail_no_message",
                "ivr": "ivr_detected",
            }.get(verdict.reason, verdict.reason)
        engine.set_call_disposition(reason)
        await engine.end_call_with_reason(reason, abort_immediately=True)
        return


async def handle_answer(
    engine: "PipecatEngine",
    supervisor,
    *,
    update_idle_timeout: Callable[[float | None], Awaitable[None]],
):
    """Cancel pending inference/playback as soon as the pipeline ends."""
    actions = asyncio.create_task(
        _handle_answer(engine, supervisor, update_idle_timeout)
    )
    disconnected = asyncio.create_task(supervisor.wait_closed())
    try:
        done, _ = await asyncio.wait(
            (actions, disconnected), return_when=asyncio.FIRST_COMPLETED
        )
        if actions in done:
            await actions
    finally:
        for task in (actions, disconnected):
            task.cancel()
        await asyncio.gather(actions, disconnected, return_exceptions=True)
        engine._queued_speech_mute_state = "idle"
