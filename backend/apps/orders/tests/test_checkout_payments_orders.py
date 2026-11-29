"""PostgreSQL integration tests for checkout, concurrency locking, payments, and orders."""

import hashlib
import hmac
import json
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from unittest.mock import patch

import pytest
import stripe
from django.db import connections
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.cart.services import add_item_to_cart
from apps.catalog.models import Category, Product, ProductVariant
from apps.orders.models import Order, OrderStatus, PaymentProvider, PaymentStatus, TransactionStatus
from apps.orders.services import InsufficientStockError, create_order_from_cart

pytestmark = pytest.mark.django_db

SAMPLE_SHIPPING = {
    "full_name": "Alice Carter",
    "phone": "555-0101",
    "line1": "10 Oak Ave",
    "line2": "Suite 4",
    "city": "Austin",
    "state": "TX",
    "postal_code": "78701",
    "country": "US",
}


@pytest.fixture
def api_client() -> APIClient:
    return APIClient()


@pytest.fixture
def shopper() -> User:
    return User.objects.create_user(
        email="buyer@example.com",
        password="StrongPassword!123",
        first_name="Alice",
        last_name="Carter",
    )


@pytest.fixture
def other_shopper() -> User:
    return User.objects.create_user(
        email="other@example.com",
        password="StrongPassword!123",
        first_name="Bob",
        last_name="Stone",
    )


@pytest.fixture
def stocked_variant() -> ProductVariant:
    cat = Category.objects.create(name="Audio", slug="audio")
    prod = Product.objects.create(
        category=cat,
        name="Klang Monitor",
        slug="klang-monitor",
        brand="Klang Acoustics",
        description="Hi-fi reference monitor.",
        base_price=Decimal("200.00"),
    )
    return ProductVariant.objects.create(
        product=prod,
        sku="KLG-01",
        label="Walnut",
        price=Decimal("200.00"),
        stock_qty=4,
        is_default=True,
    )


def _stripe_signature_header(payload_bytes: bytes, secret: str) -> str:
    timestamp = str(int(time.time()))
    signed_payload = f"{timestamp}.".encode() + payload_bytes
    sig = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={sig}"


def test_checkout_preview_and_server_total_computation(api_client, shopper, stocked_variant):
    api_client.force_authenticate(user=shopper)
    add_item_to_cart(user=shopper, variant_id=stocked_variant.id, quantity=1)

    # $200.00 < $250 free-shipping threshold -> $18 shipping + $16 tax = $234.00
    preview = api_client.post(reverse("checkout-preview"))
    assert preview.status_code == 200
    data = preview.json()
    assert data["subtotal"] == "200.00"
    assert data["shipping_cost"] == "18.00"
    assert data["tax_amount"] == "16.00"
    assert data["total_amount"] == "234.00"


def test_order_creation_snapshots_items_ignores_client_totals_and_is_idempotent(
    api_client, shopper, stocked_variant
):
    api_client.force_authenticate(user=shopper)
    add_item_to_cart(user=shopper, variant_id=stocked_variant.id, quantity=2)

    payload = {
        "shipping_address": SAMPLE_SHIPPING,
        "payment_provider": PaymentProvider.SANDBOX_SIMULATOR,
        "total_amount": "1.00",  # Must be ignored by server
        "subtotal": "1.00",
    }
    headers = {"HTTP_IDEMPOTENCY_KEY": "checkout-key-001"}

    resp1 = api_client.post(reverse("order-list-create"), payload, format="json", **headers)
    assert resp1.status_code == 201
    order_data = resp1.json()
    # 2 * $200 = $400 (>= $250 -> $0 shipping), 8% tax = $32 -> $432.00
    assert order_data["subtotal"] == "400.00"
    assert order_data["shipping_cost"] == "0.00"
    assert order_data["tax_amount"] == "32.00"
    assert order_data["total_amount"] == "432.00"
    assert order_data["status"] == OrderStatus.PENDING_PAYMENT

    stocked_variant.refresh_from_db()
    assert stocked_variant.stock_qty == 2

    # Duplicate request with same Idempotency-Key returns same order without decrementing stock
    resp2 = api_client.post(reverse("order-list-create"), payload, format="json", **headers)
    assert resp2.status_code == 200
    assert resp2.json()["order_number"] == order_data["order_number"]
    stocked_variant.refresh_from_db()
    assert stocked_variant.stock_qty == 2

    # Mutate catalog price/name later -> order item snapshot remains immutable
    stocked_variant.price = Decimal("999.00")
    stocked_variant.save()
    stocked_variant.product.name = "Renamed Product"
    stocked_variant.product.save()

    detail = api_client.get(
        reverse("order-detail", kwargs={"order_number": order_data["order_number"]})
    )
    assert detail.status_code == 200
    assert detail.json()["items"][0]["product_name"] == "Klang Monitor"
    assert detail.json()["items"][0]["unit_price"] == "200.00"


