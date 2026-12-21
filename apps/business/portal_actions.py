"""Every change the business portal can make, checked on the server.

POST /api/business/portal/do/<action>/ with a JSON body. The answer is the
fresh portal state (portal_state.build) plus an optional `message`, or an
error {code, message} with the HTTP status.

Checked on every request, whatever the front end shows:
- signed in, on the account's team, and the account isn't discontinued;
- nothing changes while the house account is in View as partner;
- the role's permission (owners always have every permission);
- plan rules: Partner allows 4 featured events a month (services.submit) and
  only Partner and house accounts can start a club;
- charges happen only on approval (services.approve);
- admin tools (verify, approve, send back, offboard, reactivate, View as
  partner) are for the house account's owners and admins only.
"""

from datetime import datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.events.models import Event
from apps.social.models import Announcement, Club, ClubGoal, ClubMembership

from . import billing
from . import portal_state as ps
from . import services as svc
from .models import BusinessAccount, BusinessInvoice, BusinessMember, FeaturedPlacement, TeamInvite

Denied = svc.Denied
REASONS = ['Asked to leave', 'Broke the Featured Events Policy', 'Broke the Community Guidelines',
           'Unpaid balance', 'Not a real or eligible business', 'Something else']


class Ctx:
    def __init__(self, request, acct, access):
        self.request, self.user, self.acct, self.a = request, request.user, acct, access

    def tz(self):
        from apps.users.age_gate import safe_zone
        return safe_zone(self.data_tz or self.user.timezone or 'America/New_York')

    data_tz = None


def _s(d, k, n=200):
    v = d.get(k)
    return v.strip()[:n] if isinstance(v, str) else ''


def _start(ctx, d):
    try:
        return datetime.fromisoformat(f'{d.get("date")}T{d.get("time") or "09:00"}').replace(tzinfo=ctx.tz())
    except (TypeError, ValueError):
        raise Denied('date', 'Pick a date and start time.', 400)


def _event(ctx, eid, kind=None):
    """An event on the signed-in account (club event or featured)."""
    try:
        eid = int(eid)
    except (TypeError, ValueError):
        raise Denied('not_found', 'No such event.', 404)
    acct = ctx.acct
    q = Event.objects.filter(pk=eid).filter(
        **({'placement__account': acct} if kind == 'featured' else {})).select_related('placement')
    e = q.first()
    if e is None:
        raise Denied('not_found', 'That event isn’t on this account.', 404)
    is_featured = FeaturedPlacement.objects.filter(event=e).exists()
    if kind == 'club' and (is_featured or not acct.club_id or e.club_id != acct.club_id):
        raise Denied('not_found', 'That event isn’t on this account.', 404)
    if kind is None and not (is_featured and e.placement.account_id == acct.id) and \
            not (acct.club_id and e.club_id == acct.club_id):
        raise Denied('not_found', 'That event isn’t on this account.', 404)
    return e


def _partner(ctx, pid):
    try:
        p = BusinessAccount.objects.select_related('club').get(pk=int(pid), is_house=False)
    except (TypeError, ValueError, BusinessAccount.DoesNotExist):
        raise Denied('not_found', 'That business isn’t on A Good Fit.', 404)
    return p


def _house_log(ctx, text):
    svc.log(ctx.acct, ctx.user, text)


# ------------------------------------------------------------- profile

def profile_save(ctx, d):
    if not (ctx.a.role in ('owner', 'admin') or ctx.a.can('edit_club')):
        raise Denied('forbidden', 'Only owners and admins can edit the profile.')
    a = ctx.acct
    name = _s(d, 'name', 120)
    if len(name) < 2:
        raise Denied('name', 'Add a business name.', 400)
    a.name, a.address, a.website, a.work_email = name, _s(d, 'address'), _s(d, 'web'), _s(d, 'email', 254)
    if d.get('category') in ps.CATEGORY_KEY:
        a.category = ps.CATEGORY_KEY[d['category']]
    a.save()
    svc.log(a, ctx.user, 'updated the business profile')
    return 'Profile saved'


