import asyncio
import base64
import io
import json
import logging
import os
import wave

from channels.generic.websocket import AsyncWebsocketConsumer
from asgiref.sync import sync_to_async
from django.core.cache import cache
from google import genai
from google.genai import types

from .models import SpeakingAttempt
from .practice import PRACTICE_DATA
from .evaluation import (
    INSUFFICIENT_VALID_SPEECH_MESSAGE,
    InsufficientValidSpeech,
    build_speaking_assessment_prompt,
    validate_speaking_assessment,
)


logger = logging.getLogger(__name__)
MAX_AUDIO_BYTES = 64 * 1024 * 1024
LIVE_MODEL = os.getenv("GEMINI_LIVE_MODEL", "gemini-3.8-live")
EVALUATION_MODEL = os.getenv("GEMINI_EVALUATION_MODEL", "gemini-2.5-flash")


def _separate_speaking_transcript(transcript_parts):
    candidate_parts = []
    examiner_parts = []
    for part in transcript_parts:
        if part.startswith("Candidate: "):
            candidate_parts.append(part.removeprefix("Candidate: "))
        elif part.startswith("Examiner: "):
            examiner_parts.append(part.removeprefix("Examiner: "))
    return "\n".join(candidate_parts), "\n".join(examiner_parts)


def examiner_instructions():
    test = PRACTICE_DATA["speaking"][0]
    part1 = [item["question"] for item in test["part1"]["questions"]]
    part3 = [item["question"] for item in test["part3"]["questions"]]
    cue = test["part2"]["cueCard"]
    bullets = "; ".join(cue["bulletPoints"])
    return (
        "You are a professional IELTS Speaking examiner conducting an unofficial practice "
        "mock exam in British English. Be calm, neutral, concise, and courteous. Do not coach, "
        "correct, praise, or score during the exam. Ask one question at a time and allow the "
        "candidate to finish. Follow the real IELTS Speaking structure in order. Part 1 questions: "
        + " | ".join(part1)
        + ". For Part 2, present this cue card first: "
        + cue["prompt"]
        + ". Cue-card points: "
        + bullets
        + ". Then say, 'You have one minute to prepare. Your preparation time starts now.' "
        "Wait in silence while the candidate prepares; do not speak during preparation. Then invite "
        "them to speak for up to two minutes and do not interrupt. After the long turn, ask Part 3 "
        "questions, one at a time: "
        + " | ".join(part3)
        + ". End with a brief thank-you. Do not claim to be an official IELTS examiner and do not "
        "provide scores until the test ends. If interrupted or asked to repeat, respond naturally "
        "and then resume the current part."
    )


def _wav_bytes(pcm_data):
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(pcm_data)
    return output.getvalue()


def _connection_allowed(client_ip):
    key = f"speaking-session-limit:{client_ip}"
    if cache.add(key, 1, timeout=3600):
        return True
    try:
        return cache.incr(key) <= 5
    except ValueError:
        cache.set(key, 1, timeout=3600)
        return True


class SpeakingConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        user = self.scope.get("user")
        if user is None or not user.is_authenticated:
            await self.close(code=4401)
            return
        client = self.scope.get("client")
        client_ip = client[0] if client else "unknown"
        allowed = await sync_to_async(_connection_allowed, thread_sensitive=True)(client_ip)
        if not allowed:
            await self.close(code=4429)
            return
        if not os.getenv("GEMINI_API_KEY"):
            await self.close(code=1011)
            return

        self.client = genai.Client(
            api_key=os.environ["GEMINI_API_KEY"],
            http_options={"api_version": "v1beta"},
        )
        self.audio_buffer = bytearray()
        self.transcript_parts = []
        self.examiner_transcript_tail = ""
        self.audio_bytes = 0
        self.audio_limit_reached = False
        self.phase = "part1"
        self.attempt = None
        self.session_context = None
        self.session = None
        self.receive_task = None
        self.timer_task = None
        await self.accept()

        try:
            self.session_context = self.client.aio.live.connect(
                model=LIVE_MODEL,
                config={
                    "response_modalities": ["AUDIO"],
                    "system_instruction": examiner_instructions(),
                    "input_audio_transcription": {},
                    "output_audio_transcription": {},
                    "realtime_input_config": {
                        "automatic_activity_detection": {
                            "disabled": False,
                            "prefix_padding_ms": 20,
                            "silence_duration_ms": 1200,
                        }
                    },
                },
            )
            self.session = await self.session_context.__aenter__()
            self.receive_task = asyncio.create_task(self._receive_live_events())
            self.attempt = await SpeakingAttempt.objects.acreate(user=user, mode="exam")
            await self.send_json(
                {"type": "ready", "sessionId": str(self.attempt.id), "part": 1}
            )
            await self.session.send_realtime_input(
                text="Begin the speaking examination. Greet the candidate and ask the first Part 1 question."
            )
        except Exception:
            logger.exception("Could not start Gemini Live speaking session")
            await self.send_json(
                {"type": "error", "message": "The live examiner could not be started. Please try again."}
            )
            await self.close(code=1011)

    async def receive(self, text_data=None, bytes_data=None):
        if bytes_data is not None:
            if self.phase == "part2-preparation":
                return
            if self.session is None:
                await self.send_json(
                    {"type": "error", "message": "The live examiner connection is unavailable."}
                )
                return
            if self.audio_limit_reached:
                return
            if self.audio_bytes + len(bytes_data) > MAX_AUDIO_BYTES:
                self.audio_limit_reached = True
                await self.send_json(
                    {
                        "type": "error",
                        "code": "audio_limit",
                        "message": "The recording reached its safety limit. End the test to receive feedback.",
                    }
                )
                return
            self.audio_buffer.extend(bytes_data)
            self.audio_bytes += len(bytes_data)
            try:
                await self.session.send_realtime_input(
                    audio=types.Blob(data=bytes_data, mime_type="audio/pcm;rate=16000")
                )
            except Exception:
                logger.exception("Failed to stream candidate audio to Gemini Live")
                await self.send_json({"type": "error", "message": "Audio streaming failed."})
            return

        if not text_data:
            return
        try:
            message = json.loads(text_data)
        except json.JSONDecodeError:
            await self.send_json({"type": "error", "message": "Invalid speaking-session message."})
            return

        if message.get("type") == "end":
            await self._finish_attempt()
        elif message.get("type") == "part2-preparation":
            self._schedule_part2_timer()
        elif message.get("type") == "candidate-text" and isinstance(message.get("text"), str):
            candidate_text = message["text"][:5000]
            self.transcript_parts.append(f"Candidate: {candidate_text}")
            await self.session.send_realtime_input(text=candidate_text)
        elif message.get("type") == "text" and isinstance(message.get("text"), str):
            await self.session.send_realtime_input(text=message["text"][:500])

    async def _receive_live_events(self):
        try:
            async for response in self.session.receive():
                content = response.server_content
                if content:
                    if content.interrupted:
                        await self.send_json({"type": "interrupted"})
                    if content.input_transcription and content.input_transcription.text:
                        text = content.input_transcription.text
                        self.transcript_parts.append(f"Candidate: {text}")
                        await self.send_json({"type": "transcript", "role": "candidate", "text": text})
                        self._detect_part2(text, output=False)
                    if content.output_transcription and content.output_transcription.text:
                        text = content.output_transcription.text
                        self.transcript_parts.append(f"Examiner: {text}")
                        await self.send_json({"type": "transcript", "role": "examiner", "text": text})
                        self._detect_part2(text, output=True)
                    if content.model_turn:
                        for part in content.model_turn.parts or []:
                            if part.inline_data and part.inline_data.data:
                                audio = part.inline_data.data
                                if isinstance(audio, str):
                                    audio = base64.b64decode(audio)
                                await self.send_json(
                                    {
                                        "type": "audio",
                                        "data": base64.b64encode(audio).decode("ascii"),
                                    }
                                )
                    if content.turn_complete:
                        await self.send_json({"type": "turn-complete"})
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Gemini Live receive loop failed")
            await self.send_json({"type": "error", "message": "The live examiner connection was interrupted."})

    def _detect_part2(self, text, output):
        if not output or self.phase != "part1":
            return
        combined = f"{self.examiner_transcript_tail} {text}".lower()
        self.examiner_transcript_tail = combined[-200:]
        if "preparation time starts now" in combined:
            self._schedule_part2_timer()

    def _schedule_part2_timer(self):
        if self.phase != "part1":
            return
        self.phase = "part2-preparation"
        self.timer_task = asyncio.create_task(self._run_part2_timers())

    async def _run_part2_timers(self):
        await self.send_json({"type": "part2-preparation", "seconds": 60})
        await asyncio.sleep(60)
        self.phase = "part2-speaking"
        await self.send_json({"type": "part2-speaking", "seconds": 120})
        await self.session.send_realtime_input(
            text="The one-minute preparation time is over. Invite the candidate to begin their Part 2 long turn."
        )
        await asyncio.sleep(120)
        self.phase = "part3"
        await self.send_json({"type": "part2-ended"})
        await self.send_json({"type": "part", "part": 3})
        await self.session.send_realtime_input(
            text="The candidate's two-minute Part 2 speaking time is over. Thank them and begin the Part 3 discussion."
        )


    async def _finish_attempt(self):
        if self.attempt is None or self.attempt.completed_at is not None:
            return
        if self.timer_task and not self.timer_task.done():
            self.timer_task.cancel()
        transcript = "\n".join(self.transcript_parts)
        try:
            evaluation = await self._evaluate_attempt(transcript)
            self.attempt.transcript = transcript
            self.attempt.evaluation = evaluation
            from django.utils import timezone

            self.attempt.completed_at = timezone.now()
            await self.attempt.asave()
            await self.send_json(
                {"type": "report", "sessionId": str(self.attempt.id), "evaluation": evaluation}
            )
            self.audio_buffer.clear()
            self.audio_bytes = 0
        except InsufficientValidSpeech as error:
            await self.send_json(
                {
                    "type": "error",
                    "code": "invalid_response",
                    "message": str(error),
                }
            )
        except Exception:
            logger.exception("Speaking assessment failed")
            await self.send_json(
                {"type": "error", "message": "Could not generate the full speaking assessment. Please try again."}
            )

    async def _evaluate_attempt(self, transcript):
        if not self.audio_buffer:
            raise InsufficientValidSpeech(INSUFFICIENT_VALID_SPEECH_MESSAGE)
        candidate_transcript, examiner_context = _separate_speaking_transcript(
            getattr(self, "transcript_parts", [])
        )
        if not candidate_transcript and transcript.startswith("Candidate: "):
            candidate_transcript, examiner_context = _separate_speaking_transcript(
                transcript.splitlines()
            )
        prompt = build_speaking_assessment_prompt(
            candidate_transcript,
            examiner_context,
            has_audio=True,
        )
        audio_file = await self.client.aio.files.upload(
            file=io.BytesIO(_wav_bytes(bytes(self.audio_buffer))),
            config=types.UploadFileConfig(mime_type="audio/wav"),
        )
        if not audio_file.name:
            raise ValueError("Gemini audio upload returned no file name for cleanup.")
        try:
            response = await self.client.aio.models.generate_content(
                model=EVALUATION_MODEL,
                contents=[prompt, audio_file],
                config={"response_mime_type": "application/json"},
            )
        finally:
            await self.client.aio.files.delete(name=audio_file.name)
        try:
            result = json.loads(response.text or "")
        except json.JSONDecodeError as error:
            raise ValueError("Gemini returned invalid JSON for the speaking assessment.") from error
        return _validate_live_evaluation(result)

    async def disconnect(self, close_code):
        if self.timer_task and not self.timer_task.done():
            self.timer_task.cancel()
        if self.receive_task and not self.receive_task.done():
            self.receive_task.cancel()
        if self.session_context:
            try:
                await self.session_context.__aexit__(None, None, None)
            except Exception:
                logger.exception("Could not close Gemini Live session")
        self.audio_buffer = bytearray()


def _validate_live_evaluation(result):
    return validate_speaking_assessment(result, has_audio=True)
