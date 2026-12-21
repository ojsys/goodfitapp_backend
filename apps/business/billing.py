"""Stripe for business packages (charged only after a featured event is
approved) and the partner plans (pricing set A: Starter $49, Pro $149 a month,
one subscription per account).

Off until STRIPE_SECRET_KEY is set: events are then approved without a
charge ("Approved without billing") and plans are set in the admin.

Card on file: Checkout in setup mode saves a card for off-session charges.
Approval charges it (PaymentIntent, off_session, confirm). Starter starts once
the business is verified and has a card (start_starter). Upgrading to Pro
changes the subscription's price now, prorated; switching back to Starter
changes it without proration, and Pro stays on locally to the period end.
Webhooks keep the account in step.
"""

import hashlib
import hmac
import json
import logging
import time
from datetime import datetime, timezone as dt_tz

import requests
from django.conf import settings

from .models import BusinessAccount

log = logging.getLogger('agf.business')
API = 'https://api.stripe.com/v1'


def configured():
    return bool(settings.STRIPE_SECRET_KEY)


class StripeError(Exception):
    pass


def _call(method, path, data=None, idempotency=None):
    headers = {'Authorization': f'Bearer {settings.STRIPE_SECRET_KEY}'}
    if idempotency:
        headers['Idempotency-Key'] = idempotency
    try:
        r = requests.request(method, f'{API}{path}', data=data, headers=headers, timeout=20)
    except requests.RequestException as e:
        raise StripeError(f'network: {e}')
    body = r.json() if r.content else {}
    if r.status_code >= 400:
        raise StripeError((body.get('error') or {}).get('message') or f'HTTP {r.status_code}')
    return body


def customer(acct):
    if acct.stripe_customer_id:
        return acct.stripe_customer_id
    c = _call('POST', '/customers', {'name': acct.name, 'email': acct.work_email,
                                     'metadata[account]': str(acct.id)}, idempotency=f'customer-{acct.id}')
    acct.stripe_customer_id = c['id']
    acct.save(update_fields=['stripe_customer_id'])
    return c['id']


def card_checkout(acct, return_url):
    s = _call('POST', '/checkout/sessions', {
        'mode': 'setup', 'customer': customer(acct), 'payment_method_types[]': 'card',
        'success_url': f'{return_url}{"&" if "?" in return_url else "?"}card=saved',
        'cancel_url': return_url, 'metadata[account]': str(acct.id), 'metadata[kind]': 'card',
    })
    return s['url']


def price_for(plan):
    price = {'starter': settings.STRIPE_PRICE_STARTER, 'pro': settings.STRIPE_PRICE_PRO}.get(plan, '')
    if not price:
        raise StripeError(f'The {plan.title()} plan price isn’t set up yet.')
    return price


def plan_for(price):
    return 'pro' if price and price == settings.STRIPE_PRICE_PRO else 'starter'


def plan_checkout(acct, plan, return_url):
    """No subscription yet: Checkout in subscription mode for this plan."""
    s = _call('POST', '/checkout/sessions', {
        'mode': 'subscription', 'customer': customer(acct),
        'line_items[0][price]': price_for(plan), 'line_items[0][quantity]': '1',
        'success_url': f'{return_url}{"&" if "?" in return_url else "?"}plan={plan}', 'cancel_url': return_url,
        'metadata[account]': str(acct.id), 'metadata[kind]': 'plan',
        'subscription_data[metadata][account]': str(acct.id),
    })
    return s['url']


def start_starter(acct):
    """Verified with a card on file and no subscription: start Starter."""
    if not (configured() and acct.stripe_payment_method) or acct.stripe_subscription_id or acct.is_house:
        return False
    sub = _call('POST', '/subscriptions', {
        'customer': customer(acct), 'items[0][price]': price_for('starter'),
        'default_payment_method': acct.stripe_payment_method, 'metadata[account]': str(acct.id),
    }, idempotency=f'starter-{acct.id}')
    _apply_subscription(acct, sub)
    return True


def change_plan(acct, plan):
    """Switch the subscription's price: to Pro now (prorated), to Starter from
    the next period (no proration)."""
    if not (configured() and acct.stripe_subscription_id):
        return
    sub = _call('GET', f'/subscriptions/{acct.stripe_subscription_id}')
    item = ((sub.get('items') or {}).get('data') or [{}])[0].get('id')
    _call('POST', f'/subscriptions/{acct.stripe_subscription_id}', {
        'items[0][id]': item, 'items[0][price]': price_for(plan),
        'proration_behavior': 'create_prorations' if plan == 'pro' else 'none',
        'cancel_at_period_end': 'false',
    })


def manage_url(acct, return_url):
    s = _call('POST', '/billing_portal/sessions', {'customer': customer(acct), 'return_url': return_url})
    return s['url']


def card(acct):
    if not (configured() and acct.stripe_payment_method):
        return None
    try:
        pm = _call('GET', f'/payment_methods/{acct.stripe_payment_method}')
    except StripeError:
        return None
    c = pm.get('card') or {}
    return {'brand': (c.get('brand') or 'card').title(), 'last4': c.get('last4', ''),
            'expires': f'{c.get("exp_month", 0):02d}/{str(c.get("exp_year", ""))[-2:]}'}