def notif_set(ctx, d):
    key = d.get('key')
    if key not in ps.NOTIF_DEFAULT:
        raise Denied('key', 'Unknown setting.', 400)
    a = ctx.acct
    prefs = dict(a.notif_prefs or {})
    mine = dict(ps.NOTIF_DEFAULT, **prefs.get(str(ctx.user.id), {}))
    mine[key] = bool(d.get('on'))
    prefs[str(ctx.user.id)] = mine
    a.notif_prefs = prefs
    a.save(update_fields=['notif_prefs'])


# ------------------------------------------------------------- featured

def featured_save(ctx, d):
    hoods = [h for h in (d.get('hoods') or []) if isinstance(h, str)]
    if d.get('submit') and not hoods:
        raise Denied('hoods', 'Pick at least one neighborhood.', 400)
    pkg = d.get('pkg') or 'spotlight'
    if ctx.acct.is_house or pkg == 'house':
        pkg = 'partner' if ctx.acct.is_house else 'spotlight'
    data = {'title': d.get('title'), 'date': d.get('date'), 'time': d.get('time'), 'timezone': d.get('timezone'),
            'location': d.get('place'), 'description': d.get('details'), 'package': pkg, 'neighborhoods': hoods,
            'interests': [ps.INTEREST_KEY.get(i, i) for i in (d.get('interests') or [])]}
    placement = None
    if d.get('id'):
        placement = _event(ctx, d['id'], 'featured').placement
    if placement is not None and placement.status == 'in_review':
        placement.status = 'draft'  # edited while in review: back to draft until sent again
    if pkg == 'partner' and not ctx.acct.partner:
        raise Denied('partner_required', 'Included featured events are part of Partner Pro.', 402)
    p = svc.save_draft(ctx.a, data, placement)
    if placement is None:
        svc.log(ctx.acct, ctx.user, f'saved a draft, {p.event.title}')
    if d.get('submit'):
        try:
            svc.submit(ctx.a, p)
        except Denied as e:
            e.extra['draft'] = str(p.event_id)
            raise
        return {'message': 'Submitted for review', 'id': str(p.event_id)}
    return {'message': 'Draft saved', 'id': str(p.event_id)}


def featured_withdraw(ctx, d):
    p = _event(ctx, d.get('id'), 'featured').placement
    if p.status != 'in_review':
        raise Denied('state', 'Only events in review can be withdrawn.', 409)
    p.status = 'draft'
    p.save(update_fields=['status'])
    svc.log(ctx.acct, ctx.user, f'withdrew {p.event.title} from review')
    return 'Withdrawn. It’s back in your drafts.'


def featured_delete(ctx, d):
    e = _event(ctx, d.get('id'), 'featured')
    if e.placement.status not in ('draft', 'rejected'):
        raise Denied('locked', 'Only drafts can be deleted.', 409)
    title = e.title
    e.delete()
    svc.log(ctx.acct, ctx.user, f'deleted the draft {title}')
    return 'Draft deleted'


# ----------------------------------------------------------------- club

