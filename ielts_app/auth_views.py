import hashlib
import json
import logging
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.db import IntegrityError
from django.db.models import F
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from .models import EmailVerificationCode


logger = logging.getLogger(__name__)
User = get_user_model()
CODE_PATTERN = re.compile(r"^\d{6}$")
GENERIC_RESET_MESSAGE = "If an active account uses that email, a recovery code will be sent when eligible."


def _json_body(request):
    try:
        raw_body = request.body or b"{}"
        if len(raw_body) > 16 * 1024:
            return None
        body = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return body if isinstance(body, dict) else None


def _email(value):
    if not isinstance(value, str):
        return ""
    return value.strip().casefold()


def _is_valid_email(address):
    if not address or len(address) > 150:
        return False
    try:
        validate_email(address)
    except ValidationError:
        return False
    return True


def _rate_allowed(key, limit, seconds):
    if cache.add(key, 1, timeout=seconds):
        return True
    try:
        return cache.incr(key) <= limit
    except ValueError:
        cache.set(key, 2, timeout=seconds)
        return True


def _email_code_rate_allowed(request, address, purpose):
    address_key = hashlib.sha256(address.encode("utf-8")).hexdigest()
    ip_address = request.META.get("REMOTE_ADDR", "unknown")
    return (
        _rate_allowed(f"auth-code:{purpose}:email:{address_key}", 1, 60)
        and _rate_allowed(f"auth-code:{purpose}:ip:{ip_address}", 10, 3600)
    )


def _issue_email_code(user, purpose):
    code = f"{secrets.randbelow(1_000_000):06d}"
    now = timezone.now()
    EmailVerificationCode.objects.filter(user=user, purpose=purpose).delete()
    EmailVerificationCode.objects.create(
        user=user,
        purpose=purpose,
        code_hash=make_password(code),
        expires_at=now + timedelta(seconds=settings.PASSWORD_RESET_CODE_TTL_SECONDS),
    )
    action = "verify your email" if purpose == EmailVerificationCode.Purpose.VERIFY_EMAIL else "reset your password"
    try:
        sent = send_mail(
            "Your Bandwise security code",
            f"Use this code to {action}: {code}\n\nIt expires in 10 minutes. If you did not request this, ignore this email.",
            settings.DEFAULT_FROM_EMAIL,
            [user.email],
            fail_silently=False,
        )
    except Exception:
        EmailVerificationCode.objects.filter(user=user, purpose=purpose).delete()
        logger.exception("Could not send account security code")
        raise
    if sent != 1:
        EmailVerificationCode.objects.filter(user=user, purpose=purpose).delete()
        raise RuntimeError("The security email was not accepted by the configured mail backend.")


def _find_email_code(address, purpose, code):
    if not CODE_PATTERN.fullmatch(code):
        return None
    user = User.objects.filter(email__iexact=address).first()
    if user is None:
        return None
    record = (
        EmailVerificationCode.objects.filter(
            user=user,
            purpose=purpose,
            used_at__isnull=True,
            expires_at__gt=timezone.now(),
        )
        .order_by("-created_at")
        .first()
    )
    if record is None or record.attempts >= settings.EMAIL_CODE_MAX_ATTEMPTS:
        return None
    if not check_password(code, record.code_hash):
        EmailVerificationCode.objects.filter(
            pk=record.pk,
            used_at__isnull=True,
            attempts__lt=settings.EMAIL_CODE_MAX_ATTEMPTS,
        ).update(attempts=F("attempts") + 1)
        return None
    consumed = EmailVerificationCode.objects.filter(
        pk=record.pk,
        used_at__isnull=True,
        expires_at__gt=timezone.now(),
        attempts__lt=settings.EMAIL_CODE_MAX_ATTEMPTS,
    ).update(used_at=timezone.now())
    return user if consumed == 1 else None


def _verification_attempt_allowed(request, address, purpose):
    address_key = hashlib.sha256(address.encode("utf-8")).hexdigest()
    ip_address = request.META.get("REMOTE_ADDR", "unknown")
    return (
        _rate_allowed(f"auth-code-attempt:{purpose}:email:{address_key}", 10, 3600)
        and _rate_allowed(f"auth-code-attempt:{purpose}:ip:{ip_address}", 30, 3600)
    )


@require_GET
def auth_status(request):
    if not request.user.is_authenticated:
        return JsonResponse({"authenticated": False})
    return JsonResponse({"authenticated": True, "email": request.user.email})


@require_POST
def register(request):
    body = _json_body(request)
    address = _email(body.get("email")) if body else ""
    password = body.get("password") if body else None
    if not _is_valid_email(address) or not isinstance(password, str) or len(password) > 256:
        return JsonResponse({"error": "Enter a valid email address and password."}, status=400)
    if not _rate_allowed(f"auth-register:{request.META.get('REMOTE_ADDR', 'unknown')}", 10, 3600):
        return JsonResponse({"error": "Too many account requests. Try again later."}, status=429)
    if User.objects.filter(email__iexact=address).exists():
        return JsonResponse({"error": "An account with that email already exists."}, status=409)

    user = User(username=address, email=address, is_active=False)
    try:
        validate_password(password, user=user)
    except ValidationError as error:
        return JsonResponse({"error": " ".join(error.messages)}, status=400)

    try:
        user.set_password(password)
        user.save()
    except IntegrityError:
        return JsonResponse({"error": "An account with that email already exists."}, status=409)

    try:
        _issue_email_code(user, EmailVerificationCode.Purpose.VERIFY_EMAIL)
    except Exception:
        return JsonResponse(
            {"error": "Your account was created, but the verification email could not be sent. Please request a new code."},
            status=503,
        )
    return JsonResponse({"success": True, "verificationRequired": True}, status=201)