def test_sandbox_payment_flow_require_action_fail_retry_and_succeed(
    api_client, shopper, stocked_variant
):
    api_client.force_authenticate(user=shopper)
    add_item_to_cart(user=shopper, variant_id=stocked_variant.id, quantity=1)

    order_resp = api_client.post(
        reverse("order-list-create"),
        {
            "shipping_address": SAMPLE_SHIPPING,
            "payment_provider": PaymentProvider.SANDBOX_SIMULATOR,
        },
        format="json",
    )
    order_number = order_resp.json()["order_number"]
    tx_id = order_resp.json()["transactions"][0]["id"]

    # 3DS / requires_action keeps order pending
    action_resp = api_client.post(
        reverse("payment-sandbox-confirm"),
        {"transaction_id": tx_id, "action": "require_action"},
        format="json",
    )
    assert action_resp.status_code == 200
    assert action_resp.json()["transactions"][0]["status"] == TransactionStatus.REQUIRES_ACTION
    assert action_resp.json()["status"] == OrderStatus.PENDING_PAYMENT

    # Simulated decline marks payment FAILED
    fail_resp = api_client.post(
        reverse("payment-sandbox-confirm"),
        {"transaction_id": tx_id, "action": "fail"},
        format="json",
    )
    assert fail_resp.status_code == 200
    assert fail_resp.json()["payment_status"] == PaymentStatus.FAILED
    assert fail_resp.json()["status"] == OrderStatus.PENDING_PAYMENT

    # Retry payment creates a fresh transaction, then succeed marks order PAID
    retry_resp = api_client.post(
        reverse("order-retry-payment", kwargs={"order_number": order_number}),
        {"payment_provider": PaymentProvider.SANDBOX_SIMULATOR},
        format="json",
    )
    assert retry_resp.status_code == 200
    new_tx_id = retry_resp.json()["transactions"][0]["id"]
    assert new_tx_id != tx_id

    ok_resp = api_client.post(
        reverse("payment-sandbox-confirm"),
        {"transaction_id": new_tx_id, "action": "succeed"},
        format="json",
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["status"] == OrderStatus.PAID
    assert ok_resp.json()["payment_status"] == PaymentStatus.PAID


@override_settings(PAYMENT_SANDBOX_MODE=False, STRIPE_SECRET_KEY="", STRIPE_WEBHOOK_SECRET="")
def test_sandbox_simulator_blocked_and_stripe_unconfigured_behavior(
    api_client, shopper, stocked_variant
):
    api_client.force_authenticate(user=shopper)
    add_item_to_cart(user=shopper, variant_id=stocked_variant.id, quantity=1)

    preview = api_client.post(reverse("checkout-preview"))
    assert preview.status_code == 200
    assert preview.json()["payment_options"] == {
        "sandbox_simulator_enabled": False,
        "stripe_test_configured": False,
    }

    ready = api_client.get(reverse("readiness-check"))
    assert ready.status_code == 200
    assert ready.json()["sandbox_mode"] is False
    assert ready.json()["stripe_configured"] is False

    # Sandbox checkout is blocked and stock must NOT be decremented
    resp = api_client.post(
        reverse("order-list-create"),
        {
            "shipping_address": SAMPLE_SHIPPING,
            "payment_provider": PaymentProvider.SANDBOX_SIMULATOR,
        },
        format="json",
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "PAYMENT_NOT_CONFIGURED"

    # Unconfigured Stripe checkout is blocked cleanly with stock untouched
    stripe_resp = api_client.post(
        reverse("order-list-create"),
        {
            "shipping_address": SAMPLE_SHIPPING,
            "payment_provider": PaymentProvider.STRIPE_SANDBOX,
        },
        format="json",
    )
    assert stripe_resp.status_code == 400
    assert stripe_resp.json()["error"]["code"] == "PAYMENT_NOT_CONFIGURED"
    stocked_variant.refresh_from_db()
    assert stocked_variant.stock_qty == 4
    assert Order.objects.count() == 0

    # Sandbox confirmation endpoint also rejects in production mode
    confirm_resp = api_client.post(
        reverse("payment-sandbox-confirm"),
        {"transaction_id": "00000000-0000-0000-0000-000000000001", "action": "succeed"},
        format="json",
    )
    assert confirm_resp.status_code == 400
    assert confirm_resp.json()["error"]["code"] == "PAYMENT_NOT_CONFIGURED"


@override_settings(
    PAYMENT_SANDBOX_MODE=False,
    STRIPE_SECRET_KEY="sk_test_mock_valid_key",
    STRIPE_WEBHOOK_SECRET="whsec_test_mock_secret",
)
def test_paid_stripe_refund_confirmation_webhook_and_single_stock_restoration(
    api_client, shopper, stocked_variant
):
    admin = User.objects.create_user(
        email="ops@example.com",
        password="StrongPassword!123",
        first_name="Ops",
        last_name="Admin",
        role="ADMIN",
        is_staff=True,
    )
    api_client.force_authenticate(user=shopper)
    add_item_to_cart(user=shopper, variant_id=stocked_variant.id, quantity=2)

    with patch("apps.orders.payments.stripe.PaymentIntent.create") as mock_create:
        mock_create.return_value = stripe.PaymentIntent.construct_from(
            {
                "id": "pi_test_refund_01",
                "object": "payment_intent",
                "client_secret": "pi_test_refund_01_secret",
                "livemode": False,
            },
            "sk_test_mock_valid_key",
        )
        order_resp = api_client.post(
            reverse("order-list-create"),
            {
                "shipping_address": SAMPLE_SHIPPING,
                "payment_provider": PaymentProvider.STRIPE_SANDBOX,
            },
            format="json",
        )
        assert order_resp.status_code == 201
    order_number = order_resp.json()["order_number"]
    stocked_variant.refresh_from_db()
    assert stocked_variant.stock_qty == 2

    # Confirm payment via signed Stripe webhook
    paid_payload = json.dumps(
        {
            "id": "evt_paid_1",
            "type": "payment_intent.succeeded",
            "data": {"object": {"id": "pi_test_refund_01"}},
        }
    ).encode("utf-8")
    assert (
        api_client.post(
            reverse("stripe-webhook"),
            data=paid_payload,
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE=_stripe_signature_header(paid_payload, "whsec_test_mock_secret"),
        ).status_code
        == 200
    )

    # Admin CANNOT blindly mark REFUNDED via PATCH status
    api_client.force_authenticate(user=admin)
    blind_patch = api_client.patch(
        reverse("admin-order-update-status", kwargs={"order_number": order_number}),
        {"status": "REFUNDED"},
        format="json",
    )
    assert blind_patch.status_code == 400

    # If Stripe returns pending refund, order stays in REFUND_PENDING (not prematurely REFUNDED)
    with patch("apps.orders.payments.stripe.Refund.create") as mock_refund:
        mock_refund.return_value = stripe.Refund.construct_from(
            {"id": "re_test_pending_1", "object": "refund", "status": "pending"},
            "sk_test_mock_valid_key",
        )
        refund_resp = api_client.post(
            reverse("admin-order-refund", kwargs={"order_number": order_number}),
            {"note": "Approved return", "restore_stock": True},
            format="json",
        )
        assert refund_resp.status_code == 200
        assert refund_resp.json()["payment_status"] == PaymentStatus.REFUND_PENDING
        assert refund_resp.json()["status"] == OrderStatus.PAID
        assert refund_resp.json()["stock_restored"] is True
        stocked_variant.refresh_from_db()
        assert stocked_variant.stock_qty == 4

    # Signed Stripe charge.refunded webhook transitions order -> REFUNDED without double-restocking
    refunded_payload = json.dumps(
        {
            "id": "evt_refunded_1",
            "type": "charge.refunded",
            "data": {
                "object": {
                    "id": "ch_test_1",
                    "payment_intent": "pi_test_refund_01",
                    "refunded": True,
                    "amount_refunded": 43200,
                    "refunds": {"data": [{"id": "re_test_pending_1", "status": "succeeded"}]},
                }
            },
        }
    ).encode("utf-8")
    sig = _stripe_signature_header(refunded_payload, "whsec_test_mock_secret")
    wh_resp = api_client.post(
        reverse("stripe-webhook"),
        data=refunded_payload,
        content_type="application/json",
        HTTP_STRIPE_SIGNATURE=sig,
    )
    assert wh_resp.status_code == 200
    assert wh_resp.json()["status"] == "REFUNDED"
    stocked_variant.refresh_from_db()
    assert stocked_variant.stock_qty == 4  # restored strictly once

    order_obj = Order.objects.get(order_number=order_number)
    assert order_obj.status == OrderStatus.REFUNDED
    assert order_obj.payment_status == PaymentStatus.REFUNDED
    assert order_obj.stock_restored is True
    assert order_obj.transactions.first().refund_reference == "re_test_pending_1"

    # Calling admin refund again or duplicating webhook does NOT double-restock
    assert (
        api_client.post(
            reverse("admin-order-refund", kwargs={"order_number": order_number}),
            {"restore_stock": True},
            format="json",
        ).status_code
        == 200
    )
    assert (
        api_client.post(
            reverse("stripe-webhook"),
            data=refunded_payload,
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE=sig,
        ).status_code
        == 200
    )
    stocked_variant.refresh_from_db()
    assert stocked_variant.stock_qty == 4


@override_settings(
    STRIPE_SECRET_KEY="sk_test_mock_valid_key",
    STRIPE_WEBHOOK_SECRET="whsec_test_mock_secret",
)
def test_stripe_test_mode_intent_and_webhook_signature_verification(
    api_client, shopper, stocked_variant
):
    api_client.force_authenticate(user=shopper)
    add_item_to_cart(user=shopper, variant_id=stocked_variant.id, quantity=1)

    with patch("apps.orders.payments.stripe.PaymentIntent.create") as mock_create:
        mock_create.return_value = stripe.PaymentIntent.construct_from(
            {
                "id": "pi_test_123456",
                "object": "payment_intent",
                "client_secret": "pi_test_123456_secret_abc",
                "livemode": False,
            },
            "sk_test_mock_valid_key",
        )
        order_resp = api_client.post(
            reverse("order-list-create"),
            {
                "shipping_address": SAMPLE_SHIPPING,
                "payment_provider": PaymentProvider.STRIPE_SANDBOX,
            },
            format="json",
        )
        assert order_resp.status_code == 201
        mock_create.assert_called_once()
        assert mock_create.call_args.kwargs["amount"] == 23400  # $234.00 in cents

    order_number = order_resp.json()["order_number"]

    # Tampered signature must be rejected
    event_payload = {
        "id": "evt_test_1",
        "type": "payment_intent.succeeded",
        "data": {"object": {"id": "pi_test_123456"}},
    }
    raw_body = json.dumps(event_payload).encode("utf-8")

    bad_sig_resp = api_client.post(
        reverse("stripe-webhook"),
        data=raw_body,
        content_type="application/json",
        HTTP_STRIPE_SIGNATURE="t=12345,v1=deadbeef",
    )
    assert bad_sig_resp.status_code == 400
    assert Order.objects.get(order_number=order_number).status == OrderStatus.PENDING_PAYMENT

    # Valid Stripe HMAC signature transitions order to PAID
    valid_sig = _stripe_signature_header(raw_body, "whsec_test_mock_secret")
    good_resp = api_client.post(
        reverse("stripe-webhook"),
        data=raw_body,
        content_type="application/json",
        HTTP_STRIPE_SIGNATURE=valid_sig,
    )
    assert good_resp.status_code == 200
    order = Order.objects.get(order_number=order_number)
    assert order.status == OrderStatus.PAID
    assert order.payment_status == PaymentStatus.PAID

    # Duplicate webhook delivery is idempotent
    dup_resp = api_client.post(
        reverse("stripe-webhook"),
        data=raw_body,
        content_type="application/json",
        HTTP_STRIPE_SIGNATURE=valid_sig,
    )
    assert dup_resp.status_code == 200
    assert order.status_history.count() == 2


def test_order_idor_and_cancel_restores_stock_once(
    api_client, shopper, other_shopper, stocked_variant
):
    api_client.force_authenticate(user=shopper)
    add_item_to_cart(user=shopper, variant_id=stocked_variant.id, quantity=2)

    order_resp = api_client.post(
        reverse("order-list-create"),
        {
            "shipping_address": SAMPLE_SHIPPING,
            "payment_provider": PaymentProvider.SANDBOX_SIMULATOR,
        },
        format="json",
    )
    order_number = order_resp.json()["order_number"]
    stocked_variant.refresh_from_db()
    assert stocked_variant.stock_qty == 2

    # Other user cannot inspect or cancel
    api_client.force_authenticate(user=other_shopper)
    assert (
        api_client.get(reverse("order-detail", kwargs={"order_number": order_number})).status_code
        == 404
    )
    assert (
        api_client.post(reverse("order-cancel", kwargs={"order_number": order_number})).status_code
        == 404
    )

    # Owner cancels -> stock restored atomically once
    api_client.force_authenticate(user=shopper)
    cancel1 = api_client.post(reverse("order-cancel", kwargs={"order_number": order_number}))
    assert cancel1.status_code == 200
    assert cancel1.json()["status"] == OrderStatus.CANCELLED
    stocked_variant.refresh_from_db()
    assert stocked_variant.stock_qty == 4

    # Second cancel is idempotent and does not double-restock
    cancel2 = api_client.post(reverse("order-cancel", kwargs={"order_number": order_number}))
    assert cancel2.status_code == 200
    stocked_variant.refresh_from_db()
    assert stocked_variant.stock_qty == 4


@pytest.mark.django_db(transaction=True)
def test_concurrent_checkout_prevents_stock_overselling():
    cat = Category.objects.create(name="Concurrent", slug="concurrent")
    prod = Product.objects.create(
        category=cat,
        name="Limited Edition",
        slug="limited-edition",
        description="Single unit test.",
        base_price=Decimal("300.00"),
    )
    variant = ProductVariant.objects.create(
        product=prod,
        sku="LIM-01",
        label="Unique",
        price=Decimal("300.00"),
        stock_qty=1,
        is_default=True,
    )
    u1 = User.objects.create_user(
        email="race1@example.com", password="StrongPassword!123", first_name="R1", last_name="User"
    )
    u2 = User.objects.create_user(
        email="race2@example.com", password="StrongPassword!123", first_name="R2", last_name="User"
    )
    add_item_to_cart(user=u1, variant_id=variant.id, quantity=1)
    add_item_to_cart(user=u2, variant_id=variant.id, quantity=1)

    def attempt_checkout(user: User) -> str:
        connections.close_all()
        try:
            order, _ = create_order_from_cart(
                user=user,
                shipping_data=SAMPLE_SHIPPING,
                payment_provider=PaymentProvider.SANDBOX_SIMULATOR,
            )
            return f"OK:{order.order_number}"
        except InsufficientStockError:
            return "CONFLICT"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt_checkout, [u1, u2]))

    assert sorted(results)[0] == "CONFLICT"
    assert sorted(results)[1].startswith("OK:")
    variant.refresh_from_db()
    assert variant.stock_qty == 0
    assert Order.objects.count() == 1


