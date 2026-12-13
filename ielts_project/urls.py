from django.contrib import admin
from django.urls import path

from ielts_app import auth_views
from ielts_app import views


urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/csrf", views.csrf_token, name="csrf-token"),
    path("api/auth/status", auth_views.auth_status, name="auth-status"),
    path("api/auth/register", auth_views.register, name="auth-register"),
    path("api/auth/verify-email", auth_views.verify_email, name="auth-verify-email"),
    path("api/auth/resend-verification", auth_views.resend_verification_code, name="auth-resend-verification"),
    path("api/auth/login", auth_views.sign_in, name="auth-login"),
    path("api/auth/logout", auth_views.sign_out, name="auth-logout"),
    path("api/auth/password-reset", auth_views.request_password_reset, name="auth-password-reset"),
    path("api/auth/password-reset/confirm", auth_views.confirm_password_reset, name="auth-password-reset-confirm"),
    path("api/checkout-details", views.checkout_details, name="checkout-details"),
    path("api/create-checkout-session", views.create_checkout_session, name="create-checkout-session"),
    path("api/checkout-session", views.checkout_session, name="checkout-session"),
    path("api/stripe-webhook", views.stripe_webhook, name="stripe-webhook"),
    path("api/practice/data", views.practice_data, name="practice-data"),
    path("api/ai/evaluate-writing", views.evaluate_writing, name="evaluate-writing"),
    path("api/ai/evaluate-speaking", views.evaluate_speaking, name="evaluate-speaking"),
    path("api/ai/chat-examiner", views.chat_examiner, name="chat-examiner"),
    path("api/ai/ask-speaking", views.ask_speaking, name="ask-speaking"),
    path("api/ai/ask-mentor", views.ask_mentor, name="ask-mentor"),
    path("api/ai/generate-study-plan", views.generate_study_plan, name="generate-study-plan"),
    path("api/speaking/<uuid:session_id>", views.speaking_report, name="speaking-report"),
    path("", views.frontend, {"asset": "index.html"}, name="home"),
    path("<path:asset>", views.frontend, name="frontend-asset"),
]
