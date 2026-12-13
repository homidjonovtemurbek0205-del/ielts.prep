from django.contrib import admin

from .models import (
    AIUsageEvent,
    EmailVerificationCode,
    PaymentRecord,
    PremiumSubscription,
    SpeakingAttempt,
    StripeWebhookEvent,
)


@admin.register(SpeakingAttempt)
class SpeakingAttemptAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "mode", "started_at", "completed_at")
    list_filter = ("mode", "started_at", "completed_at")
    search_fields = ("id", "user__email", "user__username")
    readonly_fields = ("id", "started_at")


@admin.register(EmailVerificationCode)
class EmailVerificationCodeAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "purpose", "attempts", "created_at", "expires_at", "used_at")
    list_filter = ("purpose", "created_at", "used_at")
    search_fields = ("user__email", "user__username")
    readonly_fields = ("code_hash", "created_at")


@admin.register(PremiumSubscription)
class PremiumSubscriptionAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "plan_id", "status", "paid_through", "cancel_at_period_end", "updated_at")
    list_filter = ("status", "plan_id", "cancel_at_period_end")
    search_fields = ("user__email", "stripe_customer_id", "stripe_subscription_id")
    readonly_fields = ("created_at", "updated_at")


@admin.register(PaymentRecord)
class PaymentRecordAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "plan_id", "status", "amount_total", "currency", "paid_at", "paid_through")
    list_filter = ("status", "plan_id", "currency")
    search_fields = (
        "user__email",
        "stripe_checkout_session_id",
        "stripe_invoice_id",
        "stripe_payment_intent_id",
    )
    readonly_fields = ("created_at", "updated_at")


@admin.register(StripeWebhookEvent)
class StripeWebhookEventAdmin(admin.ModelAdmin):
    list_display = ("stripe_event_id", "event_type", "user", "plan_id", "processing_status", "received_at", "processed_at")
    list_filter = ("processing_status", "event_type")
    search_fields = ("stripe_event_id", "event_type", "user__email")
    readonly_fields = ("received_at",)


@admin.register(AIUsageEvent)
class AIUsageEventAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "feature", "provider", "model_name", "outcome", "latency_ms", "created_at")
    list_filter = ("feature", "provider", "outcome")
    search_fields = ("user__email", "request_id", "model_name")
    readonly_fields = ("created_at",)