@override_settings(
    PAYMENT_SANDBOX_MODE=False,
    STRIPE_SECRET_KEY="sk_test_mock_valid_key",
    STRIPE_WEBHOOK_SECRET="whsec_test_mock_secret",
)
def test_stripe_client_secret_scoped_to_owner_and_cleared_after_completion(
    api_client, shopper, other_shopper, stocked_variant
):
    admin = User.objects.create_user(
        email="ops-secret-check@example.com",
        password="StrongPassword!123",
        first_name="Ops",
        last_name="Admin",
        role="ADMIN",
        is_staff=True,
    )
    api_client.force_authenticate(user=shopper)
    add_item_to_cart(user=shopper, variant_id=stocked_variant.id, quantity=1)

    with patch("apps.orders.payments.stripe.PaymentIntent.create") as mock_create:
        mock_create.return_value = stripe.PaymentIntent.construct_from(
            {
                "id": "pi_test_scoped_01",
                "object": "payment_intent",
                "client_secret": "pi_test_scoped_01_secret_xyz",
                "livemode": False,
            },
            "sk_test_mock_valid_key",
        )
        create_resp = api_client.post(
            reverse("order-list-create"),
            {
                "shipping_address": SAMPLE_SHIPPING,
                "payment_provider": PaymentProvider.STRIPE_SANDBOX,
            },
            format="json",
        )
        assert create_resp.status_code == 201
        created_data = create_resp.json()
        assert created_data["transactions"][0]["client_secret"] == "pi_test_scoped_01_secret_xyz"

    order_number = created_data["order_number"]

    # Owner list endpoint omits transactions / client_secret
    owner_list = api_client.get(reverse("order-list-create"))
    assert owner_list.status_code == 200
    assert "transactions" not in owner_list.json()["results"][0]

    # Owner detail exposes client_secret while INITIATED + PENDING_PAYMENT
    owner_detail = api_client.get(reverse("order-detail", kwargs={"order_number": order_number}))
    assert owner_detail.status_code == 200
    assert owner_detail.json()["transactions"][0]["client_secret"] == "pi_test_scoped_01_secret_xyz"

    # Another customer cannot read, cancel, or retry payment on the owner's order
    api_client.force_authenticate(user=other_shopper)
    other_list = api_client.get(reverse("order-list-create"))
    assert other_list.status_code == 200
    assert other_list.json()["results"] == []
    assert (
        api_client.get(reverse("order-detail", kwargs={"order_number": order_number})).status_code
        == 404
    )
    assert (
        api_client.post(
            reverse("order-retry-payment", kwargs={"order_number": order_number}),
            {"payment_provider": PaymentProvider.STRIPE_SANDBOX},
            format="json",
        ).status_code
        == 404
    )
    assert (
        api_client.post(reverse("order-cancel", kwargs={"order_number": order_number})).status_code
        == 404
    )

    # Admin order detail also omits buyer client_secret
    api_client.force_authenticate(user=admin)
    admin_detail = api_client.get(
        reverse("admin-order-detail", kwargs={"order_number": order_number})
    )
    assert admin_detail.status_code == 200
    assert "client_secret" not in admin_detail.json()["transactions"][0]

    # Verified webhook marks order PAID -> client_secret is no longer returned to anyone
    paid_payload = json.dumps(
        {
            "id": "evt_scoped_paid_1",
            "type": "payment_intent.succeeded",
            "data": {"object": {"id": "pi_test_scoped_01"}},
        }
    ).encode("utf-8")
    assert (
        api_client.post(
            reverse("stripe-webhook"),
            data=paid_payload,
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE=_stripe_signature_header(paid_payload, "whsec_test_mock_secret"),
        ).status_code
        == 200
    )

    api_client.force_authenticate(user=shopper)
    paid_detail = api_client.get(reverse("order-detail", kwargs={"order_number": order_number}))
    assert paid_detail.status_code == 200
    assert paid_detail.json()["status"] == OrderStatus.PAID
    assert paid_detail.json()["transactions"][0]["client_secret"] == ""


