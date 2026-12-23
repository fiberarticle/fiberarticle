"""
Billing API: the prices, buying lifetime access or subscribing through
Razorpay, cancelling, and the Razorpay webhook.

These routes are open to every signed-in account, locked or not: they are how
a locked account becomes unlocked. The webhook has no user at all and is
trusted only through Razorpay's signature.
"""

import json
import logging
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

import billing
import subscriptions
from config import get_settings
from db import fetch_one
from security import get_current_claims

logger = logging.getLogger("fiberarticle.billing")

router = APIRouter(prefix="/v1/billing", tags=["billing"])

# How many checkouts one person may open in an hour. Far above what a real
# buyer needs (a failed card, a retry, a second method), low enough that a
# script cannot flood the Razorpay account with orders.
_MAX_ORDERS_PER_HOUR = 12


class Price(BaseModel):
    # Whole rupees.
    #   plan_inr   the plan price
    #   fee_inr    Razorpay's fee, which the buyer pays on top
    #   total_inr  what the buyer is charged
    plan_inr: int
    fee_inr: int
    total_inr: int


class PlanPrice(BaseModel):
    id: Literal["monthly", "yearly"]
    # Whole rupees, everything included.
    price_inr: int


class SubscriptionSummary(BaseModel):
    """The account's monthly or yearly plan, live or over."""

    plan: Literal["monthly", "yearly"]
    # active: renews on its own | past_due: a renewal failed and is being
    # retried | cancelled: open until period_end, then over | ended
    state: Literal["active", "past_due", "cancelled", "ended"]
    price_inr: int
    period_end: datetime
    # Runs this month; empty when no limit applies.
    runs_used: int | None = None
    runs_limit: int | None = None
    runs_reset_at: datetime | None = None


class LedgerRow(BaseModel):
    id: str
    # full_access | subscription_monthly | subscription_yearly
    sku: str = "full_access"
    provider: str
    status: str
    amount: int
    plan_amount: int
    fee_amount: int
    currency: str
    order_id: str | None
    payment_id: str | None
    method: str | None
    livemode: bool
    note: str | None
    # The Microsoft Marketplace subscription a "microsoft" row belongs to.
    ref: str | None = None
    paid_at: datetime | None
    created_at: datetime


class MarketplaceSummary(BaseModel):
    id: str
    name: str | None
    plan_id: str
    status: str
    term_start: datetime | None
    term_end: datetime | None
    auto_renew: bool | None
    is_test: bool
    activated_at: datetime | None


class BillingStatus(BaseModel):
    access: Literal["full", "locked"]
    # admin: role admin, always full | payment: bought it for good |
    # subscription: a monthly or yearly plan | microsoft: a live Microsoft
    # Marketplace subscription | grant: given by an admin | none: locked
    via: Literal["admin", "payment", "subscription", "microsoft", "grant", "none"]
    # Lifetime access.
    price: Price
    plans: list[PlanPrice]
    runs_per_month: int
    subscription: SubscriptionSummary | None = None
    payments_open: bool
    history: list[LedgerRow]
    # Microsoft Marketplace subscriptions activated on this account.
    marketplace: list[MarketplaceSummary] = []


class OrderOut(BaseModel):
    key_id: str
    order_id: str
    # Paise, as Razorpay's checkout expects.
    amount: int
    currency: str
    plan_inr: int
    fee_inr: int
    total_inr: int
    name: str
    email: str
    description: str


class SubscribeIn(BaseModel):
    plan: Literal["monthly", "yearly"]


class SubscribeOut(BaseModel):
    key_id: str
    subscription_id: str
    name: str
    email: str
    description: str


class VerifySubscriptionIn(BaseModel):
    razorpay_subscription_id: str = Field(min_length=6, max_length=64)
    razorpay_payment_id: str = Field(min_length=6, max_length=64)
    razorpay_signature: str = Field(min_length=16, max_length=256)


class VerifyIn(BaseModel):
    razorpay_order_id: str = Field(min_length=6, max_length=64)
    razorpay_payment_id: str = Field(min_length=6, max_length=64)
    razorpay_signature: str = Field(min_length=16, max_length=256)


def _price() -> Price:
    amounts = billing.quote(billing.price_inr())
    return Price(
        plan_inr=amounts["plan"],
        fee_inr=amounts["fee"],
        total_inr=amounts["total"],
    )


async def _subscription(user_id: str, covered: bool) -> SubscriptionSummary | None:
    row = await subscriptions.current(user_id)
    if row is None:
        return None
    if not covered:
        state = "ended"
    elif row["cancel_wanted"] or row["status"] not in ("authenticated", "active", "pending"):
        state = "cancelled"
    elif row["status"] == "pending" or row["period_end"] < datetime.now(timezone.utc):
        state = "past_due"
    else:
        state = "active"
    allowance = await subscriptions.run_allowance(user_id) if covered else None
    return SubscriptionSummary(
        plan=row["plan"],
        state=state,
        price_inr=row["amount"] // 100,
        period_end=row["period_end"],
        runs_used=allowance["used"] if allowance else None,
        runs_limit=allowance["limit"] if allowance else None,
        runs_reset_at=allowance["resets_at"] if allowance else None,
    )