@require_POST
def resend_verification_code(request):
    body = _json_body(request)
    address = _email(body.get("email")) if body else ""
    if not _is_valid_email(address):
        return JsonResponse({"error": "Enter a valid email address."}, status=400)
    if not _email_code_rate_allowed(request, address, "verify"):
        return JsonResponse({"error": "Please wait before requesting another code."}, status=429)
    user = User.objects.filter(email__iexact=address, is_active=False).first()
    if user is None:
        return JsonResponse({"success": True})
    try:
        _issue_email_code(user, EmailVerificationCode.Purpose.VERIFY_EMAIL)
    except Exception:
        return JsonResponse({"error": "The verification email could not be sent. Please try again later."}, status=503)
    return JsonResponse({"success": True})


@require_POST
def verify_email(request):
    body = _json_body(request)
    address = _email(body.get("email")) if body else ""
    code = body.get("code") if body else None
    if not _is_valid_email(address) or not isinstance(code, str):
        return JsonResponse({"error": "Enter your email address and six-digit code."}, status=400)
    if not _verification_attempt_allowed(request, address, "verify"):
        return JsonResponse({"error": "Too many code attempts. Request a new code later."}, status=429)
    result = _find_email_code(address, EmailVerificationCode.Purpose.VERIFY_EMAIL, code.strip())
    if result is None:
        return JsonResponse({"error": "That code is invalid or expired. Request a new one and try again."}, status=400)
    user = result
    user.is_active = True
    user.save(update_fields=["is_active"])
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    return JsonResponse({"success": True, "email": user.email})


@require_POST
def sign_in(request):
    body = _json_body(request)
    address = _email(body.get("email")) if body else ""
    password = body.get("password") if body else None
    if not address or not isinstance(password, str) or len(password) > 256:
        return JsonResponse({"error": "Enter your email address and password."}, status=400)
    address_key = hashlib.sha256(address.encode("utf-8")).hexdigest()
    ip_address = request.META.get("REMOTE_ADDR", "unknown")
    if (
        not _rate_allowed(f"auth-login:email:{address_key}", 10, 3600)
        or not _rate_allowed(f"auth-login:ip:{ip_address}", 30, 3600)
    ):
        return JsonResponse({"error": "Too many sign-in attempts. Try again later."}, status=429)
    user = User.objects.filter(email__iexact=address).first()
    authenticated_user = authenticate(
        request,
        username=user.username if user else address,
        password=password,
    )
    if authenticated_user is None:
        return JsonResponse({"error": "Email or password is incorrect. Verify your email if you have just registered."}, status=400)
    cache.delete(f"auth-login:email:{address_key}")
    login(request, authenticated_user)
    return JsonResponse({"success": True, "email": authenticated_user.email})


@require_POST
def sign_out(request):
    logout(request)
    return JsonResponse({"success": True})


@require_POST
def request_password_reset(request):
    body = _json_body(request)
    address = _email(body.get("email")) if body else ""
    if not _is_valid_email(address):
        return JsonResponse({"error": "Enter a valid email address."}, status=400)
    address_key = hashlib.sha256(address.encode("utf-8")).hexdigest()
    if not _rate_allowed(f"auth-reset:email:{address_key}", 1, 60) or not _rate_allowed(
        f"auth-reset:ip:{request.META.get('REMOTE_ADDR', 'unknown')}", 10, 3600
    ):
        return JsonResponse({"success": True, "message": GENERIC_RESET_MESSAGE})
    user = User.objects.filter(email__iexact=address, is_active=True).first()
    if user is None:
        return JsonResponse({"success": True, "message": GENERIC_RESET_MESSAGE})
    try:
        _issue_email_code(user, EmailVerificationCode.Purpose.PASSWORD_RESET)
    except Exception:
        return JsonResponse({"error": "The recovery email could not be sent. Please try again later."}, status=503)
    return JsonResponse({"success": True, "message": GENERIC_RESET_MESSAGE})


@require_POST
def confirm_password_reset(request):
    body = _json_body(request)
    address = _email(body.get("email")) if body else ""
    code = body.get("code") if body else None
    password = body.get("password") if body else None
    if (
        not _is_valid_email(address)
        or not isinstance(code, str)
        or not isinstance(password, str)
        or len(password) > 256
    ):
        return JsonResponse({"error": "Enter your email, recovery code, and new password."}, status=400)
    if not _verification_attempt_allowed(request, address, "reset"):
        return JsonResponse({"error": "Too many code attempts. Request a new code later."}, status=429)
    user = User.objects.filter(email__iexact=address, is_active=True).first()
    try:
        validate_password(password, user=user or User(username=address, email=address))
    except ValidationError as error:
        return JsonResponse({"error": " ".join(error.messages)}, status=400)
    if user is None:
        return JsonResponse({"error": "That code is invalid or expired. Request a new one and try again."}, status=400)
    result = _find_email_code(address, EmailVerificationCode.Purpose.PASSWORD_RESET, code.strip())
    if result is None:
        return JsonResponse({"error": "That code is invalid or expired. Request a new one and try again."}, status=400)
    user = result
    user.set_password(password)
    user.save(update_fields=["password"])
    EmailVerificationCode.objects.filter(
        user=user,
        purpose=EmailVerificationCode.Purpose.PASSWORD_RESET,
    ).delete()
    logout(request)
    return JsonResponse({"success": True})