def club_start(ctx, d):
    a = ctx.acct
    if a.club_id:
        raise Denied('has_club', 'You already run a club.', 409)
    # V2: both partner tiers can run a club, once the business is verified.
    if not a.verified:
        raise Denied('verify_first', 'You can start a club once your business is verified.', 409)
    name = _s(d, 'name', 120)
    desc = _s(d, 'description', 2000)
    if len(name) < 3:
        raise Denied('name', 'Give your club a name.', 400)
    if len(desc) <= 10:
        raise Denied('description', 'Tell members what the club is about.', 400)
    activity = d.get('activity') if d.get('activity') in ps.ACTIVITIES else 'Ride'
    interest = {'Ride': 'cycling', 'Run': 'running', 'Walk': 'walking', 'Yoga': 'yoga', 'Pilates': 'pilates',
                'Strength': 'strength'}[activity]
    now = timezone.now()
    with transaction.atomic():
        club = Club.objects.create(
            name=name, initials=ps.initials_of(name)[:3], color=ps.color_for(a.name), description=desc,
            activity=activity, meeting_spot=_s(d, 'meetingSpot', 120), interests=[interest],
            location=', '.join(a.address.split(',')[-2:]).strip()[:80] if a.address else '',
            founded_year=now.year, is_house=a.is_house, owner=ctx.user, tagline=f'{activity} club',
            permissions=a.permissions or {})
        for bm in BusinessMember.objects.filter(account=a):
            ClubMembership.objects.update_or_create(club=club, user=bm.user, defaults={'role': bm.role})
        if not BusinessMember.objects.filter(account=a, user=ctx.user).exists():
            ClubMembership.objects.update_or_create(club=club, user=ctx.user, defaults={'role': ctx.a.role or 'owner'})
        start = timezone.localtime(now).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        ClubGoal.objects.create(club=club, title='Club miles this month', target_m=100 * ps.MILE,
                                starts_at=start, ends_at=(start + timedelta(days=32)).replace(day=1))
        a.club = club
        a.save(update_fields=['club'])
        svc.log(a, ctx.user, f'started the club {name}')
    return f'{name} is live in the app'


def _club(ctx):
    if not ctx.acct.club_id:
        raise Denied('no_club', 'Start your club first.', 404)
    return ctx.acct.club


def club_save(ctx, d):
    c = _club(ctx)
    name = _s(d, 'name', 120)
    if name:
        c.name = name
    c.description, c.meeting_spot = _s(d, 'description', 2000), _s(d, 'meetingSpot', 120)
    if d.get('activity') in ps.ACTIVITIES:
        c.activity = d['activity']
    c.save()
    try:
        target = max(1, int(d.get('goalTarget') or 0))
    except (TypeError, ValueError):
        target = None
    label = _s(d, 'goalLabel', 80)
    now = timezone.now()
    g = ClubGoal.objects.filter(club=c, starts_at__lte=now, ends_at__gt=now).first()
    if g is None and (label or target):
        start = timezone.localtime(now).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        g = ClubGoal(club=c, title='Club miles this month', target_m=100 * ps.MILE, starts_at=start,
                     ends_at=(start + timedelta(days=32)).replace(day=1))
    if g is not None:
        g.title = label or g.title
        if target:
            g.target_m = target * ps.MILE
        g.save()
    svc.log(ctx.acct, ctx.user, 'updated the club page')
    return 'Club page updated'


def club_announce(ctx, d):
    c = _club(ctx)
    text = _s(d, 'text', 280)
    Announcement.objects.filter(club=c, pinned=True).update(pinned=False)
    if text:
        Announcement.objects.create(club=c, author=ctx.user, text=text, pinned=True)  # notifies members
    svc.log(ctx.acct, ctx.user, 'posted an announcement' if text else 'removed the pinned announcement')
    return 'Announcement pinned. Members will get a notification.' if text else 'Announcement removed'


