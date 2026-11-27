"""Payment gateway adapters for Stripe Test Mode and the Sandbox Simulator."""

import uuid
from decimal import Decimal

import stripe
from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError

from .models import (
    Order,
    OrderStatus,
    OrderStatusHistory,
    PaymentProvider,
    PaymentStatus,
    PaymentTransaction,
    TransactionStatus,
)


class PaymentConfigurationError(APIException):
    status_code = status.HTTP_400_BAD_REQUEST
    default_detail = "Payment provider is not configured."
    default_code = "PAYMENT_NOT_CONFIGURED"


def is_stripe_configured() -> bool:
    key = getattr(settings, "STRIPE_SECRET_KEY", "") or ""
    return bool(key and not key.endswith("replace_me") and key.startswith("sk_test_"))


def _is_webhook_configured() -> bool:
    secret = getattr(settings, "STRIPE_WEBHOOK_SECRET", "") or ""
    return bool(secret and not secret.endswith("replace_me") and secret.startswith("whsec_"))


def initialize_payment_for_order(
    *,
    order: Order,
    provider: str,
    idempotency_key: str | None = None,
) -> PaymentTransaction:
    """Create a PaymentTransaction and external payment intent when applicable."""
    if provider == PaymentProvider.SANDBOX_SIMULATOR:
        if not getattr(settings, "PAYMENT_SANDBOX_MODE", False):
            raise PaymentConfigurationError("Sandbox payment simulator is disabled.")

        return PaymentTransaction.objects.create(
            order=order,
            provider=PaymentProvider.SANDBOX_SIMULATOR,
            provider_reference=f"sim_{uuid.uuid4().hex[:20]}",
            amount=order.total_amount,
            currency=order.currency,
            status=TransactionStatus.INITIATED,
            idempotency_key=idempotency_key or "",
            metadata={"mode": "sandbox_simulator"},
        )

    if provider == PaymentProvider.STRIPE_SANDBOX:
        raw_key = getattr(settings, "STRIPE_SECRET_KEY", "") or ""
        if raw_key.startswith("sk_live_"):
            raise PaymentConfigurationError(
                "Live Stripe keys are disabled. Configure Stripe test mode (sk_test_...)."
            )
        if not is_stripe_configured():
            raise PaymentConfigurationError(
                "Stripe test keys are not configured. Set STRIPE_SECRET_KEY in .env "
                "or use the Sandbox Payment Simulator."
            )

        stripe.api_key = settings.STRIPE_SECRET_KEY
        amount_cents = int((order.total_amount * Decimal("100")).to_integral_value())
        intent = stripe.PaymentIntent.create(
            amount=amount_cents,
            currency=order.currency.lower(),
            automatic_payment_methods={"enabled": True},
            metadata={
                "order_id": str(order.id),
                "order_number": order.order_number,
            },
            idempotency_key=f"shopsphere-{order.id}-{idempotency_key or 'init'}",
        )
        return PaymentTransaction.objects.create(
            order=order,
            provider=PaymentProvider.STRIPE_SANDBOX,
            provider_reference=intent["id"],
            client_secret=intent.get("client_secret") or "",
            amount=order.total_amount,
            currency=order.currency,
            status=TransactionStatus.INITIATED,
            idempotency_key=idempotency_key or "",
            metadata={"livemode": bool(intent.get("livemode", False))},
        )

    raise ValidationError({"payment_provider": "Unsupported payment provider."})


def _mark_transaction_succeeded(
    tx: PaymentTransaction,
    *,
    actor=None,
    note: str,
) -> Order:
    """Idempotently transition a locked transaction and order to PAID."""
    order = Order.objects.select_for_update().get(id=tx.order_id)

    if tx.status == TransactionStatus.SUCCEEDED and order.payment_status == PaymentStatus.PAID:
        return order

    if order.status == OrderStatus.CANCELLED:
        raise ValidationError({"order": "Cannot mark a cancelled order as paid."})

    tx.status = TransactionStatus.SUCCEEDED
    tx.failure_reason = ""
    tx.save(update_fields=["status", "failure_reason", "updated_at"])

    prev_status = order.status
    order.payment_status = PaymentStatus.PAID
    if order.status == OrderStatus.PENDING_PAYMENT:
        order.status = OrderStatus.PAID
    order.save(update_fields=["payment_status", "status", "updated_at"])

    if prev_status != order.status:
        OrderStatusHistory.objects.create(
            order=order,
            from_status=prev_status,
            to_status=order.status,
            changed_by=actor,
            note=note,
        )
    return order


