import calendar
import json
import os
import re
from datetime import datetime, timedelta, timezone as datetime_timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import parse_qs, urlparse

from asgiref.sync import async_to_sync
from channels.testing import WebsocketCommunicator
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core import mail
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.test.utils import override_settings
from django.utils import timezone

from ielts_project.asgi import application

from .consumers import (
    MAX_AUDIO_BYTES,
    SpeakingConsumer,
    _separate_speaking_transcript,
    _validate_live_evaluation,
    examiner_instructions,
)
from .evaluation import (
    INSUFFICIENT_VALID_SPEECH_MESSAGE,
    InsufficientValidSpeech,
    evaluate_speaking_with_gemini,
    validate_speaking_response,
)
from .entitlements import has_active_premium
from .models import (
    AIUsageEvent,
    PaymentRecord,
    PremiumSubscription,
    SpeakingAttempt,
    StripeWebhookEvent,
)
from .practice import PRACTICE_DATA


User = get_user_model()


def _guided_assessment(score=6.5):
    return {
        "overallBand": score,
        "coachSummary": "A clear response with room to develop.",
        "criteria": {
            "fluencyCoherence": {"score": score, "label": "Fluency & Coherence", "feedback": "Develop the answer."},
            "lexicalResource": {"score": score, "label": "Lexical Resource", "feedback": "Use precise words."},
            "grammaticalRange": {"score": score, "label": "Grammar", "feedback": "Show more range."},
            "pronunciation": {"score": None, "label": "Pronunciation", "feedback": "Not assessed from text."},
        },
        "metrics": {"wordCount": 8, "estimatedWpm": None, "fillersDetected": 0},
        "strengths": ["A relevant response"],
        "improvements": ["Develop the answer"],
    }


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class PublicApiTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_existing_frontend_and_practice_api_are_served(self):
        page = self.client.get("/")
        data = self.client.get("/api/practice/data")

        self.assertEqual(page.status_code, 200)
        page_body = b"".join(page.streaming_content)
        self.assertIn(b"IELTS Speaking Practice", page_body)
        self.assertEqual(data.status_code, 200)
        self.assertEqual(data.json()["speaking"][0]["id"], "sp-test-1")

    def test_speaking_evaluation_keeps_four_criterion_response_shape(self):
        with patch(
            "ielts_app.views.evaluate_speaking_with_gemini",
            return_value=_guided_assessment(),
        ):
            response = self.client.post(
                "/api/ai/evaluate-speaking",
                data=json.dumps({
                    "transcript": "I enjoy living in my hometown because it is peaceful and friendly.",
                    "testId": "sp-test-1",
                    "durationSeconds": 20,
                }),
                content_type="application/json",
            )

        self.assertEqual(response.status_code, 200)
        evaluation = response.json()["evaluation"]
        self.assertEqual(
            set(evaluation["criteria"]),
            {"fluencyCoherence", "lexicalResource", "grammaticalRange", "pronunciation"},
        )
        self.assertIsNone(evaluation["criteria"]["pronunciation"]["score"])

    def test_speaking_evaluation_sends_question_answer_context_to_assessor(self):
        question = "What do you like about your hometown?"
        answer = "I like its parks because they are quiet."
        with patch(
            "ielts_app.views.evaluate_speaking_with_gemini",
            return_value=_guided_assessment(4.0),
        ) as assess:
            response = self.client.post(
                "/api/ai/evaluate-speaking",
                data=json.dumps({
                    "transcript": answer,
                    "responses": [{"question": question, "answer": answer}],
                }),
                content_type="application/json",
            )

        self.assertEqual(response.status_code, 200)
        assess.assert_called_once_with(
            answer,
            f"Question: {question}\nCandidate answer: {answer}",
            None,
        )

    def test_speaking_evaluation_rejects_invalid_text_without_a_band(self):
        for transcript in ("", "!!! ??? @#$", "asdf qwer zxcv uiop hjkl", "hello " * 8):
            with self.subTest(transcript=transcript):
                response = self.client.post(
                    "/api/ai/evaluate-speaking",
                    data=json.dumps({"transcript": transcript}),
                    content_type="application/json",
                )
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.json(), {"error": INSUFFICIENT_VALID_SPEECH_MESSAGE})

    def test_guided_turn_rejects_keyboard_mash_without_a_band(self):
        response = self.client.post(
            "/api/ai/chat-examiner",
            data=json.dumps({
                "userResponse": "asdf qwer zxcv uiop hjkl",
                "currentQuestion": "What do you like about your hometown?",
            }),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json(), {"error": INSUFFICIENT_VALID_SPEECH_MESSAGE})

    def test_short_meaningful_answer_can_receive_a_legitimate_low_score(self):
        model_assessment = _guided_assessment(4.0)
        model_assessment["assessmentStatus"] = "valid"
        model_assessment["overallBand"] = 8.5
        fake_client = SimpleNamespace(
            models=SimpleNamespace(
                generate_content=Mock(return_value=SimpleNamespace(text=json.dumps(model_assessment)))
            )
        )

        result = evaluate_speaking_with_gemini(
            "Yes.",
            "Question: Do you enjoy your hometown?",
            client=fake_client,
        )

        self.assertEqual(result["overallBand"], 4.0)
        self.assertEqual(result["criteria"]["pronunciation"]["score"], None)

    def test_irrelevant_response_status_prevents_a_normal_band(self):
        model_assessment = _guided_assessment()
        model_assessment["assessmentStatus"] = "insufficient"
        model_assessment["assessmentReason"] = "The answer is unrelated."
        model_assessment["overallBand"] = 6.5
        fake_client = SimpleNamespace(
            models=SimpleNamespace(
                generate_content=Mock(return_value=SimpleNamespace(text=json.dumps(model_assessment)))
            )
        )

        with self.assertRaisesRegex(InsufficientValidSpeech, INSUFFICIENT_VALID_SPEECH_MESSAGE):
            evaluate_speaking_with_gemini(
                "The solar system contains eight planets.",
                "Question: What is your hometown like?",
                client=fake_client,
            )

    def test_random_nonwords_are_rejected_by_assessability_status(self):
        model_assessment = _guided_assessment()
        model_assessment["assessmentStatus"] = "insufficient"
        model_assessment["assessmentReason"] = "The words are not intelligible."
        fake_client = SimpleNamespace(
            models=SimpleNamespace(
                generate_content=Mock(return_value=SimpleNamespace(text=json.dumps(model_assessment)))
            )
        )

        with self.assertRaisesRegex(InsufficientValidSpeech, INSUFFICIENT_VALID_SPEECH_MESSAGE):
            evaluate_speaking_with_gemini(
                "blorpt flarn drindle zorp blorp",
                "Question: What do you like about your hometown?",
                client=fake_client,
            )

    def test_malformed_model_assessment_does_not_fall_back_to_a_score(self):
        fake_client = SimpleNamespace(
            models=SimpleNamespace(
                generate_content=Mock(return_value=SimpleNamespace(text='{"overallBand":6.5}'))
            )
        )

        with self.assertRaises(ValueError):
            evaluate_speaking_with_gemini(
                "I like my town because it is small.",
                "Question: What is your hometown like?",
                client=fake_client,
            )

    def test_provider_failure_returns_error_without_evaluation(self):
        with (
            patch(
                "ielts_app.views.evaluate_speaking_with_gemini",
                side_effect=RuntimeError("provider unavailable"),
            ),
            self.assertLogs("ielts_app.views", level="ERROR"),
        ):
            response = self.client.post(
                "/api/ai/evaluate-speaking",
                data=json.dumps({"transcript": "I enjoy my hometown because it is peaceful."}),
                content_type="application/json",
            )

        self.assertEqual(response.status_code, 502)
        self.assertNotIn("evaluation", response.json())

    def test_speaking_input_gate_rejects_empty_punctuation_keyboard_mash_and_repetition(self):
        invalid_responses = (
            "",
            " \t ",
            "!!! ??? @#$",
            "asdf qwer zxcv uiop hjkl",
            "aaaaaaaaaaaa",
            "hello hello hello hello hello",
        )

        for response in invalid_responses:
            with self.subTest(response=response):
                with self.assertRaisesRegex(InsufficientValidSpeech, INSUFFICIENT_VALID_SPEECH_MESSAGE):
                    validate_speaking_response(response)

    def test_speaking_input_gate_does_not_reject_short_or_weak_meaningful_answers(self):
        self.assertEqual(validate_speaking_response("Yes, I do."), ["yes", "i", "do"])
        self.assertGreater(
            len(validate_speaking_response("I like my town because it is small and quiet.")),
            5,
        )

    def test_mock_exam_report_requires_audio_assessment_criteria(self):
        valid = {
            "assessmentStatus": "valid",
            "overallBand": 6.5,
            "coachSummary": "A clear response with room to develop.",
            "criteria": {
                name: {"score": 6.5, "label": name, "feedback": "Specific audio-based feedback."}
                for name in ("fluencyCoherence", "lexicalResource", "grammaticalRange", "pronunciation")
            },
            "metrics": {"wordCount": 100, "estimatedWpm": 120, "fillersDetected": 2},
            "strengths": ["Clear ideas"],
            "improvements": ["Develop examples"],
        }

        _validate_live_evaluation(valid)
        del valid["criteria"]["pronunciation"]
        with self.assertRaises(ValueError):
            _validate_live_evaluation(valid)

    def test_live_evaluation_rejects_insufficient_status_even_with_band_scores(self):
        invalid = {
            "assessmentStatus": "insufficient",
            "overallBand": 6.5,
            "criteria": {
                name: {"score": 6.5, "label": name, "feedback": "Generic feedback."}
                for name in ("fluencyCoherence", "lexicalResource", "grammaticalRange", "pronunciation")
            },
        }

        with self.assertRaisesRegex(InsufficientValidSpeech, INSUFFICIENT_VALID_SPEECH_MESSAGE):
            _validate_live_evaluation(invalid)

    def test_live_assessment_transcript_separates_candidate_from_examiner(self):
        candidate, questions = _separate_speaking_transcript(
            [
                "Examiner: What do you enjoy about your hometown?",
                "Candidate: I enjoy the parks because they are quiet.",
                "Examiner: Do you visit them often?",
                "Candidate: Yes, I do.",
            ]
        )

        self.assertEqual(candidate, "I enjoy the parks because they are quiet.\nYes, I do.")
        self.assertIn("What do you enjoy about your hometown?", questions)
        self.assertNotIn("Candidate:", questions)

    def test_live_finish_does_not_save_or_report_an_invalid_attempt(self):
        attempt = SimpleNamespace(completed_at=None, asave=AsyncMock())
        consumer = object.__new__(SpeakingConsumer)
        consumer.attempt = attempt
        consumer.timer_task = None
        consumer.transcript_parts = ["Candidate: asdf qwer zxcv"]
        consumer.send_json = AsyncMock()
        consumer._evaluate_attempt = AsyncMock(
            side_effect=InsufficientValidSpeech(INSUFFICIENT_VALID_SPEECH_MESSAGE)
        )

        async_to_sync(consumer._finish_attempt)()

        attempt.asave.assert_not_awaited()
        consumer.send_json.assert_awaited_once_with(
            {
                "type": "error",
                "code": "invalid_response",
                "message": INSUFFICIENT_VALID_SPEECH_MESSAGE,
            }
        )

    def test_part_two_trigger_matches_across_output_transcription_chunks(self):
        consumer = object.__new__(SpeakingConsumer)
        consumer.phase = "part1"
        consumer.examiner_transcript_tail = ""

        with patch.object(SpeakingConsumer, "_schedule_part2_timer", autospec=True) as schedule_timer:
            consumer._detect_part2("Here is your cue card. You have one minute to prepare.", output=True)
            schedule_timer.assert_not_called()
            consumer._detect_part2("Your preparation time", output=True)
            consumer._detect_part2("starts now.", output=True)

        schedule_timer.assert_called_once_with(consumer)

    def test_part_two_examiner_prompt_states_duration_and_start_phrase(self):
        instructions = examiner_instructions()

        self.assertIn("You have one minute to prepare.", instructions)
        self.assertIn("Your preparation time starts now.", instructions)

    def test_live_interruption_event_is_forwarded_to_browser(self):
        class FakeSession:
            async def receive(self):
                yield SimpleNamespace(
                    server_content=SimpleNamespace(
                        interrupted=True,
                        input_transcription=None,
                        output_transcription=None,
                        model_turn=None,
                        turn_complete=False,
                    )
                )

        consumer = object.__new__(SpeakingConsumer)
        consumer.session = FakeSession()
        consumer.transcript_parts = []
        consumer.send_json = AsyncMock()

        async_to_sync(consumer._receive_live_events)()

        consumer.send_json.assert_awaited_once_with({"type": "interrupted"})

    def test_live_connection_enables_vad_with_longer_pause_window(self):
        class FakeSession:
            async def send_realtime_input(self, **kwargs):
                return None

            async def receive(self):
                if False:
                    yield None

        class FakeContext:
            async def __aenter__(self):
                return FakeSession()

            async def __aexit__(self, *args):
                return None

        live_connect = Mock(return_value=FakeContext())
        consumer = object.__new__(SpeakingConsumer)
        consumer.scope = {
            "user": SimpleNamespace(is_authenticated=True),
            "client": ("192.0.2.1", 1234),
        }
        consumer.accept = AsyncMock()
        consumer.close = AsyncMock()
        consumer.send_json = AsyncMock()
        fake_client = SimpleNamespace(aio=SimpleNamespace(live=SimpleNamespace(connect=live_connect)))

        with (
            patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
            patch("ielts_app.consumers.genai.Client", return_value=fake_client),
            patch("ielts_app.consumers._connection_allowed", return_value=True),
            patch(
                "ielts_app.consumers.SpeakingAttempt.objects.acreate",
                new_callable=AsyncMock,
                return_value=SimpleNamespace(id="attempt-1"),
            ),
        ):
            async_to_sync(consumer.connect)()

        config = live_connect.call_args.kwargs["config"]
        activity_detection = config["realtime_input_config"]["automatic_activity_detection"]
        self.assertFalse(activity_detection["disabled"])
        self.assertEqual(activity_detection["silence_duration_ms"], 1200)

    def test_live_evaluation_uploads_wav_and_deletes_temporary_file(self):
        evaluation = {
            "assessmentStatus": "valid",
            "overallBand": 6.5,
            "coachSummary": "A clear response.",
            "criteria": {
                name: {"score": 6.5, "label": name, "feedback": "Specific feedback."}
                for name in ("fluencyCoherence", "lexicalResource", "grammaticalRange", "pronunciation")
            },
            "metrics": {"wordCount": 10, "estimatedWpm": 120, "fillersDetected": 0},
            "strengths": ["Clear ideas"],
            "improvements": ["Add detail"],
        }
        uploaded_file = SimpleNamespace(name="files/speaking-audio")
        upload = AsyncMock(return_value=uploaded_file)
        delete = AsyncMock()
        generate_content = AsyncMock(return_value=SimpleNamespace(text=json.dumps(evaluation)))
        consumer = object.__new__(SpeakingConsumer)
        consumer.audio_buffer = bytearray(b"\x00\x00" * 160)
        consumer.client = SimpleNamespace(
            aio=SimpleNamespace(
                files=SimpleNamespace(upload=upload, delete=delete),
                models=SimpleNamespace(generate_content=generate_content),
            )
        )

        result = async_to_sync(consumer._evaluate_attempt)("Candidate: A short spoken answer.")

        upload_args = upload.await_args.kwargs
        self.assertEqual(upload_args["config"].mime_type, "audio/wav")
        self.assertTrue(upload_args["file"].getvalue().startswith(b"RIFF"))
        self.assertIs(generate_content.await_args.kwargs["contents"][1], uploaded_file)
        delete.assert_awaited_once_with(name=uploaded_file.name)
        self.assertEqual(result["overallBand"], 6.5)

    def test_live_evaluation_deletes_temporary_audio_when_generation_fails(self):
        uploaded_file = SimpleNamespace(name="files/speaking-audio")
        delete = AsyncMock()
        consumer = object.__new__(SpeakingConsumer)
        consumer.audio_buffer = bytearray(b"\x00\x00" * 160)
        consumer.client = SimpleNamespace(
            aio=SimpleNamespace(
                files=SimpleNamespace(
                    upload=AsyncMock(return_value=uploaded_file),
                    delete=delete,
                ),
                models=SimpleNamespace(
                    generate_content=AsyncMock(side_effect=RuntimeError("evaluation failed"))
                ),
            )
        )

        with self.assertRaisesRegex(RuntimeError, "evaluation failed"):
            async_to_sync(consumer._evaluate_attempt)("Candidate: A short spoken answer.")

        delete.assert_awaited_once_with(name=uploaded_file.name)

    def test_audio_limit_stops_forwarding_and_reports_only_once(self):
        consumer = object.__new__(SpeakingConsumer)
        consumer.phase = "part1"
        consumer.session = SimpleNamespace(send_realtime_input=AsyncMock())
        consumer.audio_bytes = MAX_AUDIO_BYTES - 1
        consumer.audio_buffer = bytearray()
        consumer.audio_limit_reached = False
        consumer.send_json = AsyncMock()

        async def send_over_limit_audio():
            await consumer.receive(bytes_data=b"\x00\x00")
            await consumer.receive(bytes_data=b"\x00\x00")

        async_to_sync(send_over_limit_audio)()

        consumer.session.send_realtime_input.assert_not_awaited()
        consumer.send_json.assert_awaited_once_with(
            {
                "type": "error",
                "code": "audio_limit",
                "message": "The recording reached its safety limit. End the test to receive feedback.",
            }
        )

    def test_write_api_requires_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        csrf_response = client.get("/api/csrf")
        token = csrf_response.cookies["csrftoken"].value
        payload = json.dumps({
            "text": "The response is long enough to evaluate for this practice test.",
            "promptId": PRACTICE_DATA["writing"][0]["id"],
        })

        rejected = client.post("/api/ai/evaluate-writing", data=payload, content_type="application/json")
        accepted = client.post(
            "/api/ai/evaluate-writing",
            data=payload,
            content_type="application/json",
            HTTP_X_CSRFTOKEN=token,
        )

        self.assertEqual(rejected.status_code, 403)
        self.assertEqual(accepted.status_code, 200)

    def test_stripe_sandbox_checkout_flow_is_preserved(self):
        with patch.dict(os.environ, {"STRIPE_SECRET_KEY": ""}):
            created = self.client.post(
                "/api/create-checkout-session",
                data=json.dumps({"planId": "starter"}),
                content_type="application/json",
            )
            checkout_url = created.json()["url"]
            query = parse_qs(urlparse(checkout_url).query)
            verified = self.client.get(
                "/api/checkout-session",
                {"session_id": query["session_id"][0], "plan": query["plan"][0]},
            )

        self.assertEqual(created.status_code, 200)
        self.assertEqual(created.json()["mode"], "sandbox")
        self.assertEqual(verified.status_code, 200)
        self.assertEqual(verified.json()["planId"], "starter")
        self.assertTrue(verified.json()["isSandbox"])

    def test_speaking_report_is_only_available_to_its_owner(self):
        evaluation = {
            "overallBand": 7.0,
            "criteria": {"pronunciation": {"score": 7.0, "feedback": "Clear word stress."}},
        }
        owner = User.objects.create_user(
            username="owner@example.com",
            email="owner@example.com",
            password="Owner-Secure-Password-493!",
        )
        other_user = User.objects.create_user(
            username="other@example.com",
            email="other@example.com",
            password="Other-Secure-Password-528!",
        )
        attempt = SpeakingAttempt.objects.create(
            user=owner,
            transcript="Candidate: I enjoy the city.",
            evaluation=evaluation,
            completed_at="2026-01-01T00:00:00Z",
        )

        report_url = f"/api/speaking/{attempt.id}"
        self.assertEqual(self.client.get(report_url).status_code, 401)

        self.client.force_login(other_user)
        self.assertEqual(self.client.get(report_url).status_code, 404)

        self.client.force_login(owner)
        response = self.client.get(report_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["evaluation"], evaluation)

    def test_live_websocket_requires_authenticated_session(self):
        async def connect(cookie=""):
            communicator = WebsocketCommunicator(
                application,
                "/ws/speaking/",
                headers=[
                    (b"host", b"localhost"),
                    (b"origin", b"http://localhost"),
                    *(([(b"cookie", cookie.encode("ascii"))]) if cookie else []),
                ],
            )
            return await communicator.connect()

        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            connected, close_code = async_to_sync(connect)()

        self.assertFalse(connected)
        self.assertEqual(close_code, 4401)

        user = User.objects.create_user(
            username="live@example.com",
            email="live@example.com",
            password="Live-Secure-Password-634!",
        )
        client = Client()
        client.force_login(user)
        session_cookie = client.cookies[settings.SESSION_COOKIE_NAME].value
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            connected, close_code = async_to_sync(connect)(f"sessionid={session_cookie}")
        self.assertFalse(connected)
        self.assertEqual(close_code, 1011)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_registration_requires_email_code_then_establishes_session(self):
        response = self.client.post(
            "/api/auth/register",
            data=json.dumps({
                "email": "Student@example.com",
                "password": "Strong-Unique-Password-739!",
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 201)
        user = User.objects.get(email="student@example.com")
        self.assertFalse(user.is_active)
        code = re.search(r"\b\d{6}\b", mail.outbox[-1].body).group()

        verified = self.client.post(
            "/api/auth/verify-email",
            data=json.dumps({"email": "STUDENT@example.com", "code": code}),
            content_type="application/json",
        )
        self.assertEqual(verified.status_code, 200)
        self.assertTrue(User.objects.get(pk=user.pk).is_active)
        self.assertTrue(self.client.get("/api/auth/status").json()["authenticated"])

        signed_out = self.client.post("/api/auth/logout")
        self.assertEqual(signed_out.status_code, 200)
        self.assertFalse(self.client.get("/api/auth/status").json()["authenticated"])
        signed_in = self.client.post(
            "/api/auth/login",
            data=json.dumps({
                "email": "STUDENT@example.com",
                "password": "Strong-Unique-Password-739!",
            }),
            content_type="application/json",
        )
        self.assertEqual(signed_in.status_code, 200)
        self.assertTrue(self.client.get("/api/auth/status").json()["authenticated"])

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_password_reset_code_changes_password_and_cannot_be_reused(self):
        user = User.objects.create_user(
            username="reset@example.com",
            email="reset@example.com",
            password="Old-Secure-Password-824!",
        )
        requested = self.client.post(
            "/api/auth/password-reset",
            data=json.dumps({"email": user.email}),
            content_type="application/json",
        )
        self.assertEqual(requested.status_code, 200)
        unknown = self.client.post(
            "/api/auth/password-reset",
            data=json.dumps({"email": "not-registered@example.com"}),
            content_type="application/json",
        )
        self.assertEqual(unknown.status_code, 200)
        self.assertEqual(unknown.json()["message"], requested.json()["message"])
        self.assertEqual(len(mail.outbox), 1)
        code = re.search(r"\b\d{6}\b", mail.outbox[-1].body).group()
        payload = json.dumps({
            "email": user.email,
            "code": code,
            "password": "Brand-New-Secure-Password-947!",
        })

        changed = self.client.post(
            "/api/auth/password-reset/confirm",
            data=payload,
            content_type="application/json",
        )
        self.assertEqual(changed.status_code, 200)
        user.refresh_from_db()
        self.assertTrue(user.check_password("Brand-New-Secure-Password-947!"))

        reused = self.client.post(
            "/api/auth/password-reset/confirm",
            data=payload,
            content_type="application/json",
        )
        self.assertEqual(reused.status_code, 400)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_password_recovery_code_is_limited_to_five_guesses(self):
        user = User.objects.create_user(
            username="attempts@example.com",
            email="attempts@example.com",
            password="Original-Secure-Password-625!",
        )
        with patch("ielts_app.auth_views.secrets.randbelow", return_value=123456):
            requested = self.client.post(
                "/api/auth/password-reset",
                data=json.dumps({"email": user.email}),
                content_type="application/json",
            )
        self.assertEqual(requested.status_code, 200)

        for _ in range(5):
            invalid = self.client.post(
                "/api/auth/password-reset/confirm",
                data=json.dumps({
                    "email": user.email,
                    "code": "000000",
                    "password": "Replacement-Secure-Password-746!",
                }),
                content_type="application/json",
            )
            self.assertEqual(invalid.status_code, 400)

        actual_code = re.search(r"\b\d{6}\b", mail.outbox[-1].body).group()
        locked = self.client.post(
            "/api/auth/password-reset/confirm",
            data=json.dumps({
                "email": user.email,
                "code": actual_code,
                "password": "Replacement-Secure-Password-746!",
            }),
            content_type="application/json",
        )
        self.assertEqual(locked.status_code, 400)


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class PremiumMonitoringModelTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="model-tests@example.com",
            email="model-tests@example.com",
            password="Model-Test-Password-381!",
        )

    def test_user_can_have_multiple_subscription_records(self):
        first = PremiumSubscription.objects.create(
            user=self.user,
            plan_id="pro_monthly",
            stripe_subscription_id="sub_model_test_1",
        )
        second = PremiumSubscription.objects.create(
            user=self.user,
            plan_id="pro_monthly",
            stripe_subscription_id="sub_model_test_2",
        )

        self.assertEqual(self.user.premium_subscriptions.count(), 2)
        self.assertEqual(first.status, PremiumSubscription.Status.PENDING)
        self.assertEqual(second.status, PremiumSubscription.Status.PENDING)

    def test_user_can_have_multiple_payment_records(self):
        PaymentRecord.objects.create(
            user=self.user,
            plan_id="pro_monthly",
            stripe_invoice_id="in_model_test_1",
        )
        PaymentRecord.objects.create(
            user=self.user,
            plan_id="pro_monthly",
            stripe_invoice_id="in_model_test_2",
        )

        self.assertEqual(self.user.payment_records.count(), 2)

    def test_one_time_vip_payment_does_not_require_subscription(self):
        payment = PaymentRecord.objects.create(
            user=self.user,
            plan_id="vip_quarterly",
            stripe_checkout_session_id="cs_model_test_vip",
            status=PaymentRecord.Status.PAID,
        )

        self.assertIsNone(payment.subscription)
        self.assertEqual(payment.plan_id, "vip_quarterly")

    def test_stripe_event_ids_cannot_be_duplicated(self):
        StripeWebhookEvent.objects.create(
            stripe_event_id="evt_model_test_duplicate",
            event_type="invoice.paid",
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                StripeWebhookEvent.objects.create(
                    stripe_event_id="evt_model_test_duplicate",
                    event_type="invoice.paid",
                )

    def test_stripe_payment_identifiers_are_unique_when_present(self):
        identifier_fields = (
            ("stripe_checkout_session_id", "cs_model_test_unique"),
            ("stripe_invoice_id", "in_model_test_unique"),
            ("stripe_payment_intent_id", "pi_model_test_unique"),
        )
        for field_name, identifier in identifier_fields:
            with self.subTest(field=field_name):
                PaymentRecord.objects.create(
                    user=self.user,
                    plan_id="pro_monthly",
                    **{field_name: identifier},
                )
                with self.assertRaises(IntegrityError):
                    with transaction.atomic():
                        PaymentRecord.objects.create(
                            user=self.user,
                            plan_id="pro_monthly",
                            **{field_name: identifier},
                        )

    def test_usage_events_are_monitoring_records_without_quota_lockouts(self):
        first = AIUsageEvent.objects.create(
            user=self.user,
            feature="speaking_evaluation",
            provider="google",
            model_name="assessment-model",
            request_id="request-model-test-1",
            outcome="success",
            latency_ms=1250,
            input_tokens=100,
            output_tokens=50,
        )
        second = AIUsageEvent.objects.create(
            user=self.user,
            feature="writing_evaluation",
            outcome="provider_error",
        )

        self.assertEqual(self.user.ai_usage_events.count(), 2)
        self.assertEqual(first.outcome, "success")
        self.assertEqual(second.outcome, "provider_error")
        self.assertFalse(any("quota" in field.name for field in AIUsageEvent._meta.fields))

    def test_new_records_do_not_change_user_or_create_premium_access(self):
        subscription = PremiumSubscription.objects.create(
            user=self.user,
            plan_id="pro_monthly",
        )
        PaymentRecord.objects.create(
            user=self.user,
            subscription=subscription,
            plan_id="pro_monthly",
            status=PaymentRecord.Status.PAID,
        )
        self.user.refresh_from_db()

        self.assertEqual(subscription.status, PremiumSubscription.Status.PENDING)
        self.assertTrue(self.user.is_active)
        self.assertFalse(hasattr(self.user, "is_premium"))

    def test_existing_speaking_attempt_remains_accessible(self):
        attempt = SpeakingAttempt.objects.create(
            user=self.user,
            transcript="Candidate: I enjoy living here.",
        )
        PremiumSubscription.objects.create(user=self.user, plan_id="pro_monthly")
        AIUsageEvent.objects.create(
            user=self.user,
            feature="speaking_live",
            outcome="started",
        )

        self.assertEqual(SpeakingAttempt.objects.get(pk=attempt.pk), attempt)
        self.assertEqual(attempt.user, self.user)


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class PremiumEntitlementTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="entitlement-tests@example.com",
            email="entitlement-tests@example.com",
            password="Entitlement-Test-Password-419!",
        )
        self.now = timezone.now()

    @staticmethod
    def add_calendar_months(value, months):
        month_index = value.month - 1 + months
        year = value.year + month_index // 12
        month = month_index % 12 + 1
        day = min(value.day, calendar.monthrange(year, month)[1])
        return value.replace(year=year, month=month, day=day)

    def create_verification_event(
        self,
        user,
        plan_id,
        event_type,
        *,
        signature_verified_at=None,
        processed_at=None,
        signature_verified=True,
        processing_status=StripeWebhookEvent.ProcessingStatus.PROCESSED,
    ):
        return StripeWebhookEvent.objects.create(
            stripe_event_id=f"evt_{StripeWebhookEvent.objects.count()}_{event_type}",
            event_type=event_type,
            user=user,
            plan_id=plan_id,
            signature_verified_at=(
                signature_verified_at
                if signature_verified_at is not None
                else (self.now - timedelta(seconds=2) if signature_verified else None)
            ),
            processing_status=processing_status,
            processed_at=processed_at or self.now - timedelta(seconds=1),
        )

    def create_pro_subscription(
        self,
        *,
        create_payment=True,
        payment_status=PaymentRecord.Status.PAID,
        payment_plan_id=None,
        event_user=None,
        event_plan_id=None,
        event_type="invoice.paid",
        signature_verified=True,
        processing_status=StripeWebhookEvent.ProcessingStatus.PROCESSED,
        **overrides,
    ):
        paid_through = self.now + timedelta(days=30)
        values = {
            "user": self.user,
            "plan_id": "pro_monthly",
            "status": PremiumSubscription.Status.ACTIVE,
            "stripe_customer_id": "cus_entitlement_test",
            "stripe_subscription_id": "sub_entitlement_test",
            "current_period_start": self.now - timedelta(days=1),
            "current_period_end": paid_through,
            "paid_through": paid_through,
        }
        values.update(overrides)
        subscription = PremiumSubscription.objects.create(**values)
        if create_payment:
            payment_plan_id = payment_plan_id or subscription.plan_id
            event = self.create_verification_event(
                event_user or self.user,
                event_plan_id or payment_plan_id,
                event_type,
                signature_verified=signature_verified,
                processing_status=processing_status,
            )
            PaymentRecord.objects.create(
                user=self.user,
                subscription=subscription,
                verification_event=event,
                plan_id=payment_plan_id,
                stripe_invoice_id=f"in_{subscription.stripe_subscription_id}",
                status=payment_status,
                amount_total=2900,
                currency="usd",
                paid_at=subscription.current_period_start,
                period_start=subscription.current_period_start,
                paid_through=subscription.paid_through,
            )
        return subscription

    def create_vip_payment(
        self,
        *,
        paid_at=None,
        paid_through=None,
        now=None,
        event_type="checkout.session.completed",
        event_user=None,
        event_plan_id="vip_quarterly",
        signature_verified=True,
        processing_status=StripeWebhookEvent.ProcessingStatus.PROCESSED,
        status=PaymentRecord.Status.PAID,
    ):
        paid_at = paid_at or self.now - timedelta(days=1)
        if paid_through is None:
            paid_through = self.add_calendar_months(paid_at, 3)
        event_time = now or self.now
        event = self.create_verification_event(
            event_user or self.user,
            event_plan_id,
            event_type,
            signature_verified=signature_verified,
            signature_verified_at=(
                event_time - timedelta(seconds=2) if signature_verified else None
            ),
            processed_at=event_time - timedelta(seconds=1),
            processing_status=processing_status,
        )
        return PaymentRecord.objects.create(
            user=self.user,
            verification_event=event,
            plan_id="vip_quarterly",
            stripe_checkout_session_id=f"cs_vip_{PaymentRecord.objects.count()}",
            stripe_payment_intent_id=f"pi_vip_{PaymentRecord.objects.count()}",
            status=status,
            amount_total=7900,
            currency="usd",
            paid_at=paid_at,
            period_start=paid_at,
            paid_through=paid_through,
        )

    def test_active_pro_subscription_grants_access_through_paid_period(self):
        self.create_pro_subscription()

        self.assertTrue(has_active_premium(self.user, now=self.now))

    def test_unverified_pro_payment_is_denied(self):
        self.create_pro_subscription(signature_verified=False)

        self.assertFalse(has_active_premium(self.user, now=self.now))

    def test_verified_vip_payment_grants_exact_three_calendar_months(self):
        paid_at = datetime(2026, 1, 31, 9, tzinfo=datetime_timezone.utc)
        paid_through = datetime(2026, 4, 30, 9, tzinfo=datetime_timezone.utc)
        current_time = datetime(2026, 2, 1, 9, tzinfo=datetime_timezone.utc)
        self.create_vip_payment(
            paid_at=paid_at,
            paid_through=paid_through,
            now=current_time,
        )

        self.assertTrue(has_active_premium(self.user, now=current_time))
        self.assertFalse(has_active_premium(self.user, now=paid_through))

    def test_unverified_vip_payment_is_denied(self):
        self.create_vip_payment(signature_verified=False)

        self.assertFalse(has_active_premium(self.user, now=self.now))

    def test_paid_vip_record_without_verification_event_is_denied(self):
        paid_at = self.now - timedelta(days=1)
        paid_through = self.now + timedelta(days=90)
        PaymentRecord.objects.create(
            user=self.user,
            plan_id="vip_quarterly",
            stripe_checkout_session_id="cs_vip_unverified",
            status=PaymentRecord.Status.PAID,
            amount_total=7900,
            currency="usd",
            paid_at=paid_at,
            period_start=paid_at,
            paid_through=paid_through,
        )

        self.assertFalse(has_active_premium(self.user, now=self.now))

    def test_payment_for_wrong_account_or_plan_is_denied(self):
        other_user = User.objects.create_user(
            username="other-entitlement@example.com",
            email="other-entitlement@example.com",
            password="Other-Entitlement-Password-419!",
        )
        subscription = self.create_pro_subscription(create_payment=False)
        event = self.create_verification_event(
            other_user,
            "pro_monthly",
            "invoice.paid",
        )
        PaymentRecord.objects.create(
            user=other_user,
            subscription=subscription,
            verification_event=event,
            plan_id="pro_monthly",
            stripe_invoice_id="in_wrong_account",
            status=PaymentRecord.Status.PAID,
            amount_total=2900,
            currency="usd",
            paid_at=subscription.current_period_start,
            period_start=subscription.current_period_start,
            paid_through=subscription.paid_through,
        )

        self.assertFalse(has_active_premium(self.user, now=self.now))

    def test_event_with_wrong_plan_association_is_denied(self):
        self.create_pro_subscription(event_plan_id="vip_quarterly")

        self.assertFalse(has_active_premium(self.user, now=self.now))

    def test_payment_amount_and_currency_must_match_the_plan(self):
        wrong_amount_subscription = self.create_pro_subscription(
            stripe_subscription_id="sub_wrong_amount"
        )
        wrong_amount = wrong_amount_subscription.payments.get()
        wrong_amount.amount_total = 1
        wrong_amount.save(update_fields=["amount_total", "updated_at"])

        wrong_currency_subscription = self.create_pro_subscription(
            stripe_subscription_id="sub_wrong_currency"
        )
        wrong_currency = wrong_currency_subscription.payments.get()
        wrong_currency.currency = "cad"
        wrong_currency.save(update_fields=["currency", "updated_at"])

        self.assertFalse(has_active_premium(self.user, now=self.now))

    def test_unrelated_or_unprocessed_webhook_event_is_denied(self):
        self.create_pro_subscription(event_type="customer.updated")

        self.assertFalse(has_active_premium(self.user, now=self.now))

    def test_processed_status_is_required_even_after_signature_validation(self):
        self.create_pro_subscription(
            processing_status=StripeWebhookEvent.ProcessingStatus.RECEIVED,
        )
        self.assertFalse(has_active_premium(self.user, now=self.now))

    def test_duplicate_verification_evidence_cannot_be_linked_twice(self):
        subscription = self.create_pro_subscription()
        payment = subscription.payments.get()

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PaymentRecord.objects.create(
                    user=self.user,
                    subscription=subscription,
                    verification_event=payment.verification_event,
                    plan_id="pro_monthly",
                    stripe_invoice_id="in_duplicate_evidence",
                    status=PaymentRecord.Status.PAID,
                    amount_total=2900,
                    currency="usd",
                    paid_at=subscription.current_period_start,
                    period_start=subscription.current_period_start,
                    paid_through=subscription.paid_through,
                )

        self.assertTrue(has_active_premium(self.user, now=self.now))

    def test_cancel_at_period_end_preserves_access_until_paid_through(self):
        subscription = self.create_pro_subscription(
            cancel_at_period_end=True,
            canceled_at=self.now,
        )

        self.assertTrue(has_active_premium(self.user, now=self.now))
        self.assertFalse(
            has_active_premium(
                self.user,
                now=subscription.paid_through,
            )
        )

    def test_expired_subscription_does_not_grant_access(self):
        self.create_pro_subscription(
            status=PremiumSubscription.Status.EXPIRED,
            current_period_end=self.now - timedelta(seconds=1),
            paid_through=self.now - timedelta(seconds=1),
        )

        self.assertFalse(has_active_premium(self.user, now=self.now))

    def test_failed_renewal_does_not_revoke_remaining_paid_period(self):
        subscription = self.create_pro_subscription(
            status=PremiumSubscription.Status.PAST_DUE,
        )
        PaymentRecord.objects.create(
            user=self.user,
            subscription=subscription,
            plan_id="pro_monthly",
            stripe_invoice_id="in_failed_renewal",
            status=PaymentRecord.Status.FAILED,
            period_start=subscription.paid_through,
            paid_through=subscription.paid_through + timedelta(days=30),
        )

        self.assertTrue(has_active_premium(self.user, now=self.now))

    def test_refunded_current_period_payment_revokes_that_subscription(self):
        subscription = self.create_pro_subscription()
        payment = subscription.payments.get()
        payment.status = PaymentRecord.Status.REFUNDED
        payment.save(update_fields=["status", "updated_at"])

        self.assertFalse(has_active_premium(self.user, now=self.now))

    def test_expired_vip_payment_does_not_grant_access(self):
        paid_at = self.now - timedelta(days=130)
        paid_through = self.add_calendar_months(paid_at, 3)
        self.create_vip_payment(
            paid_at=paid_at,
            paid_through=paid_through,
            now=self.now,
        )

        self.assertFalse(has_active_premium(self.user, now=self.now))

    def test_anonymous_or_missing_user_never_has_premium(self):
        self.create_pro_subscription()

        self.assertFalse(has_active_premium(AnonymousUser(), now=self.now))
        self.assertFalse(has_active_premium(None, now=self.now))

    def test_multiple_historical_records_do_not_mask_a_valid_subscription(self):
        self.create_pro_subscription(
            stripe_subscription_id="sub_expired_history",
            status=PremiumSubscription.Status.EXPIRED,
            current_period_end=self.now - timedelta(days=10),
            paid_through=self.now - timedelta(days=10),
        )
        self.create_pro_subscription(
            stripe_subscription_id="sub_current_history",
            status=PremiumSubscription.Status.ACTIVE,
        )
        PaymentRecord.objects.create(
            user=self.user,
            plan_id="vip_quarterly",
            stripe_checkout_session_id="cs_historical_unverified",
            status=PaymentRecord.Status.PAID,
        )

        self.assertTrue(has_active_premium(self.user, now=self.now))

    def test_expired_premium_user_can_still_access_owned_speaking_report(self):
        self.create_pro_subscription(
            status=PremiumSubscription.Status.EXPIRED,
            current_period_end=self.now - timedelta(seconds=1),
            paid_through=self.now - timedelta(seconds=1),
        )
        attempt = SpeakingAttempt.objects.create(
            user=self.user,
            transcript="Candidate: I enjoy living here.",
            evaluation={"overallBand": 6.5},
            completed_at=self.now,
        )
        client = Client()
        client.force_login(self.user)

        response = client.get(f"/api/speaking/{attempt.id}")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["sessionId"], str(attempt.id))