def clubevent_save(ctx, d):
    from apps.events.models import EventRSVP
    c = _club(ctx)
    title = _s(d, 'title')
    if len(title) < 3:
        raise Denied('title', 'Name the event.', 400)
    start = _start(ctx, d)
    if start <= timezone.now():
        raise Denied('date', 'Pick a future date and time.', 400)
    place = _s(d, 'place')
    if len(place) < 3:
        raise Denied('place', 'Add where people meet.', 400)
    leader = None
    if d.get('leaderId'):
        leader = ClubMembership.objects.filter(club=c, user_id=d['leaderId'],
                                               role__in=ClubMembership.TEAM_ROLES).select_related('user').first()
        if leader is None:
            raise Denied('leader', 'The ride leader has to be on your team.', 400)
        leader = leader.user
    dist = None
    raw = (_s(d, 'distance', 20) or '').lower().replace('mi', '').replace('km', '').strip()
    try:
        dist = float(raw) * (1000 if 'km' in (d.get('distance') or '').lower() else ps.MILE) if raw else None
    except ValueError:
        raise Denied('distance', 'Write the distance like 12 mi.', 400)
    try:
        cap = int(d['capacity']) if str(d.get('capacity') or '').strip() else None
    except (TypeError, ValueError):
        cap = None
    activity = d.get('activity') if d.get('activity') in ps.ACTIVITIES else (c.activity or 'Ride')
    fields = dict(title=title, description=_s(d, 'details', 2000), start_time=start, location_name=place,
                  location_address=place, route_name=_s(d, 'route', 120), distance_m=dist,
                  pace=_s(d, 'pace', 40), no_drop=bool(d.get('noDrop')), max_attendees=cap or None,
                  leader=leader, activity_type=activity.lower(), host_name=c.name)
    if d.get('id'):
        e = _event(ctx, d['id'], 'club')
        if e.is_cancelled or e.start_time < timezone.now():
            raise Denied('locked', 'Past and canceled events can’t be edited.', 409)
        for k, v in fields.items():
            setattr(e, k, v)
        e.save()  # members going are told about time and place changes
        svc.log(ctx.acct, ctx.user, f'edited {title}')
        return {'message': 'Changes saved. Everyone going was updated.', 'id': str(e.id)}
    with transaction.atomic():
        e = Event.objects.create(kind='club', club=c, host=ctx.user, vibe='Social', who_can_join='anyone',
                                 is_active=True, **fields)
        if leader:
            EventRSVP.objects.get_or_create(event=e, user=leader, defaults={'status': 'going'})
    svc.log(ctx.acct, ctx.user, f'created {title}')
    return {'message': f'{title} is on the club calendar', 'id': str(e.id)}


def event_cancel(ctx, d):
    e = _event(ctx, d.get('id'), 'club')
    if e.is_cancelled:
        raise Denied('state', 'Already canceled.', 409)
    e.is_cancelled = True
    e.save()  # members going get a notification
    svc.log(ctx.acct, ctx.user, f'canceled {e.title}')
    return f'{e.title} canceled. Everyone going was notified.'


# ---------------------------------------------------- suggestions, flags

def suggestion(ctx, d):
    action = d.get('action')
    try:
        sid = int(d.get('id'))
    except (TypeError, ValueError):
        raise Denied('not_found', 'That suggestion is gone.', 404)
    if action == 'message':
        return svc.message_member(ctx.a, sid)['message']
    card = svc.decide_suggestion(ctx.a, sid, action)
    first = card['member']['first_name'] or 'They'
    return {'approve': f'Approved. {card["title"]} is on the club calendar.',
            'decline': f'Declined. {first} got a kind note.',
            'undo': 'Undone. It’s back in the queue.'}[action]


def flag(ctx, d):
    try:
        fid = int(d.get('id'))
    except (TypeError, ValueError):
        raise Denied('not_found', 'Not found.', 404)
    return svc.decide_flag(ctx.a, fid, 'rename' if d.get('action') == 'rename' else 'allow')['message']


# ----------------------------------------------------------------- team

def _pro_team(ctx):
    """Team roles are a Partner Pro feature: on Starter only the owner signs in."""
    if not ctx.acct.partner:
        raise Denied('pro_required', 'Team roles are part of Partner Pro. On Starter, only the owner signs in.', 402)


def team_invite(ctx, d):
    _pro_team(ctx)
    role = ps.ROLE_KEY.get(d.get('role'))
    if not ctx.acct.club_id:
        raise Denied('no_club', 'Team invites arrive in the member’s A Good Fit app through your club. '
                     'Start a club to add people.', 409)
    try:
        uid = int(d.get('userId'))
    except (TypeError, ValueError):
        raise Denied('user', 'Pick someone to invite.', 400)
    inv = svc.invite(ctx.a, uid, role)
    return f'Invite sent to {ps.uname(inv.user)}. They’ll get it in the app.'