async def _status(claims: dict) -> BillingStatus:
    user_id = claims["sub"]
    is_admin = claims.get("role") == "admin"
    billing.forget_access(user_id)
    access = await billing.access_of(user_id)
    history = await billing.payments_of(user_id)
    microsoft = await billing.marketplace_subscriptions_of(user_id)
    _, covered = await billing.standing(user_id)

    if is_admin:
        via = "admin"
    elif access != "full":
        via = "none"
    elif any(r["status"] == "paid" and r["sku"] == billing.SKU for r in history):
        via = "payment"
    elif any(s["status"] == "Subscribed" for s in microsoft):
        via = "microsoft"
    elif covered:
        via = "subscription"
    else:
        via = "grant"

    return BillingStatus(
        access="full" if is_admin or access == "full" else "locked",
        via=via,
        price=_price(),
        plans=[
            PlanPrice(id=p, price_inr=subscriptions.price_inr(p)) for p in ("monthly", "yearly")
        ],
        runs_per_month=subscriptions.runs_limit(),
        subscription=await _subscription(user_id, covered),
        payments_open=billing.payments_open(),
        history=[LedgerRow(**r) for r in history],
        marketplace=[MarketplaceSummary(**s) for s in microsoft],
    )


@router.get("", response_model=BillingStatus)
async def billing_status(claims: dict = Depends(get_current_claims)) -> BillingStatus:
    return await _status(claims)


async def _limit_checkouts(user_id: str) -> None:
    recent = await fetch_one(
        """
        SELECT (SELECT count(*) FROM payments
                 WHERE user_id = %s AND provider = 'razorpay'
                   AND created_at > now() - interval '1 hour')
             + (SELECT count(*) FROM subscriptions
                 WHERE user_id = %s AND created_at > now() - interval '1 hour') AS n
        """,
        user_id,
        user_id,
    )
    if int(recent["n"]) >= _MAX_ORDERS_PER_HOUR:
        raise HTTPException(
            status_code=429,
            detail="Too many payment attempts in the last hour. Wait a little and try again.",
        )


@router.post("/order", response_model=OrderOut, status_code=201)
async def create_order(claims: dict = Depends(get_current_claims)) -> OrderOut:
    user_id = claims["sub"]
    if claims.get("role") == "admin":
        raise HTTPException(status_code=409, detail="Admin accounts already have full access.")
    billing.forget_access(user_id)
    for_good, covered = await billing.standing(user_id)
    # A subscriber may move to lifetime access; anyone else with access is done.
    if for_good or (await billing.access_of(user_id) == "full" and not covered):
        raise HTTPException(status_code=409, detail="This account already has full access.")
    await _limit_checkouts(user_id)

    user = await fetch_one('SELECT name, email FROM "user" WHERE id = %s', user_id)
    email = (user or {}).get("email") or claims.get("email") or ""
    made = await billing.create_order(user_id, email)
    order = made["order"]
    amounts = made["amounts"]
    return OrderOut(
        key_id=get_settings().razorpay_key_id,
        order_id=order["id"],
        amount=order["amount"],
        currency=order["currency"],
        plan_inr=amounts["plan"],
        fee_inr=amounts["fee"],
        total_inr=amounts["total"],
        name=(user or {}).get("name") or "",
        email=email,
        description="Lifetime access, one-time payment",
    )


@router.post("/verify", response_model=BillingStatus)
async def verify_payment(
    body: VerifyIn, claims: dict = Depends(get_current_claims)
) -> BillingStatus:
    """
    Called by the browser as soon as the checkout reports success.

    The browser's word is not enough on its own: the signature proves the
    order and payment ids came from Razorpay for this key, the order must
    belong to the caller, and the payment is fetched from Razorpay to confirm
    it was really captured for the right amount.
    """
    user_id = claims["sub"]
    if not billing.checkout_signature_ok(
        body.razorpay_order_id, body.razorpay_payment_id, body.razorpay_signature
    ):
        raise HTTPException(status_code=400, detail="The payment could not be verified.")

    row = await fetch_one(
        "SELECT user_id, status FROM payments WHERE order_id = %s", body.razorpay_order_id
    )
    if row is None or row["user_id"] != user_id:
        raise HTTPException(status_code=404, detail="No such order on this account.")

    if row["status"] != "paid":
        payment = await billing.fetch_payment(body.razorpay_payment_id)
        if payment.get("order_id") != body.razorpay_order_id:
            raise HTTPException(status_code=400, detail="The payment is for a different order.")
        payment = await billing.ensure_captured(payment)
        await billing.mark_paid(body.razorpay_order_id, payment)

    return await _status(claims)


