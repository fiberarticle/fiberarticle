"""
Monthly and yearly subscriptions, billed by Razorpay.

Full access can be bought once for good (billing.py) or by subscription. Both
open the same features through the same switch, "user".access. This module
owns the subscription side: Razorpay's plans and subscriptions, what each
charge pays for, cancelling, and the monthly limit on runs.

How long a subscriber may use the app is decided by money received and by
nothing else. Every charge writes a row to the payments ledger and moves
period_end to the end of the time it paid for. A status word from Razorpay
never extends access; a missed renewal simply lets period_end pass.

  record_charge   a charge went through (browser, webhook or reconcile)
  note_status     Razorpay reports a new status without a charge
  cancel          the subscriber cancels: Razorpay stops at once, and access
                  stays until period_end
  sweep           every few minutes: stop what must be stopped, pick up
                  charges the webhook missed, lock accounts whose time is over

cancel_wanted marks a subscription that must not bill again (cancelled,
replaced by a lifetime purchase, account deleted, access removed by an
admin). It is saved before Razorpay is asked, and sweep() keeps asking until
Razorpay agrees, so a network failure can never leave someone being billed.
"""

import asyncio
import calendar
import hashlib
import hmac
import logging
import time
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

import billing
import telemetry
from config import get_settings
from db import execute, fetch_all, fetch_one, get_pool

logger = logging.getLogger("fiberarticle.subscriptions")

# How often each plan is charged, and for how many charges at most. Razorpay
# needs an end; ten years is far enough to never matter.
_PERIOD = {"monthly": "monthly", "yearly": "yearly"}
_MONTHS = {"monthly": 1, "yearly": 12}
_TOTAL_COUNT = {"monthly": 120, "yearly": 10}
_LABEL = {"monthly": "Monthly plan", "yearly": "Yearly plan"}

# Razorpay's states in which it may still charge.
BILLING_STATUSES = ("authenticated", "active", "pending", "halted", "paused")

# And those in which it never will again.
_OVER = ("cancelled", "completed", "expired")

_SWEEP_EVERY_SECONDS = 10 * 60


# ---------------------------------------------------------------- plans


def price_inr(plan: str) -> int:
    s = get_settings()
    return s.subscription_monthly_inr if plan == "monthly" else s.subscription_yearly_inr


def runs_limit() -> int:
    return get_settings().subscription_runs_per_month


async def _razorpay_plan(plan: str) -> str:
    """
    Razorpay's id for a plan at today's price, made the first time it is
    needed. A Razorpay plan's amount can never change, so a new price gets a
    new plan, and people already subscribed stay on the price they accepted.
    """
    amount = price_inr(plan) * 100
    livemode = billing.livemode()
    row = await fetch_one(
        "SELECT id FROM razorpay_plans WHERE plan = %s AND amount = %s AND livemode = %s",
        plan,
        amount,
        livemode,
    )
    if row:
        return row["id"]
    made = await billing._razorpay(
        "POST",
        "/plans",
        {
            "period": _PERIOD[plan],
            "interval": 1,
            "item": {
                "name": f"Fiberarticle {_LABEL[plan].lower()}",
                "amount": amount,
                "currency": "INR",
            },
            "notes": {"sku": f"subscription_{plan}"},
        },
    )
    await execute(
        """
        INSERT INTO razorpay_plans (id, plan, amount, livemode) VALUES (%s, %s, %s, %s)
        ON CONFLICT DO NOTHING
        """,
        made["id"],
        plan,
        amount,
        livemode,
    )
    return made["id"]


# ---------------------------------------------------------------- subscribing