def team_role(ctx, d):
    _pro_team(ctx)
    role = ps.ROLE_KEY.get(d.get('role'))
    try:
        uid = int(d.get('id'))
    except (TypeError, ValueError):
        raise Denied('not_found', 'Not on the team.', 404)
    if ctx.acct.club_id:
        svc.set_role(ctx.a, uid, role)
    else:
        ctx.a.need('manage_team')
        if role not in svc.EDITABLE_ROLES:
            raise Denied('role', 'Pick a role.', 400)
        bm = BusinessMember.objects.filter(account=ctx.acct, user_id=uid).select_related('user').first()
        if bm is None or bm.role == 'owner' or uid == ctx.user.id:
            raise Denied('owner', 'That role can’t be changed here.', 409)
        bm.role = role
        bm.save(update_fields=['role'])
        svc.log(ctx.acct, ctx.user, f'made {ps.uname(bm.user)} {d.get("role", "").lower()}')
    return None


def team_remove(ctx, d):
    try:
        uid = int(d.get('id'))
    except (TypeError, ValueError):
        raise Denied('not_found', 'Not on the team.', 404)
    if ctx.acct.club_id:
        svc.remove(ctx.a, uid)
    else:
        ctx.a.need('manage_team')
        bm = BusinessMember.objects.filter(account=ctx.acct, user_id=uid).select_related('user').first()
        if bm is None or bm.role == 'owner' or uid == ctx.user.id:
            raise Denied('owner', 'Owners can’t be removed here. Contact us.', 409)
        bm.delete()
        svc.log(ctx.acct, ctx.user, f'removed {ps.uname(bm.user)} from the team')
    BusinessMember.objects.filter(account=ctx.acct, user_id=uid).exclude(role='owner').delete()
    return None


def team_grid(ctx, d):
    if ctx.a.role != 'owner':
        raise Denied('forbidden', 'Only owners can change what each role can do.')
    role = ps.ROLE_KEY.get(d.get('role'))
    perm = ps.PERM.get(d.get('perm'))
    if role not in svc.EDITABLE_ROLES or perm is None:
        raise Denied('grid', 'Unknown permission.', 400)
    if perm == 'manage_billing':
        raise Denied('billing', 'Only owners manage billing.', 409)
    on = bool(d.get('on'))
    if ctx.acct.club_id:
        svc.set_grid(ctx.a, role, perm, on)
        return None
    a = ctx.acct
    g = {r: list(v) for r, v in (a.permissions or {}).items()}
    cur = set(g.get(role, ClubMembership.DEFAULT_PERMISSIONS.get(role, [])))
    (cur.add if on else cur.discard)(perm)
    g[role] = [p for p in ClubMembership.PERMISSIONS if p in cur]
    a.permissions = g
    a.save(update_fields=['permissions'])
    svc.log(a, ctx.user, f'{"let" if on else "stopped"} {d.get("role", "").lower()}s '
                         f'{dict(svc.PERM_ROWS)[perm].lower()}')
    return None


def people(ctx, q):
    """Members to invite (names and neighborhood only)."""
    if not ctx.acct.club_id:
        return []
    return svc.search_members(ctx.a, q)


# -------------------------------------------------------------- billing

def _return_url(d):
    ret = d.get('returnUrl') or ''
    if not ret.startswith(('https://', 'http://localhost', 'http://127.0.0.1')):
        raise Denied('return_url', 'Bad return link.', 400)
    return ret


