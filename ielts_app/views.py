import json
import logging
import mimetypes
import os
import secrets
from pathlib import Path
from urllib.parse import urlparse

import stripe
from django.conf import settings
from django.http import FileResponse, Http404, JsonResponse
from django.middleware.csrf import get_token
from django.views.decorators.csrf import csrf_exempt, ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from .evaluation import (
    INSUFFICIENT_VALID_SPEECH_MESSAGE,
    InsufficientValidSpeech,
    answer_mentor_question,
    answer_speaking_question,
    coach_speaking_turn,
    evaluate_speaking_with_gemini,
    evaluate_writing as score_writing,
    generate_study_plan as build_study_plan,
)
from .models import SpeakingAttempt
from .practice import PRACTICE_DATA


logger = logging.getLogger(__name__)

DEFAULT_PLANS = {
    "starter": {
        "id": "starter", "name": "Free Starter", "unitAmount": 0, "currency": "usd",
        "recurring": None, "badge": "Free forever",
        "features": [
            "1 AI Writing evaluation (Task 1 or 2)", "1 AI Speaking session (Part 1)",
            "1 Full Computer-format Reading mock", "1 Audio Listening mock test",
            "Basic band score estimate",
        ],
    },
    "pro_monthly": {
        "id": "pro_monthly", "name": "Pro Prep (Monthly)", "unitAmount": 2900,
        "currency": "usd", "recurring": {"interval": "month", "intervalCount": 1},
        "badge": "Most popular", "isPopular": True,
        "features": [
            "Unlimited AI Writing evaluations", "Unlimited AI Speaking Voice Examiner",
            "Full IELTS Computer Mock Test Lab", "Personalized Countdown Study Plan",
            "Sentence-by-sentence grammar fixes", "Band 9 model sample answers",
        ],
    },
    "vip_quarterly": {
        "id": "vip_quarterly", "name": "VIP Mastery (3 Months)", "unitAmount": 7900,
        "currency": "usd", "recurring": None, "badge": "Best value",
        "features": [
            "Everything in Pro Prep", "3 Full Months Unlimited Access",
            "Priority Ultra-Fast AI Grading", "Official Band Descriptors Scorecard",
            "Downloadable PDF Diagnostic Reports", "1-on-1 IELTS Strategy Advice Guide",
        ],
    },
}


def _json_body(request):
    try:
        body = json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return body if isinstance(body, dict) else None


def _stripe_config():
    secret = os.getenv("STRIPE_SECRET_KEY")
    if not secret:
        return None
    stripe.api_key = secret
    raw_base_url = os.getenv("PUBLIC_BASE_URL", "http://localhost:3000")
    try:
        base_url = urlparse(raw_base_url)
        if not base_url.scheme or not base_url.netloc:
            raise ValueError("Invalid PUBLIC_BASE_URL")
        base_url = f"{base_url.scheme}://{base_url.netloc}"
    except ValueError:
        base_url = "http://localhost:3000"
    return {
        "base_url": base_url,
        "pro_price_id": os.getenv("STRIPE_PRICE_ID_PRO") or os.getenv("STRIPE_PRICE_ID"),
        "vip_price_id": os.getenv("STRIPE_PRICE_ID_VIP"),
    }


@ensure_csrf_cookie
@require_GET
def csrf_token(request):
    return JsonResponse({"success": True, "token": get_token(request)})


@require_GET
def practice_data(_request):
    return JsonResponse(PRACTICE_DATA)


@require_GET
def checkout_details(_request):
    try:
        config = _stripe_config()
        plans = json.loads(json.dumps(DEFAULT_PLANS))
        if config and config["pro_price_id"]:
            try:
                price = stripe.Price.retrieve(config["pro_price_id"], expand=["product"])
                if price and price.active:
                    plans["pro_monthly"]["unitAmount"] = price.unit_amount
                    plans["pro_monthly"]["currency"] = price.currency
                    product = price.product
                    if isinstance(product, dict) and product.get("name"):
                        plans["pro_monthly"]["name"] = product["name"]
                    elif getattr(product, "name", None):
                        plans["pro_monthly"]["name"] = product.name
            except Exception as error:
                logger.warning("Could not fetch live Stripe price; using defaults: %s", error)
        pro = plans["pro_monthly"]
        return JsonResponse({
            "isLiveStripe": bool(config), "sandbox": not bool(config), "defaultPlan": "pro_monthly",
            "plans": plans, "productName": pro["name"], "unitAmount": pro["unitAmount"],
            "currency": pro["currency"], "recurring": pro["recurring"],
        })
    except Exception:
        logger.exception("Could not load checkout details")
        return JsonResponse({"error": "Failed to load checkout details"}, status=500)