async def create(user_id: str, email: str | None, plan: str) -> dict:
    """A Razorpay subscription waiting for its first payment."""
    plan_id = await _razorpay_plan(plan)
    sub = await billing._razorpay(
        "POST",
        "/subscriptions",
        {
            "plan_id": plan_id,
            "total_count": _TOTAL_COUNT[plan],
            "quantity": 1,
            "customer_notify": 1,
            # An abandoned checkout cannot be paid days later by surprise.
            "expire_by": int(time.time()) + 24 * 3600,
            "notes": {
                "product": f"Fiberarticle {_LABEL[plan].lower()}",
                "sku": f"subscription_{plan}",
                "user_id": user_id,
                "email": email or "",
            },
        },
    )
    await execute(
        """
        INSERT INTO subscriptions (id, user_id, email, plan, plan_id, status, amount, livemode)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        sub["id"],
        user_id,
        email,
        plan,
        plan_id,
        sub.get("status") or "created",
        price_inr(plan) * 100,
        billing.livemode(),
    )
    return sub


def checkout_signature_ok(payment_id: str, subscription_id: str, signature: str) -> bool:
    """For subscriptions Razorpay signs the payment id first, unlike orders."""
    secret = get_settings().razorpay_key_secret
    if not secret or not signature:
        return False
    expected = hmac.new(
        secret.encode(), f"{payment_id}|{subscription_id}".encode(), hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


async def fetch(subscription_id: str) -> dict:
    return await billing._razorpay("GET", f"/subscriptions/{subscription_id}")


# ---------------------------------------------------------------- charges


def _when(value) -> datetime | None:
    return datetime.fromtimestamp(int(value), timezone.utc) if value else None


def add_months(start: datetime, months: int) -> datetime:
    """The same day some months later, or the month's last day if it is short."""
    index = start.month - 1 + months
    year, month = start.year + index // 12, index % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return start.replace(year=year, month=month, day=day)


def _paid_period(
    plan: str, sub: dict, payment: dict, start: datetime | None, end: datetime | None
) -> tuple[datetime, datetime]:
    """The time a charge pays for: as Razorpay states it, or counted from the
    payment when Razorpay has not caught up with its own charge yet."""
    paid_at = _when(payment.get("created_at")) or datetime.now(timezone.utc)
    start = start or _when(sub.get("current_start"))
    end = end or _when(sub.get("current_end"))
    if start is None or end is None or end <= paid_at:
        return paid_at, add_months(paid_at, _MONTHS[plan])
    return start, end


async def record_charge(
    sub: dict,
    payment: dict,
    start: datetime | None = None,
    end: datetime | None = None,
) -> bool:
    """
    A subscription charge went through: put it in the ledger, extend the paid
    time and open the features. Every route a charge can arrive by ends here,
    so it is idempotent: the payment id is unique, and only the first call for
    it changes anything. Returns whether this call was the first.
    """
    if payment.get("status") != "captured":
        return False
    async with get_pool().connection() as conn:
        async with conn.transaction():
            cur = await conn.execute(
                "SELECT * FROM subscriptions WHERE id = %s FOR UPDATE", (sub.get("id"),)
            )
            row = await cur.fetchone()
            if row is None:
                logger.warning("charge %s is for an unknown subscription", payment.get("id"))
                return False
            user_id = row["user_id"]
            if (
                int(payment.get("amount") or 0) < row["amount"]
                or payment.get("currency") != "INR"
            ):
                logger.error(
                    "charge %s of %s %s does not match subscription %s",
                    payment.get("id"),
                    payment.get("amount"),
                    payment.get("currency"),
                    row["id"],
                )
                return False
            cur = await conn.execute(
                'SELECT access FROM "user" WHERE id = %s FOR UPDATE', (user_id,)
            )
            owner = await cur.fetchone()
            # Two checkouts paid in two tabs, or a subscription paid for on an
            # account that already has lifetime access. The money was taken,
            # so it is recorded and flagged for a refund, and this
            # subscription is stopped before it bills again. A monthly plan
            # does not count against a yearly one: that is someone moving up,
            # and it is the monthly plan that stops.
            cur = await conn.execute(
                """
                SELECT 1 FROM subscriptions
                 WHERE user_id = %s AND id <> %s AND status = 'active'
                   AND period_end > now()
                   AND NOT (plan = 'monthly' AND %s = 'yearly')
                 LIMIT 1
                """,
                (user_id, row["id"], row["plan"]),
            )
            doubled = await cur.fetchone() is not None
            covered = doubled or await billing.entitled_for_good(conn, user_id)
            first = row["period_end"] is None
            note = None
            if first and covered:
                note = "Paid while this account already had access. Refund this payment from the Razorpay dashboard."
                logger.error("duplicate subscription %s by user %s", row["id"], user_id)
            cur = await conn.execute(
                """
                INSERT INTO payments
                    (user_id, email, sku, provider, status, amount, plan_amount,
                     currency, payment_id, method, livemode, note, ref, paid_at)
                VALUES (%s, %s, %s, 'razorpay', 'paid', %s, %s, 'INR', %s, %s, %s, %s, %s, now())
                ON CONFLICT (payment_id) DO NOTHING
             RETURNING id
                """,
                (
                    user_id,
                    row["email"],
                    f"subscription_{row['plan']}",
                    payment["amount"],
                    row["amount"],
                    payment["id"],
                    payment.get("method"),
                    row["livemode"],
                    note,
                    row["id"],
                ),
            )
            ledger = await cur.fetchone()
            if ledger is None:
                return False
            start, end = _paid_period(row["plan"], sub, payment, start, end)
            # A charge on a subscription already cancelled here still counts
            # as paid time, but it must stop billing.
            unwanted = row["cancel_wanted"] or owner is None or (first and covered)
            await conn.execute(
                """
                UPDATE subscriptions
                   SET status = %s,
                       period_start = CASE WHEN period_end IS NULL OR %s > period_end
                                           THEN %s ELSE period_start END,
                       period_end = GREATEST(COALESCE(period_end, %s), %s),
                       cancel_wanted = %s,
                       updated_at = now()
                 WHERE id = %s
                """,
                (
                    # Razorpay can still say "created" for a moment after the charge.
                    "active" if sub.get("status") in (None, "created") else sub["status"],
                    end,
                    start,
                    end,
                    end,
                    unwanted,
                    row["id"],
                ),
            )
            await conn.execute(
                'UPDATE "user" SET access = %s, "updatedAt" = now() WHERE id = %s',
                ("full", user_id),
            )
            replaced = 0
            if row["plan"] == "yearly" and not unwanted:
                cur = await conn.execute(
                    """
                    UPDATE subscriptions SET cancel_wanted = true, updated_at = now()
                     WHERE user_id = %s AND plan = 'monthly' AND NOT cancel_wanted
                       AND status = ANY(%s)
                    """,
                    (user_id, list(BILLING_STATUSES)),
                )
                replaced = cur.rowcount
    billing.forget_access(user_id)
    if unwanted or replaced:
        stop_unwanted_later()
    if note is None and owner is not None:
        billing._send_access_email_later(str(ledger["id"]))
    telemetry.capture(
        str(user_id),
        "subscription charged",
        {
            "plan": row["plan"],
            "amount_inr": payment["amount"] / 100,
            "method": payment.get("method"),
            "first": first,
            "livemode": row["livemode"],
        },
    )
    return True


async def note_status(sub: dict) -> None:
    """Razorpay reports a status with no money attached: a failed renewal
    (pending), retries given up (halted), or the end (cancelled, completed).
    Access is then whatever the paid time still allows."""
    row = await fetch_one(
        """
        UPDATE subscriptions SET status = %s, updated_at = now()
         WHERE id = %s AND status NOT IN ('cancelled', 'completed', 'expired')
     RETURNING user_id
        """,
        sub.get("status"),
        sub.get("id"),
    )
    if row:
        await billing.lock_if_over(row["user_id"])


async def sync(subscription_id: str) -> None:
    """Ask Razorpay about one subscription and record any charge that never
    reached us."""
    sub = await fetch(subscription_id)
    invoices = await billing._razorpay("GET", f"/invoices?subscription_id={subscription_id}")
    for invoice in reversed(invoices.get("items") or []):
        payment_id = invoice.get("payment_id")
        if invoice.get("status") != "paid" or not payment_id:
            continue
        if await fetch_one("SELECT 1 FROM payments WHERE payment_id = %s", payment_id):
            continue
        payment = await billing.fetch_payment(payment_id)
        await record_charge(
            sub, payment, _when(invoice.get("billing_start")), _when(invoice.get("billing_end"))
        )
    await note_status(sub)


# ---------------------------------------------------------------- stopping


async def current(user_id: str) -> dict | None:
    """The subscription that matters for this account: the one with the most
    paid time. None for someone who never paid for one."""
    return await fetch_one(
        """
        SELECT * FROM subscriptions
         WHERE user_id = %s AND period_end IS NOT NULL
         ORDER BY period_end DESC
         LIMIT 1
        """,
        user_id,
    )


async def cancel(user_id: str) -> None:
    """The subscriber cancels. Nothing is charged again from this moment, and
    the features stay open until the end of the time already paid for."""
    async with get_pool().connection() as conn:
        cur = await conn.execute(
            """
            UPDATE subscriptions SET cancel_wanted = true, updated_at = now()
             WHERE user_id = %s AND status = ANY(%s)
            """,
            (user_id, list(BILLING_STATUSES)),
        )
        if not cur.rowcount:
            raise HTTPException(status_code=409, detail="There is no subscription to cancel.")
    await stop_unwanted(user_id)


async def replace_lapsed(user_id: str) -> None:
    """Someone whose plan has run out is subscribing again: the old one, which
    Razorpay may still be trying to charge, is stopped."""
    await execute(
        """
        UPDATE subscriptions SET cancel_wanted = true, updated_at = now()
         WHERE user_id = %s AND status = ANY(%s)
        """,
        user_id,
        list(BILLING_STATUSES),
    )
    await stop_unwanted(user_id)


async def stop_unwanted(user_id: str | None = None) -> None:
    """Cancel at Razorpay every subscription marked cancel_wanted. One that
    fails stays marked and is tried again by the next sweep."""
    rows = await fetch_all(
        """
        SELECT id, user_id FROM subscriptions
         WHERE cancel_wanted AND status = ANY(%s)
           AND (%s::text IS NULL OR user_id = %s)
        """,
        list(BILLING_STATUSES),
        user_id,
        user_id,
    )
    for row in rows:
        try:
            sub = await fetch(row["id"])
            if sub.get("status") not in _OVER:
                sub = await billing._razorpay(
                    "POST", f"/subscriptions/{row['id']}/cancel", {"cancel_at_cycle_end": 0}
                )
            await note_status(sub)
        except Exception:
            logger.exception("could not cancel subscription %s yet", row["id"])


_tasks: set[asyncio.Task] = set()


def stop_unwanted_later(user_id: str | None = None) -> None:
    task = asyncio.create_task(stop_unwanted(user_id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


# ---------------------------------------------------------------- sweep


async def sweep() -> None:
    await stop_unwanted()
    # Due for renewal, or opened a short while ago and possibly paid with the
    # browser closed: ask Razorpay before deciding anything.
    due = await fetch_all(
        """
        SELECT id FROM subscriptions
         WHERE livemode = %s
           AND ((status = ANY(%s) AND period_end < now())
             OR (status = 'created'
                 AND created_at BETWEEN now() - interval '70 minutes'
                                    AND now() - interval '10 minutes'))
         ORDER BY updated_at
         LIMIT 100
        """,
        billing.livemode(),
        list(BILLING_STATUSES),
    )
    for row in due:
        try:
            await sync(row["id"])
        except Exception:
            logger.exception("could not sync subscription %s", row["id"])
    over = await fetch_all(
        """
        SELECT DISTINCT s.user_id FROM subscriptions s
          JOIN "user" u ON u.id = s.user_id
         WHERE u.access = 'full' AND s.period_end < now()
        """
    )
    for row in over:
        await billing.lock_if_over(row["user_id"])


async def sweep_loop() -> None:
    await asyncio.sleep(30)
    while True:
        try:
            await sweep()
        except Exception:
            logger.exception("subscription sweep failed")
        await asyncio.sleep(_SWEEP_EVERY_SECONDS)


# ---------------------------------------------------------------- monthly runs


def _run_window(period_start: datetime, now: datetime) -> tuple[datetime, datetime]:
    """The subscription month now falls in, counted from the day the paid
    period began. A yearly plan gets a fresh allowance every month too."""
    months = 0
    while add_months(period_start, months + 1) <= now:
        months += 1
    return add_months(period_start, months), add_months(period_start, months + 1)


async def run_allowance(user_id: str, conn=None) -> dict | None:
    """Runs used and allowed this month, or None when no limit applies
    (lifetime access, Microsoft Marketplace, an admin grant, admins, and
    everyone who runs their own model: their key or their computer pays)."""
    if conn is None:
        async with get_pool().connection() as own:
            return await run_allowance(user_id, own)
    cur = await conn.execute('SELECT role FROM "user" WHERE id = %s', (user_id,))
    owner = await cur.fetchone()
    if (owner or {}).get("role") == "admin" or await billing.entitled_for_good(conn, user_id):
        return None
    cur = await conn.execute("SELECT mode FROM llm_config WHERE user_id = %s", (user_id,))
    config = await cur.fetchone()
    if config and config["mode"] in ("byok", "local"):
        return None
    cur = await conn.execute(
        """
        SELECT period_start FROM subscriptions
         WHERE user_id = %s AND period_end IS NOT NULL
         ORDER BY period_end DESC LIMIT 1
        """,
        (user_id,),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    start, resets_at = _run_window(row["period_start"], datetime.now(timezone.utc))
    cur = await conn.execute(
        "SELECT count(*) AS n FROM run_usage WHERE user_id = %s AND created_at >= %s",
        (user_id, start),
    )
    used = int((await cur.fetchone())["n"])
    return {"used": used, "limit": runs_limit(), "resets_at": resets_at}


async def claim_run(user_id: str) -> int | None:
    """
    Take one run from this month's allowance, or refuse with 429 when it is
    used up. Counted in its own table, because a run can be deleted and the
    count must not go back. Returns the claim, so it can be given back if the
    run could not be started; None when no limit applies.
    """
    async with get_pool().connection() as conn:
        async with conn.transaction():
            # One at a time per account, so parallel requests cannot all see
            # the last free run.
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtext(%s))", (f"runs:{user_id}",)
            )
            allowance = await run_allowance(user_id, conn)
            if allowance is None:
                return None
            if allowance["used"] >= allowance["limit"]:
                resets = allowance["resets_at"].astimezone(timezone(timedelta(hours=5, minutes=30)))
                raise HTTPException(
                    status_code=429,
                    detail=(
                        f"You have used all {allowance['limit']} research tasks of this month. "
                        f"Your next {allowance['limit']} open on {resets.day} {resets:%B}. "
                        "Lifetime access has no monthly limit."
                    ),
                )
            cur = await conn.execute(
                "INSERT INTO run_usage (user_id) VALUES (%s) RETURNING id", (user_id,)
            )
            return (await cur.fetchone())["id"]


async def release_run(claim: int | None) -> None:
    if claim is not None:
        await execute("DELETE FROM run_usage WHERE id = %s", claim)