def billing_upgrade(ctx, d):
    """Starter -> Pro (or keep Pro after switching to Starter)."""
    a = ctx.acct
    if a.is_house:
        raise Denied('house', 'The house account has no billing.', 409)
    if a.partner and a.plan_cancels:
        if billing.configured():
            billing.change_plan(a, 'pro')
        a.plan_cancels = False
        a.save(update_fields=['plan_cancels'])
        svc.log(a, ctx.user, 'kept Partner Pro')
        return 'You’re staying on Pro.'
    if a.partner:
        raise Denied('state', 'You’re already on Pro.', 409)
    if not a.verified:
        raise Denied('verify_first', 'You can upgrade once your business is verified.', 409)
    limit = FeaturedPlacement.PARTNER_EVENTS_A_MONTH
    if billing.configured():
        if a.stripe_subscription_id:
            billing.change_plan(a, 'pro')
        else:
            return {'redirect': billing.plan_checkout(a, 'pro', _return_url(d))}
    elif not ctx.request_settings.BUSINESS_TEST_BILLING:
        raise Denied('stripe_off', 'Online billing isn’t switched on yet. We’ll set up your plan for you.', 409)
    now = timezone.now()
    a.plan, a.plan_status, a.plan_cancels = 'pro', 'active', False
    a.plan_renews_at = a.plan_renews_at or now + timedelta(days=30)
    a.save(update_fields=['plan', 'plan_status', 'plan_cancels', 'plan_renews_at'])
    if not billing.configured():
        BusinessInvoice.objects.create(account=a, description='Pro plan · monthly',
                                       amount_cents=ps.PRO_MONTHLY * 100, status='not_billed')
    svc.log(a, ctx.user, 'upgraded to Partner Pro')
    return f'You’re on Pro. {limit} featured events a month are included.'


def billing_downgrade(ctx, d):
    """Pro -> Starter at the end of the period (Pro stays on until then)."""
    a = ctx.acct
    if not a.partner or a.is_house:
        raise Denied('state', 'You’re not on Pro.', 409)
    billing.change_plan(a, 'starter')
    a.plan_cancels = True
    a.save(update_fields=['plan_cancels'])
    svc.log(a, ctx.user, 'switched to Partner Starter')
    end = timezone.localtime(a.plan_renews_at) if a.plan_renews_at else None
    return f'Switched. Pro features stay on until {end:%b} {end.day}.' if end else 'Switched.'


def billing_card(ctx, d):
    if not billing.configured():
        raise Denied('stripe_off', 'Online billing isn’t switched on yet.', 409)
    url = (billing.manage_url if ctx.acct.stripe_payment_method else billing.card_checkout)(ctx.acct, _return_url(d))
    return {'redirect': url}


# --------------------------------------------------------- house admin

def admin_verify(ctx, d):
    p = _partner(ctx, d.get('id'))
    if p.offboarded:
        raise Denied('offboarded', 'Reactivate this partner first.', 409)
    p.status, p.verified_at, p.review_note = 'verified', timezone.now(), ''
    p.save(update_fields=['status', 'verified_at', 'review_note'])
    _start_starter(p)
    svc.log(p, ctx.user, f'verified {p.name}', as_house=True)
    _house_log(ctx, f'verified {p.name}')
    svc._email(p, f'{p.name} is verified', f'{p.name} is verified on A Good Fit for Business. Featured events you '
               'submit can now be approved.')
    return f'{p.name} is verified'


def _start_starter(p):
    """Pricing set A: Starter billing starts once the business is verified.
    With Stripe: subscribes now if a card is on file (else when one is added).
    Without: the plan runs from today ("Not billed" in test billing)."""
    if p.is_house or p.paying:
        return
    p.plan = 'pro' if p.plan == 'pro' else 'starter'
    if billing.configured():
        try:
            billing.start_starter(p)
        except billing.StripeError as e:
            svc.log(p, None, f'could not start Starter billing: {e}'[:200], as_house=True)
        return
    p.plan_status, p.plan_renews_at = 'active', timezone.now() + timedelta(days=30)
    p.save(update_fields=['plan', 'plan_status', 'plan_renews_at'])
    if settings.BUSINESS_TEST_BILLING:
        BusinessInvoice.objects.create(account=p, description=f'{p.get_plan_display()} plan · monthly',
                                       amount_cents=ps.plan_monthly(p) * 100, status='not_billed')