@override_settings(
    CORS_ALLOW_ALL_ORIGINS=False,
    CORS_ALLOWED_ORIGINS=["https://shopsphere-storefront-coral.vercel.app"],
)
def test_orders_cors_preflight_allows_idempotency_key_header(api_client):
    storefront_origin = "https://shopsphere-storefront-coral.vercel.app"
    preflight = api_client.options(
        reverse("order-list-create"),
        HTTP_ORIGIN=storefront_origin,
        HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
        HTTP_ACCESS_CONTROL_REQUEST_HEADERS="authorization,content-type,idempotency-key",
    )

    assert preflight.status_code == 200
    assert preflight["Access-Control-Allow-Origin"] == storefront_origin
    assert preflight["Access-Control-Allow-Credentials"] == "true"

    allowed_headers = {
        h.strip().lower() for h in preflight["Access-Control-Allow-Headers"].split(",")
    }
    assert {"authorization", "content-type", "idempotency-key"}.issubset(allowed_headers)

    blocked = api_client.options(
        reverse("order-list-create"),
        HTTP_ORIGIN="https://evil.example.com",
        HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
        HTTP_ACCESS_CONTROL_REQUEST_HEADERS="authorization,content-type,idempotency-key",
    )
    assert "Access-Control-Allow-Origin" not in blocked