@require_POST
def create_checkout_session(request):
    body = _json_body(request)
    if body is None:
        return JsonResponse({"error": "Invalid request body."}, status=400)
    plan_id = body.get("planId", "pro_monthly")
    if not isinstance(plan_id, str):
        plan_id = "pro_monthly"
    plan = DEFAULT_PLANS.get(plan_id, DEFAULT_PLANS["pro_monthly"])
    config = _stripe_config()
    base_url = config["base_url"] if config else os.getenv("PUBLIC_BASE_URL", "http://localhost:3000")
    if not config:
        parsed = urlparse(base_url)
        base_url = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else "http://localhost:3000"

    price_id = (config or {}).get("vip_price_id") if plan_id == "vip_quarterly" else (config or {}).get("pro_price_id")
    try:
        if config and price_id:
            mode = "subscription" if plan["recurring"] else "payment"
            session = stripe.checkout.Session.create(
                mode=mode,
                line_items=[{"price": price_id, "quantity": 1}],
                metadata={"planId": plan["id"], "planName": plan["name"]},
                success_url=f"{base_url}/?session_id={{CHECKOUT_SESSION_ID}}&plan={plan['id']}#payments",
                cancel_url=f"{base_url}/?checkout=cancelled#payments",
            )
            if not session.url:
                return JsonResponse({"error": "Stripe did not return a checkout URL."}, status=502)
            return JsonResponse({"url": session.url, "mode": "stripe"})
        import time

        simulated_id = f"cs_test_simulated_{int(time.time() * 1000)}_{secrets.token_urlsafe(5)}"
        return JsonResponse({
            "url": f"{base_url}/?session_id={simulated_id}&plan={plan['id']}&sandbox=true#payments",
            "mode": "sandbox",
            "note": "Checkout running in Sandbox mode. Set STRIPE_SECRET_KEY in .env for live Stripe payments.",
        })
    except Exception as error:
        logger.exception("Could not create checkout session")
        return JsonResponse({"error": str(error) or "Failed to create checkout session"}, status=500)


@require_GET
def checkout_session(request):
    session_id = request.GET.get("session_id", "")
    requested_plan = request.GET.get("plan", "pro_monthly")
    if not session_id.strip():
        return JsonResponse({"error": "A valid session ID is required."}, status=400)
    if session_id.startswith("cs_test_simulated_"):
        plan = DEFAULT_PLANS.get(requested_plan, DEFAULT_PLANS["pro_monthly"])
        return JsonResponse({
            "paymentStatus": "paid", "planId": plan["id"], "planName": plan["name"],
            "amount": plan["unitAmount"], "currency": plan["currency"], "isSandbox": True,
            "customerEmail": "student@bandwise.ielts",
        })
    config = _stripe_config()
    if not config:
        return JsonResponse({"error": "Stripe is not configured on this server."}, status=400)
    try:
        session = stripe.checkout.Session.retrieve(session_id)
        plan_id = (session.metadata or {}).get("planId", requested_plan)
        plan = DEFAULT_PLANS.get(plan_id, DEFAULT_PLANS["pro_monthly"])
        customer_details = session.customer_details
        return JsonResponse({
            "paymentStatus": session.payment_status, "planId": plan["id"],
            "planName": plan["name"], "amount": session.amount_total,
            "currency": session.currency,
            "customerEmail": customer_details.email if customer_details else None,
            "isSandbox": False,
        })
    except Exception as error:
        logger.exception("Could not retrieve Stripe checkout session")
        return JsonResponse({"error": str(error) or "Could not verify Stripe checkout session."}, status=502)


@csrf_exempt
@require_POST
def stripe_webhook(request):
    webhook_secret = os.getenv("STRIPE_WEBHOOK_SECRET")
    if not os.getenv("STRIPE_SECRET_KEY") or not webhook_secret:
        return JsonResponse({"received": True, "note": "Stripe webhook received (sandbox/unconfigured mode)"})
    try:
        stripe.api_key = os.environ["STRIPE_SECRET_KEY"]
        event = stripe.Webhook.construct_event(
            request.body, request.headers.get("stripe-signature"), webhook_secret
        )
        logger.info("Received Stripe webhook event: %s", event.type)
        return JsonResponse({"received": True})
    except Exception as error:
        logger.warning("Stripe webhook validation failed: %s", error)
        return JsonResponse({"error": f"Webhook Error: {error}"}, status=400)


@require_POST
def evaluate_writing_view(request):
    body = _json_body(request)
    text = body.get("text") if body else None
    if not isinstance(text, str) or len(text.strip()) < 15:
        return JsonResponse({"error": "Please write or paste at least a few sentences to evaluate."}, status=400)
    prompt = next((item for item in PRACTICE_DATA["writing"] if item["id"] == body.get("promptId")), PRACTICE_DATA["writing"][0])
    return JsonResponse({"success": True, "evaluation": score_writing(text, prompt)})