def _placement_for_review(ctx, d):
    try:
        e = Event.objects.select_related('placement', 'placement__account').get(pk=int(d.get('id')))
        return e.placement
    except (TypeError, ValueError, Event.DoesNotExist, FeaturedPlacement.DoesNotExist):
        raise Denied('not_found', 'No such featured event.', 404)


def admin_approve(ctx, d):
    p = _placement_for_review(ctx, d)
    svc.approve(p, ctx.user)
    if p.account_id != ctx.acct.id:
        _house_log(ctx, f'approved {p.event.title} from {p.account.name}')
    return f'{p.event.title} is approved'


def admin_sendback(ctx, d):
    p = _placement_for_review(ctx, d)
    note = _s(d, 'note', 300)
    if len(note) < 5:
        raise Denied('note', 'Say what needs to change.', 400)
    svc.reject(p, ctx.user, note)
    _house_log(ctx, f'sent {p.event.title} back to {p.account.name}')
    return f'Sent back to {p.account.name}'


def admin_offboard(ctx, d):
    p = _partner(ctx, d.get('id'))
    if p.offboarded:
        raise Denied('state', 'Already offboarded.', 409)
    reason = d.get('reason')
    note = _s(d, 'note', 2000)
    if reason not in REASONS:
        raise Denied('reason', 'Pick a reason.', 400)
    if reason == 'Something else' and len(note) < 4:
        raise Denied('note', 'Add a note.', 400)
    now = timezone.now()
    try:
        billing.cancel_subscription(p, now=True)
    except billing.StripeError as e:
        svc.log(p, ctx.user, f'could not cancel the Stripe subscription: {e}'[:200], as_house=True)
    with transaction.atomic():
        p.offboarded_at, p.offboard_reason, p.offboard_note = now, reason, note
        p.session_epoch += 1  # signs out every portal session on this account
        if p.plan in ('starter', 'pro'):
            p.plan, p.plan_status = 'starter', 'canceled'
        p.plan_cancels, p.plan_renews_at = False, None
        p.save()
        # Live, scheduled and in-review featured events end; members going are notified.
        for fp in p.placements.filter(status__in=('in_review', 'approved')).select_related('event'):
            if fp.status == 'approved' and fp.ends_at and fp.ends_at <= now:
                continue
            fp.status, fp.ended_by_offboard = 'cancelled', True
            fp.save(update_fields=['status', 'ended_by_offboard'])
            if fp.event.start_time > now and not fp.event.is_cancelled:
                fp.event.is_cancelled = True
                fp.event.save()
        if p.club_id:
            for e in Event.objects.filter(club_id=p.club_id, start_time__gt=now, is_cancelled=False):
                e.is_cancelled = True
                e.save()
            Club.objects.filter(pk=p.club_id).update(hidden=True)
            TeamInvite.objects.filter(club_id=p.club_id, status='pending').update(status='cancelled')
        svc.log(p, ctx.user, f'discontinued {p.name}: {reason.lower()}', as_house=True)
        _house_log(ctx, f'discontinued {p.name}: {reason.lower()}')
    svc._email(p, f'{p.name} is no longer on A Good Fit for Business',
               f'{p.name} has been discontinued on A Good Fit for Business. Its events have ended and there are no '
               'more charges. If you think this is a mistake, reply to this email and our team will take a look.')
    return f'{p.name} was offboarded'


def admin_reactivate(ctx, d):
    p = _partner(ctx, d.get('id'))
    if not p.offboarded:
        raise Denied('state', 'This partner is active.', 409)
    p.offboarded_at, p.offboard_reason, p.offboard_note = None, '', ''
    # Back on Starter (a Pro account comes back as Starter); billing starts
    # again as at verification.
    p.plan, p.plan_status, p.plan_cancels, p.plan_renews_at = 'starter', '', False, None
    p.save()
    if p.verified:
        _start_starter(p)
    if p.club_id:
        Club.objects.filter(pk=p.club_id).update(hidden=False)
    svc.log(p, ctx.user, f'reactivated {p.name}', as_house=True)
    _house_log(ctx, f'reactivated {p.name}')
    return f'{p.name} is active again'