@override_settings(
    PAYMENT_SANDBOX_MODE=False,
    STRIPE_SECRET_KEY="sk_test_mock_valid_key",
    STRIPE_WEBHOOK_SECRET="whsec_test_mock_secret",
)
def test_stripe_sdk_payment_intent_and_refund_resource_conversion(
    api_client, shopper, stocked_variant
):
    admin = User.objects.create_user(
        email="ops-sdk-check@example.com",
        password="StrongPassword!123",
        first_name="Ops",
        last_name="Admin",
        role="ADMIN",
        is_staff=True,
    )
    api_client.force_authenticate(user=shopper)
    add_item_to_cart(user=shopper, variant_id=stocked_variant.id, quantity=1)

    with patch("apps.orders.payments.stripe.PaymentIntent.create") as mock_create:
        mock_create.return_value = stripe.PaymentIntent.construct_from(
            {
                "id": "pi_test_sdk_obj_1",
                "object": "payment_intent",
                "client_secret": "pi_test_sdk_obj_1_secret",
                "livemode": False,
            },
            "sk_test_mock_valid_key",
        )
        order_resp = api_client.post(
            reverse("order-list-create"),
            {
                "shipping_address": {**SAMPLE_SHIPPING, "country": "IN"},
                "payment_provider": PaymentProvider.STRIPE_SANDBOX,
            },
            headers={"Idempotency-Key": "sdk-resource-check-1"},
            format="json",
        )

    assert order_resp.status_code == 201
    order_data = order_resp.json()
    tx_data = order_data["transactions"][0]
    assert tx_data["provider_reference"] == "pi_test_sdk_obj_1"
    assert tx_data["client_secret"] == "pi_test_sdk_obj_1_secret"

    order = Order.objects.get(order_number=order_data["order_number"])
    assert order.transactions.first().metadata == {"livemode": False}

    paid_payload = json.dumps(
        {
            "id": "evt_sdk_paid_1",
            "type": "payment_intent.succeeded",
            "data": {"object": {"id": "pi_test_sdk_obj_1"}},
        }
    ).encode("utf-8")
    assert (
        api_client.post(
            reverse("stripe-webhook"),
            data=paid_payload,
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE=_stripe_signature_header(paid_payload, "whsec_test_mock_secret"),
        ).status_code
        == 200
    )

    api_client.force_authenticate(user=admin)
    with patch("apps.orders.payments.stripe.Refund.create") as mock_refund:
        mock_refund.return_value = stripe.Refund.construct_from(
            {"id": "re_test_sdk_1", "object": "refund", "status": "succeeded"},
            "sk_test_mock_valid_key",
        )
        refund_resp = api_client.post(
            reverse("admin-order-refund", kwargs={"order_number": order.order_number}),
            {"note": "Verified SDK Refund resource", "restore_stock": True},
            format="json",
        )

    assert refund_resp.status_code == 200
    refund_body = refund_resp.json()
    assert refund_body["status"] == OrderStatus.REFUNDED
    assert refund_body["payment_status"] == PaymentStatus.REFUNDED
    assert refund_body["transactions"][0]["refund_reference"] == "re_test_sdk_1"
    stocked_variant.refresh_from_db()
    assert stocked_variant.stock_qty == 4