def charge(acct, cents, description, key):
    """Charge the card on file. Returns (ok, payment intent id)."""
    if not acct.stripe_payment_method:
        return False, None
    try:
        pi = _call('POST', '/payment_intents', {
            'amount': str(cents), 'currency': 'usd', 'customer': customer(acct),
            'payment_method': acct.stripe_payment_method, 'off_session': 'true', 'confirm': 'true',
            'description': description, 'metadata[account]': str(acct.id),
        }, idempotency=key)
    except StripeError as e:
        log.warning('charge failed for account %s: %s', acct.id, e)
        return False, None
    return pi.get('status') == 'succeeded', pi.get('id')


# --------------------------------------------------------------- webhooks

def cancel_subscription(acct, now=False):
    """Stop renewing at the period end, or end it right away (offboarding)."""
    if not (configured() and acct.stripe_subscription_id):
        return
    if now:
        _call('DELETE', f'/subscriptions/{acct.stripe_subscription_id}')
    else:
        _call('POST', f'/subscriptions/{acct.stripe_subscription_id}', {'cancel_at_period_end': 'true'})


def resume_subscription(acct):
    if configured() and acct.stripe_subscription_id:
        _call('POST', f'/subscriptions/{acct.stripe_subscription_id}', {'cancel_at_period_end': 'false'})


def verify(payload, header, tolerance=300):
    """Stripe-Signature: t=..., v1=... (HMAC-SHA256 of "t.payload")."""
    secret = settings.STRIPE_WEBHOOK_SECRET
    if not secret or not header:
        return False
    parts = dict(p.split('=', 1) for p in header.split(',') if '=' in p)
    sigs = [v for k, v in (p.split('=', 1) for p in header.split(',') if '=' in p) if k == 'v1']
    try:
        t = int(parts.get('t', '0'))
    except ValueError:
        return False
    if abs(time.time() - t) > tolerance:
        return False
    want = hmac.new(secret.encode(), f'{t}.'.encode() + payload, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(want, s) for s in sigs)


def _acct(obj):
    meta = obj.get('metadata') or {}
    if meta.get('account'):
        return BusinessAccount.objects.filter(pk=meta['account']).first()
    if obj.get('customer'):
        return BusinessAccount.objects.filter(stripe_customer_id=obj['customer']).first()
    return None


def _apply_subscription(acct, sub):
    status = sub.get('status')
    acct.stripe_subscription_id = sub.get('id', '')
    item = ((sub.get('items') or {}).get('data') or [{}])[0]
    plan = plan_for((item.get('price') or {}).get('id', ''))
    # Switched Pro -> Starter: the price is Starter already, Pro stays on to the period end.
    if plan == 'starter' and acct.plan == 'pro' and acct.plan_cancels:
        plan = 'pro'
    if status in ('active', 'trialing'):
        acct.plan, acct.plan_status = plan, 'active'
    elif status in ('past_due', 'unpaid'):
        acct.plan, acct.plan_status = plan, 'past_due'
    else:
        acct.plan, acct.plan_status = 'starter', 'canceled'
    end = sub.get('current_period_end') or item.get('current_period_end')
    acct.plan_renews_at = datetime.fromtimestamp(end, tz=dt_tz.utc) if end else None
    if not acct.plan_cancels:
        acct.plan_cancels = bool(sub.get('cancel_at_period_end'))
    acct.save(update_fields=['plan', 'plan_status', 'plan_renews_at', 'stripe_subscription_id', 'plan_cancels'])


def handle(event):
    kind, obj = event.get('type', ''), (event.get('data') or {}).get('object') or {}
    acct = _acct(obj)
    if acct is None:
        return
    if kind == 'checkout.session.completed':
        if obj.get('mode') == 'setup' and obj.get('setup_intent'):
            si = _call('GET', f'/setup_intents/{obj["setup_intent"]}')
            pm = si.get('payment_method')
            if pm:
                acct.stripe_payment_method = pm
                acct.save(update_fields=['stripe_payment_method'])
                _call('POST', f'/customers/{customer(acct)}', {'invoice_settings[default_payment_method]': pm})
                if acct.verified:
                    start_starter(acct)  # Starter billing starts once verified
        elif obj.get('mode') == 'subscription' and obj.get('subscription'):
            _apply_subscription(acct, _call('GET', f'/subscriptions/{obj["subscription"]}'))
    elif kind in ('customer.subscription.created', 'customer.subscription.updated', 'customer.subscription.deleted'):
        _apply_subscription(acct, obj)
    elif kind == 'invoice.paid' and obj.get('subscription') and obj.get('amount_paid'):
        from .models import BusinessInvoice
        BusinessInvoice.objects.get_or_create(stripe_id=obj.get('id', ''), defaults={
            'account': acct, 'description': f'{acct.get_plan_display()} plan · monthly',
            'amount_cents': obj['amount_paid'],
            'status': 'paid', 'receipt_url': obj.get('hosted_invoice_url') or '',
            'created_at': datetime.fromtimestamp(obj.get('created') or time.time(), tz=dt_tz.utc)})
    elif kind == 'invoice.payment_failed' and acct.plan in ('starter', 'pro'):
        acct.plan_status = 'past_due'
        acct.save(update_fields=['plan_status'])


def parse(payload):
    return json.loads(payload.decode() or '{}')