def viewas_start(ctx, d):
    p = _partner(ctx, d.get('id'))
    if p.offboarded:
        raise Denied('offboarded', 'Offboarded partners can’t be viewed.', 409)
    ctx.request.session['agf_view_as'] = p.id
    svc.log(p, ctx.user, 'viewed your portal for support (read-only)', as_house=True)
    _house_log(ctx, f'viewed {p.name}’s portal for support')
    return None


def viewas_exit(ctx, d):
    ctx.request.session.pop('agf_view_as', None)
    return None


# ------------------------------------------------------------ dispatch

# action: (handler, permission, who)  who: None = the account's team, 'admin' = house owners and admins
ACTIONS = {
    'profile.save': (profile_save, None, None),
    'notif.set': (notif_set, None, None),
    'featured.save': (featured_save, 'feature_events', None),
    'featured.withdraw': (featured_withdraw, 'feature_events', None),
    'featured.delete': (featured_delete, 'feature_events', None),
    'club.start': (club_start, 'edit_club', None),
    'club.save': (club_save, 'edit_club', None),
    'club.announce': (club_announce, 'post_announcements', None),
    'clubevent.save': (clubevent_save, 'create_events', None),
    'event.cancel': (event_cancel, 'create_events', None),
    'suggestion': (suggestion, 'approve_suggestions', None),
    'flag': (flag, 'moderate', None),
    'team.invite': (team_invite, 'manage_team', None),
    'team.role': (team_role, 'manage_team', None),
    'team.remove': (team_remove, 'manage_team', None),
    'team.grid': (team_grid, None, None),
    'billing.upgrade': (billing_upgrade, 'manage_billing', None),
    'billing.downgrade': (billing_downgrade, 'manage_billing', None),
    'billing.card': (billing_card, 'manage_billing', None),
    'admin.verify': (admin_verify, None, 'admin'),
    'admin.approve': (admin_approve, None, 'admin'),
    'admin.sendback': (admin_sendback, None, 'admin'),
    'admin.offboard': (admin_offboard, None, 'admin'),
    'admin.reactivate': (admin_reactivate, None, 'admin'),
    'viewas.start': (viewas_start, None, 'admin'),
    'viewas.exit': (viewas_exit, None, 'house'),
}


def is_admin(acct, access):
    return acct.is_house and (access.role in ('owner', 'admin') or access.user.is_staff)


def run(request, name, data):
    """Returns the handler's result (None, a message, or a dict)."""
    from django.conf import settings
    if name not in ACTIONS:
        raise Denied('action', 'Unknown action.', 404)
    acct, access = ps.current(request)
    if acct is None:
        raise Denied('signed_out', 'Please log in again.', 401)
    if acct.offboarded:
        raise Denied('offboarded', f'{acct.name} is no longer on A Good Fit for Business.', 403)
    handler, perm, who = ACTIONS[name]
    if who == 'house' and not acct.is_house:
        raise Denied('forbidden', 'Only GoodCo can do this.', 403)
    if ps.viewing(request, acct) is not None and name != 'viewas.exit':
        raise Denied('read_only', 'Read-only. You’re viewing this portal as GoodCo.', 403)
    if who == 'admin' and not is_admin(acct, access):
        raise Denied('forbidden', 'Only GoodCo’s owners and admins can do this.', 403)
    if perm:
        access.need(perm)
    ctx = Ctx(request, acct, access)
    ctx.data_tz = data.get('timezone') if isinstance(data.get('timezone'), str) else None
    ctx.request_settings = settings
    return handler(ctx, data)