def _mark_transaction_failed(
    tx: PaymentTransaction,
    *,
    reason: str,
) -> Order:
    """Idempotently record payment failure while keeping order pending/retryable."""
    order = Order.objects.select_for_update().get(id=tx.order_id)
    if tx.status == TransactionStatus.SUCCEEDED:
        return order

    tx.status = TransactionStatus.FAILED
    tx.failure_reason = reason[:255]
    tx.save(update_fields=["status", "failure_reason", "updated_at"])

    if order.payment_status != PaymentStatus.PAID:
        order.payment_status = PaymentStatus.FAILED
        order.save(update_fields=["payment_status", "updated_at"])
    return order


@transaction.atomic
def process_sandbox_payment(
    *, user, transaction_id, action: str
) -> tuple[Order, PaymentTransaction]:
    """Process a server-verified sandbox simulator outcome."""
    if not getattr(settings, "PAYMENT_SANDBOX_MODE", False):
        raise PaymentConfigurationError("Sandbox payment simulator is disabled.")

    tx = get_object_or_404(
        PaymentTransaction.objects.select_for_update().select_related("order"),
        id=transaction_id,
        order__user=user,
        provider=PaymentProvider.SANDBOX_SIMULATOR,
    )

    if action == "succeed":
        if tx.status == TransactionStatus.FAILED:
            raise ValidationError(
                {"action": "Failed transactions cannot be confirmed. Retry payment first."}
            )
        order = _mark_transaction_succeeded(
            tx,
            actor=user,
            note="Payment confirmed via Sandbox Payment Simulator.",
        )
        tx.refresh_from_db()
        return order, tx

    if action == "require_action":
        if tx.status == TransactionStatus.INITIATED:
            tx.status = TransactionStatus.REQUIRES_ACTION
            tx.save(update_fields=["status", "updated_at"])
        return tx.order, tx

    if action == "fail":
        order = _mark_transaction_failed(
            tx,
            reason="Simulated card decline in sandbox test mode.",
        )
        tx.refresh_from_db()
        return order, tx

    raise ValidationError({"action": "Action must be 'succeed', 'fail', or 'require_action'."})


@transaction.atomic
def handle_stripe_webhook(*, payload: bytes, sig_header: str) -> dict:
    """Verify Stripe webhook HMAC signature and apply idempotent order state changes."""
    if not _is_webhook_configured():
        raise PaymentConfigurationError("Stripe webhook secret is not configured.")
    if not sig_header:
        raise ValidationError({"signature": "Missing Stripe-Signature header."})

    try:
        event = stripe.Webhook.construct_event(
            payload=payload,
            sig_header=sig_header,
            secret=settings.STRIPE_WEBHOOK_SECRET,
        )
    except (ValueError, stripe.SignatureVerificationError) as exc:
        raise ValidationError(
            {"signature": "Invalid Stripe webhook payload or signature."}
        ) from exc

    event_dict = event.to_dict() if hasattr(event, "to_dict") else dict(event)
    event_type = event_dict.get("type", "")
    data_object = event_dict.get("data", {}).get("object", {})
    intent_id = data_object.get("id")
    if not intent_id:
        return {"received": True, "processed": False}

    tx = (
        PaymentTransaction.objects.select_for_update()
        .filter(provider=PaymentProvider.STRIPE_SANDBOX, provider_reference=intent_id)
        .first()
    )
    if tx is None:
        return {"received": True, "processed": False}

    if event_type == "payment_intent.succeeded":
        _mark_transaction_succeeded(
            tx,
            note=f"Stripe webhook verified ({event_dict.get('id', 'evt')}).",
        )
        return {"received": True, "processed": True, "status": "PAID"}

    if event_type == "payment_intent.payment_failed":
        last_error = data_object.get("last_payment_error") or {}
        reason = last_error.get("message") or "Stripe payment attempt failed."
        _mark_transaction_failed(tx, reason=reason)
        return {"received": True, "processed": True, "status": "FAILED"}

    return {"received": True, "processed": False}