@require_POST
def evaluate_speaking_view(request):
    body = _json_body(request)
    transcript = body.get("transcript") if body else None
    if not isinstance(transcript, str):
        return JsonResponse({"error": INSUFFICIENT_VALID_SPEECH_MESSAGE}, status=422)

    question_context = body.get("questionContext", "")
    if not isinstance(question_context, str):
        return JsonResponse({"error": "Speaking question context must be text."}, status=400)
    responses = body.get("responses")
    if responses is not None:
        if not isinstance(responses, list) or not all(
            isinstance(item, dict)
            and isinstance(item.get("question"), str)
            and isinstance(item.get("answer"), str)
            for item in responses
        ):
            return JsonResponse({"error": "Speaking answers must include text questions and answers."}, status=400)
        transcript = "\n".join(item["answer"] for item in responses)
        question_context = "\n".join(
            f"Question: {item['question']}\nCandidate answer: {item['answer']}"
            for item in responses
        )

    duration = body.get("durationSeconds")
    duration = duration if isinstance(duration, (int, float)) and duration > 0 else None
    try:
        evaluation = evaluate_speaking_with_gemini(transcript, question_context, duration)
    except InsufficientValidSpeech as error:
        return JsonResponse({"error": str(error)}, status=422)
    except Exception:
        logger.exception("Speaking evaluation failed")
        return JsonResponse({"error": "Could not generate the speaking assessment. Please try again."}, status=502)
    return JsonResponse({"success": True, "evaluation": evaluation})


@require_POST
def chat_examiner(request):
    body = _json_body(request)
    if body is None:
        return JsonResponse({"error": "The speaking question details are invalid."}, status=400)
    response = body.get("userResponse", "")
    part = body.get("part", 1)
    index = body.get("currentQuestionIndex", 0)
    if not isinstance(response, str) or not response.strip():
        return JsonResponse({"error": "Please answer the current question before requesting coaching."}, status=400)
    if len(response) > 5000:
        return JsonResponse({"error": "Speaking answers must be 5,000 characters or fewer."}, status=400)
    if not isinstance(part, int) or part not in (1, 2, 3) or not isinstance(index, int) or not 0 <= index <= 500:
        return JsonResponse({"error": "The speaking question details are invalid."}, status=400)
    if part == 2 and index != 0:
        return JsonResponse({"error": "Part 2 accepts one long-turn answer."}, status=400)
    test = PRACTICE_DATA["speaking"][0]
    question = body.get("currentQuestion", "")
    if not isinstance(question, str):
        question = ""
    try:
        evaluation = evaluate_speaking_with_gemini(
            response, question[:500], body.get("durationSeconds")
        )
        result = coach_speaking_turn(
            response,
            question[:500],
            part,
            index,
            test,
            evaluation=evaluation,
        )
    except InsufficientValidSpeech as error:
        return JsonResponse({"error": str(error)}, status=422)
    except Exception:
        logger.exception("Speaking turn evaluation failed")
        return JsonResponse({"error": "Could not evaluate this speaking answer. Please try again."}, status=502)
    return JsonResponse({"success": True, **result})


@require_POST
def ask_speaking(request):
    body = _json_body(request)
    question = body.get("question", "") if body else ""
    if not isinstance(question, str) or len(question.strip()) < 3 or len(question) > 500:
        return JsonResponse({"error": "Enter a short question about your speaking feedback."}, status=400)
    return JsonResponse({"success": True, "answer": answer_speaking_question(question.strip(), (body or {}).get("evaluation"))})


@require_POST
def ask_mentor(request):
    body = _json_body(request)
    question = body.get("question", "") if body else ""
    if not isinstance(question, str) or len(question.strip()) < 3:
        return JsonResponse({"error": "Please enter your question for the IELTS mentor."}, status=400)
    return JsonResponse({"success": True, "answer": answer_mentor_question(question, body.get("context", ""))})


@require_POST
def generate_study_plan_view(request):
    body = _json_body(request)
    if body is None:
        return JsonResponse({"error": "Invalid request body."}, status=400)
    try:
        return JsonResponse({"success": True, "plan": build_study_plan(body)})
    except (TypeError, ValueError):
        return JsonResponse({"error": "Study plan settings are invalid."}, status=400)


@require_GET
def speaking_report(request, session_id):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Sign in to view speaking reports."}, status=401)
    attempt = SpeakingAttempt.objects.filter(
        id=session_id,
        user=request.user,
        completed_at__isnull=False,
    ).first()
    if attempt is None:
        return JsonResponse({"error": "Speaking report not found."}, status=404)
    return JsonResponse({
        "sessionId": str(attempt.id), "transcript": attempt.transcript,
        "evaluation": attempt.evaluation, "startedAt": attempt.started_at.isoformat(),
        "completedAt": attempt.completed_at.isoformat(),
    })


def frontend(_request, asset="index.html"):
    allowed_assets = {"index.html", "styles.css", "app.js"}
    if asset not in allowed_assets:
        raise Http404
    file_path = Path(settings.BASE_DIR, asset)
    if not file_path.is_file():
        raise Http404
    content_type = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
    return FileResponse(file_path.open("rb"), content_type=content_type)


# Keep route names short for the URL configuration without changing the public paths.
evaluate_writing = evaluate_writing_view
evaluate_speaking = evaluate_speaking_view
generate_study_plan = generate_study_plan_view