@router.post("/subscribe", response_model=SubscribeOut, status_code=201)
async def subscribe(
    body: SubscribeIn, claims: dict = Depends(get_current_claims)
) -> SubscribeOut:
    user_id = claims["sub"]
    if claims.get("role") == "admin":
        raise HTTPException(status_code=409, detail="Admin accounts already have full access.")
    billing.forget_access(user_id)
    _, covered = await billing.standing(user_id)
    # A monthly subscriber may move to the yearly plan. The monthly one keeps
    # running until the yearly one is paid (subscriptions.record_charge).
    moving = body.plan == "yearly" and await billing.finder_standing(user_id) == "monthly"
    if covered and not moving:
        raise HTTPException(
            status_code=409,
            detail=(
                "This account already has a plan. You can choose another one "
                "when the time you have paid for ends."
            ),
        )
    if not moving and await billing.access_of(user_id) == "full":
        raise HTTPException(status_code=409, detail="This account already has full access.")
    await _limit_checkouts(user_id)

    user = await fetch_one('SELECT name, email FROM "user" WHERE id = %s', user_id)
    email = (user or {}).get("email") or claims.get("email") or ""
    # An older plan whose renewal failed must not wake up beside the new one.
    if not moving:
        await subscriptions.replace_lapsed(user_id)
    sub = await subscriptions.create(user_id, email, body.plan)
    return SubscribeOut(
        key_id=get_settings().razorpay_key_id,
        subscription_id=sub["id"],
        name=(user or {}).get("name") or "",
        email=email,
        description=(
            "Monthly plan, renews every month"
            if body.plan == "monthly"
            else "Yearly plan, renews every year"
        ),
    )


@router.post("/subscription/verify", response_model=BillingStatus)
async def verify_subscription(
    body: VerifySubscriptionIn, claims: dict = Depends(get_current_claims)
) -> BillingStatus:
    """The browser reports the first payment of a subscription. Checked the
    same way as /verify: signature, owner, then the payment itself."""
    user_id = claims["sub"]
    if not subscriptions.checkout_signature_ok(
        body.razorpay_payment_id, body.razorpay_subscription_id, body.razorpay_signature
    ):
        raise HTTPException(status_code=400, detail="The payment could not be verified.")
    row = await fetch_one(
        "SELECT user_id FROM subscriptions WHERE id = %s", body.razorpay_subscription_id
    )
    if row is None or row["user_id"] != user_id:
        raise HTTPException(status_code=404, detail="No such subscription on this account.")
    payment = await billing.ensure_captured(
        await billing.fetch_payment(body.razorpay_payment_id)
    )
    sub = await subscriptions.fetch(body.razorpay_subscription_id)
    await subscriptions.record_charge(sub, payment)
    return await _status(claims)


@router.post("/subscription/cancel", response_model=BillingStatus)
async def cancel_subscription(claims: dict = Depends(get_current_claims)) -> BillingStatus:
    """Stop renewing. The features stay open until the paid time ends."""
    await subscriptions.cancel(claims["sub"])
    return await _status(claims)


@router.post("/webhook")
async def razorpay_webhook(request: Request) -> dict:
    """
    Razorpay's server-to-server events. This is what unlocks an account when
    the buyer closed the tab before the browser could call /verify, and what
    takes access back after a refund.

    The raw body is checked against the webhook secret before anything is
    parsed. Anything else is answered 200 and ignored, so Razorpay does not
    keep retrying events this app has no use for.
    """
    raw = await request.body()
    if not billing.webhook_signature_ok(raw, request.headers.get("X-Razorpay-Signature", "")):
        raise HTTPException(status_code=400, detail="Bad signature")

    try:
        event = json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail="Bad JSON")

    kind = event.get("event")
    payload = event.get("payload") or {}
    payment = (payload.get("payment") or {}).get("entity") or {}
    subscription = (payload.get("subscription") or {}).get("entity") or {}

    try:
        if kind == "subscription.charged":
            if subscription.get("id") and payment.get("id"):
                await subscriptions.record_charge(subscription, payment)
        elif (kind or "").startswith("subscription."):
            if subscription.get("id"):
                await subscriptions.note_status(subscription)
        elif kind in ("payment.captured", "order.paid"):
            order_id = payment.get("order_id") or (
                (payload.get("order") or {}).get("entity") or {}
            ).get("id")
            if order_id and payment.get("status") == "captured":
                await billing.mark_paid(order_id, payment)
        elif kind == "payment.failed":
            if payment.get("order_id"):
                await billing.mark_failed(
                    payment["order_id"], payment.get("error_description")
                )
        elif kind == "refund.processed":
            if payment.get("id"):
                await billing.mark_refunded(payment)
    except HTTPException as exc:
        # A mismatch worth a human look, not a retry loop: log and accept.
        logger.error("webhook %s rejected: %s", kind, exc.detail)

    return {"ok": True}
