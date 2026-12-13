import calendar

from django.utils import timezone

from .models import PaymentRecord, PremiumSubscription, StripeWebhookEvent


_RECURRING_PREMIUM_PLANS = frozenset({"pro_monthly"})
_ONE_TIME_PREMIUM_PLANS = frozenset({"vip_quarterly"})
_ENTITLED_SUBSCRIPTION_STATUSES = frozenset(
    {
        PremiumSubscription.Status.ACTIVE,
        PremiumSubscription.Status.PAST_DUE,
        PremiumSubscription.Status.CANCELED,
    }
)
_PRO_VERIFICATION_EVENTS = frozenset({"invoice.paid"})
_VIP_VERIFICATION_EVENTS = frozenset(
    {"checkout.session.completed", "checkout.session.async_payment_succeeded"}
)
_PREMIUM_CURRENCY = "usd"
_EXPECTED_PLAN_AMOUNTS = {"pro_monthly": 2900, "vip_quarterly": 7900}


def _add_calendar_months(value, months):
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def _has_verified_payment(
    payment,
    *,
    user_id,
    plan_id,
    allowed_event_types,
    now,
    required_provider_id,
):
    if (
        payment.user_id != user_id
        or payment.plan_id != plan_id
        or payment.status != PaymentRecord.Status.PAID
        or payment.amount_total != _EXPECTED_PLAN_AMOUNTS.get(plan_id)
        or payment.currency.lower() != _PREMIUM_CURRENCY
        or not getattr(payment, required_provider_id)
        or payment.paid_at is None
        or not timezone.is_aware(payment.paid_at)
        or payment.paid_at > now
    ):
        return False

    event = getattr(payment, "verification_event", None)
    if (
        event is None
        or event.processing_status != StripeWebhookEvent.ProcessingStatus.PROCESSED
        or event.event_type not in allowed_event_types
        or event.user_id != user_id
        or event.plan_id != plan_id
        or event.signature_verified_at is None
        or event.processed_at is None
        or not timezone.is_aware(event.signature_verified_at)
        or not timezone.is_aware(event.processed_at)
        or event.signature_verified_at > event.processed_at
        or event.processed_at > now
    ):
        return False

    return True


def _has_verified_vip_payment(user, current_time):
    payments = PaymentRecord.objects.filter(
        user_id=user.pk,
        plan_id__in=_ONE_TIME_PREMIUM_PLANS,
        subscription__isnull=True,
        period_start__lte=current_time,
        paid_through__gt=current_time,
    ).order_by("-paid_at", "-created_at")

    for payment in payments:
        if not all(
            value is not None and timezone.is_aware(value)
            for value in (payment.period_start, payment.paid_through, payment.paid_at)
        ):
            continue
        if payment.period_start != payment.paid_at:
            continue
        if payment.paid_through != _add_calendar_months(payment.paid_at, 3):
            continue
        if _has_verified_payment(
            payment,
            user_id=user.pk,
            plan_id="vip_quarterly",
            allowed_event_types=_VIP_VERIFICATION_EVENTS,
            now=current_time,
            required_provider_id="stripe_checkout_session_id",
        ):
            return True

    return False


def _has_verified_pro_period(subscription, current_time):
    period_start = subscription.current_period_start
    period_end = subscription.current_period_end
    paid_through = subscription.paid_through
    if not all(
        value is not None and timezone.is_aware(value)
        for value in (period_start, period_end, paid_through)
    ):
        return False
    if not period_start <= current_time < paid_through:
        return False
    if paid_through > period_end or period_end <= current_time:
        return False

    payment = (
        PaymentRecord.objects.filter(
            subscription=subscription,
            period_start=period_start,
            paid_through=paid_through,
        )
        .order_by("-created_at")
        .first()
    )
    return payment is not None and _has_verified_payment(
        payment,
        user_id=subscription.user_id,
        plan_id=subscription.plan_id,
        allowed_event_types=_PRO_VERIFICATION_EVENTS,
        now=current_time,
        required_provider_id="stripe_invoice_id",
    )


def has_active_premium(user, *, now=None):
    """Return whether a user has a verified, currently paid Premium period."""
    if (
        not getattr(user, "is_authenticated", False)
        or not getattr(user, "is_active", False)
        or getattr(user, "pk", None) is None
    ):
        return False

    current_time = now or timezone.now()
    if not timezone.is_aware(current_time):
        return False

    if _has_verified_vip_payment(user, current_time):
        return True

    subscriptions = PremiumSubscription.objects.filter(
        user_id=user.pk,
        plan_id__in=_RECURRING_PREMIUM_PLANS,
        status__in=_ENTITLED_SUBSCRIPTION_STATUSES,
    ).exclude(stripe_customer_id__isnull=True).exclude(
        stripe_customer_id=""
    ).exclude(stripe_subscription_id__isnull=True).exclude(
        stripe_subscription_id=""
    )

    return any(
        _has_verified_pro_period(subscription, current_time)
        for subscription in subscriptions
    )
