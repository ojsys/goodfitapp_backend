"""The business portal's data, built on the server for one signed-in person.

The portal front end (portal/src) renders from one snapshot shaped like its
`State` type (portal/src/types.ts). Everything in it is scoped here, so a
partner's browser only ever receives that partner's own data:

- A partner gets its own account, club, events, team, activity, invoices,
  suggestions and name flags.
- The GoodCo house account (super admin) also gets every partner's account,
  events (counts only), team and invoices, for Partners and platform
  analytics.
- In "View as partner" the house gets that partner's snapshot, marked
  read-only (the action endpoint refuses every write while it's on).

Member data is counts and percentages only. Audience breakdowns hide groups
under MIN_GROUP and wait for MIN_GROUP RSVPs; no member names, ages, dating
status or health data ever leave the server. A member's first name reaches
a business only if they chose to share it at check-in.
"""

from collections import Counter, defaultdict
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import logout
from django.db.models import Count, Q
from django.utils import timezone

from apps.events.models import Event, EventRSVP
from apps.social.models import Announcement, ClubGoal, ClubMembership, ClubTeamLog, RideSuggestion

from . import billing
from . import services as svc
from .models import (BusinessAccount, BusinessInvoice, BusinessLog, BusinessMember, FeaturedImpression,
                     FeaturedPlacement, NameFlag, TeamInvite)

VERSION = 4
MILE = 1609.344
# Pricing set A (dollars a month).
STARTER_MONTHLY = BusinessAccount.PLAN_PRICES['starter'] // 100
PRO_MONTHLY = BusinessAccount.PLAN_PRICES['pro'] // 100


def plan_monthly(a):
    return BusinessAccount.PLAN_PRICES.get(a.plan, 0) // 100
ROLE_LABEL = {'owner': 'Owner', 'admin': 'Admin', 'organizer': 'Organizer', 'ride_leader': 'Ride leader'}
ROLE_KEY = {v: k for k, v in ROLE_LABEL.items()}
# Portal permission ids <-> the club permission grid.
PERM = {'create': 'create_events', 'approve': 'approve_suggestions', 'announce': 'post_announcements',
        'moderate': 'moderate', 'editClub': 'edit_club', 'feature': 'feature_events', 'data': 'see_event_data',
        'team': 'manage_team', 'billing': 'manage_billing'}
CATEGORY_LABEL = dict(BusinessAccount.CATEGORIES)
CATEGORY_KEY = {v: k for k, v in CATEGORY_LABEL.items()}
PORTAL_INTERESTS = ['yoga', 'pilates', 'running', 'cycling', 'walking', 'strength']
INTEREST_KEY = {svc.INTEREST_LABELS[k]: k for k in svc.INTEREST_LABELS}
ACTIVITIES = ['Ride', 'Run', 'Walk', 'Yoga', 'Pilates', 'Strength']
NOTIF_DEFAULT = {'review': True, 'suggestions': True, 'weekly': True, 'billing': True}
AVATAR_COLORS = ['#5E7233', '#6E8046', '#A65F2E', '#5E7A78', '#8A5C46', '#7D6224', '#31391B']
AGF = {'who': 'A Good Fit', 'initials': 'GF', 'color': '#5E7233'}


def color_for(seed):
    """Same pick as the front end's colorFor()."""
    h = 0
    for ch in seed or '?':
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    return AVATAR_COLORS[h % len(AVATAR_COLORS)]


def initials_of(name):
    parts = (name or '').split()
    if not parts:
        return '?'
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


def iso(dt):
    return dt.isoformat() if dt else None


def ucolor(u):
    return (u.avatar_color if u and u.avatar_color else None) or color_for(uname(u))


def uname(u):
    return (u.full_name or u.first_name or u.email.split('@')[0]).strip() if u else 'Someone'


# ---------------------------------------------------------------- session

def current(request):
    """(account, access) for the signed-in person, or (None, None).

    One business per login: no account switcher. Someone on the house team
    signs in to the house account. A session from before the account was
    discontinued (session_epoch bumped) is signed out."""
    user = request.user
    if not user.is_authenticated:
        return None, None
    accts = svc.accounts_for(user)
    if not accts:
        return None, None
    by_id = {a.id: a for a in accts}
    acct = by_id.get(request.session.get('agf_acct')) or next((a for a in accts if a.is_house), accts[0])
    epoch = request.session.get('agf_epoch')
    if epoch is not None and epoch != acct.session_epoch and request.session.get('agf_acct') == acct.id:
        logout(request)
        return None, None
    if request.session.get('agf_acct') != acct.id or epoch is None:
        request.session['agf_acct'], request.session['agf_epoch'] = acct.id, acct.session_epoch
    return acct, svc.Access(user, acct)


def viewing(request, acct):
    """The partner the house account is viewing read-only, if any."""
    if not acct.is_house:
        return None
    pid = request.session.get('agf_view_as')
    if not pid:
        return None
    p = BusinessAccount.objects.select_related('club').filter(pk=pid, is_house=False, offboarded_at__isnull=True).first()
    if p is None:
        request.session.pop('agf_view_as', None)
    return p


# ------------------------------------------------------------- lazy upkeep

def upkeep(acct):
    """Time-based changes, decided on each request (no worker needed)."""
    now = timezone.now()
    changed = []
    if acct.paying and acct.plan_renews_at and acct.plan_renews_at <= now and not billing.configured():
        if acct.plan_cancels and acct.plan == 'pro':
            # Switched to Starter: Pro ends at the period end, Starter carries on.
            acct.plan, acct.plan_cancels = 'starter', False
        if settings.BUSINESS_TEST_BILLING:
            while acct.plan_renews_at <= now:
                BusinessInvoice.objects.create(account=acct, description=f'{acct.get_plan_display()} plan · monthly',
                                               amount_cents=plan_monthly(acct) * 100, status='not_billed',
                                               created_at=acct.plan_renews_at)
                acct.plan_renews_at += timedelta(days=30)
        changed = ['plan', 'plan_status', 'plan_cancels', 'plan_renews_at']
    if changed:
        acct.save(update_fields=changed)
    if acct.club_id:
        ensure_goal(acct.club)


def ensure_goal(club):
    """Carry last month's goal into this month."""
    now = timezone.now()
    if ClubGoal.objects.filter(club=club, starts_at__lte=now, ends_at__gt=now).exists():
        return
    last = ClubGoal.objects.filter(club=club).order_by('-starts_at').first()
    if last is None:
        return
    start = timezone.localtime(now).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = (start + timedelta(days=32)).replace(day=1)
    ClubGoal.objects.create(club=club, title=last.title, target_m=last.target_m, kinds=last.kinds,
                            starts_at=start, ends_at=end)


# --------------------------------------------------------------- accounts

def cost_stats(p, rsvps):
    """What a featured event cost, and per RSVP, in dollars. Pro and house
    only; None on Starter. An included Pro event costs a quarter of the month."""
    if not p.account.partner:
        return {'cost': None, 'costPerRsvp': None}
    if p.payment == 'house' or p.account.is_house:
        cost = 0.0
    elif p.package == 'partner':
        cost = PRO_MONTHLY / FeaturedPlacement.PARTNER_EVENTS_A_MONTH
    else:
        cost = p.price_cents / 100
    return {'cost': round(cost, 2), 'costPerRsvp': round(cost / rsvps, 2) if cost and rsvps else None}


def plan_label(a):
    """'House', 'Pro' or 'Starter' (the portal's Account.plan)."""
    return a.tier


def account_row(a, me_id='', admin=False):
    row = {
        'id': str(a.id), 'name': a.name, 'initials': a.initials[:2],
        'color': a.tile_color or (a.club.color if a.club_id else color_for(a.name)),
        'kind': 'house' if a.is_house else 'business', 'plan': plan_label(a), 'verified': a.verified,
        'category': CATEGORY_LABEL.get(a.category, 'Other'), 'address': a.address, 'web': a.website,
        'email': a.work_email, 'meId': me_id, 'joinedAt': iso(a.created_at),
        'status': 'offboarded' if a.offboarded else 'active',
        'renewsOn': iso(a.plan_renews_at) if a.paying and not a.is_house and not a.offboarded else None,
        'planCancels': a.plan_cancels, 'planStatus': a.plan_status,
        'offboardedAt': iso(a.offboarded_at),
    }
    if admin:
        row.update(offboardReason=a.offboard_reason, offboardNote=a.offboard_note)
    return row


# ----------------------------------------------------------------- events

def _breakdown_rows(values):
    """[[label, pct]]; Other is what's left, so the rows add up to 100."""
    rows = svc._breakdown(values)
    if not rows:
        return []
    out = [[r['label'], r['pct']] for r in rows]
    if out[-1][0] == 'Other':
        out[-1][1] = max(0, 100 - sum(v for _, v in out[:-1]))
    return out


def _activity_label(t):
    t = (t or '').lower()
    return next((a for a in ACTIVITIES if a.lower() == t), (t or 'ride').capitalize())


def _miles(m):
    if not m:
        return ''
    mi = m / MILE
    return f'{mi:.0f} mi' if mi >= 10 else f'{mi:.1f} mi'.replace('.0 mi', ' mi')


def events_for(accounts):
    """Featured and club events for these accounts, with counts."""
    now = timezone.now()
    today = timezone.localdate()
    acct_ids = [a.id for a in accounts]
    by_club = {a.club_id: a for a in accounts if a.club_id}
    placements = list(FeaturedPlacement.objects.filter(account_id__in=acct_ids).select_related('event', 'account'))
    club_events = list(Event.objects.filter(club_id__in=list(by_club)).exclude(kind='featured')
                       .exclude(placement__isnull=False).select_related('leader', 'route')
                       .order_by('-start_time')[:400])
    ev_ids = [p.event_id for p in placements] + [e.id for e in club_events]

    going = dict(EventRSVP.objects.filter(event_id__in=ev_ids, status='going').values('event_id')
                 .annotate(n=Count('id')).values_list('event_id', 'n'))
    checked = dict(EventRSVP.objects.filter(event_id__in=ev_ids, checked_in=True).values('event_id')
                   .annotate(n=Count('id')).values_list('event_id', 'n'))
    pids = [p.id for p in placements if p.starts_at]
    per_day = defaultdict(dict)
    for pid, day, n in (FeaturedImpression.objects.filter(placement_id__in=pids).values('placement_id', 'day')
                        .annotate(n=Count('id')).values_list('placement_id', 'day', 'n')):
        per_day[pid][day] = n
    taps = dict(FeaturedImpression.objects.filter(placement_id__in=pids, tapped=True).values('placement_id')
                .annotate(n=Count('id')).values_list('placement_id', 'n'))
    audience = defaultdict(list)
    for eid, hood, interests in (EventRSVP.objects.filter(event_id__in=[p.event_id for p in placements if p.starts_at],
                                                          status='going')
                                 .values_list('event_id', 'user__neighborhood', 'user__interests')):
        audience[eid].append((hood or '', svc.INTEREST_LABELS.get((interests or [''])[0], '')))
    from_suggestion = dict(RideSuggestion.objects.filter(event_id__in=[e.id for e in club_events])
                           .values_list('event_id', 'id'))

    out = []
    for p in placements:
        e, a = p.event, p.account
        if p.status in ('draft', 'rejected'):
            status = 'draft'
        elif p.status == 'in_review':
            status = 'review'
        elif p.status == 'cancelled':
            status = 'canceled'
        else:
            status = p.shown_status
        row = {
            'id': str(e.id), 'accountId': str(a.id), 'kind': 'featured', 'title': e.title,
            'start': iso(e.start_time), 'place': e.location_name, 'details': e.description, 'status': status,
            'going': going.get(e.id, 0), 'createdAt': iso(p.submitted_at or p.created_at),
            'pkg': 'house' if a.is_house else p.package, 'hoods': p.neighborhoods,
            'interests': [svc.INTEREST_LABELS.get(i, i) for i in p.interests],
            'featureStart': iso(p.starts_at), 'reviewNote': p.review_note if p.status == 'rejected' else None,
            'endedByOffboard': p.ended_by_offboard,
        }
        if p.starts_at:
            d = timezone.localtime(p.starts_at).date()
            last = min(today, timezone.localtime(p.ends_at).date()) if p.ends_at else today
            days = []
            while d <= last and len(days) < 400:
                days.append(per_day[p.id].get(d, 0))
                d += timedelta(days=1)
            aud = audience[e.id]
            row['stats'] = {
                'viewsByDay': days or [0], 'taps': taps.get(p.id, 0), 'rsvps': going.get(e.id, 0),
                # Show-up rate and cost per RSVP are Partner Pro results: Starter
                # gets neither (nor the inputs the portal would need to work them out).
                'checkins': checked.get(e.id, 0) if p.account.partner else None,
                **cost_stats(p, going.get(e.id, 0)),
                'hoods': _breakdown_rows([h for h, _ in aud]),
                'interests': _breakdown_rows([i for _, i in aud]),
            }
        out.append(row)

    for e in club_events:
        a = by_club[e.club_id]
        end = e.end_time or (e.start_time + timedelta(minutes=e.duration_min or 180))
        status = 'canceled' if e.is_cancelled else ('ended' if end < now else 'scheduled')
        out.append({
            'id': str(e.id), 'accountId': str(a.id), 'kind': 'club', 'title': e.title, 'start': iso(e.start_time),
            'place': e.location_name, 'details': e.description, 'status': status,
            'going': going.get(e.id, 0), 'createdAt': iso(e.created_at),
            'activity': _activity_label(e.activity_type),
            'leaderId': str(e.leader_id) if e.leader_id else None,
            'leaderName': uname(e.leader) if e.leader_id else None,
            'route': e.route_name or (e.route.name if e.route_id else ''), 'distance': _miles(e.distance_m),
            'pace': e.pace, 'noDrop': e.no_drop, 'capacity': e.max_attendees,
            'checkedIn': checked.get(e.id, 0),
            'fromSuggestionId': str(from_suggestion[e.id]) if e.id in from_suggestion else None,
            'endedByOffboard': bool(e.is_cancelled and a.offboarded_at and e.updated_at >= a.offboarded_at),
        })
    return out


# -------------------------------------------------------------------- team

def team_for(a):
    rows = {}
    if a.club_id:
        for m in (ClubMembership.objects.filter(club_id=a.club_id, role__in=ClubMembership.TEAM_ROLES)
                  .select_related('user').order_by('joined_at')):
            n = uname(m.user)
            rows[m.user_id] = {'id': str(m.user_id), 'accountId': str(a.id), 'name': n, 'initials': initials_of(n),
                               'color': ucolor(m.user), 'role': ROLE_LABEL[m.role],
                               'sub': m.title or f'Joined {timezone.localtime(m.joined_at):%b %Y}'}
        for inv in TeamInvite.objects.filter(club_id=a.club_id, status='pending').select_related('user'):
            n = uname(inv.user)
            rows.setdefault(inv.user_id, {
                'id': str(inv.user_id), 'accountId': str(a.id), 'name': n, 'initials': initials_of(n),
                'color': ucolor(inv.user), 'role': ROLE_LABEL.get(inv.role, 'Ride leader'), 'pending': True,
                'sub': f'Invited {timezone.localtime(inv.created_at):%b} {timezone.localtime(inv.created_at).day}'})
    for bm in BusinessMember.objects.filter(account=a).select_related('user').order_by('created_at'):
        cur = rows.get(bm.user_id)
        if cur and not cur.get('pending') and svc.ROLE_ORDER.index(ROLE_KEY[cur['role']]) >= svc.ROLE_ORDER.index(bm.role):
            continue
        n = uname(bm.user)
        rows[bm.user_id] = {'id': str(bm.user_id), 'accountId': str(a.id), 'name': n, 'initials': initials_of(n),
                            'color': ucolor(bm.user), 'role': ROLE_LABEL[bm.role],
                            'sub': bm.title or ('Created the account' if bm.role == 'owner' else 'Business account')}
    return list(rows.values())


def grid_for(a):
    """{perm: {Admin: bool, Organizer: bool, Ride leader: bool}}"""
    source = a.club.permissions if a.club_id else a.permissions
    out = {}
    for fe, be in PERM.items():
        out[fe] = {}
        for role in svc.EDITABLE_ROLES:
            g = (source or {}).get(role)
            allowed = g if g is not None else ClubMembership.DEFAULT_PERMISSIONS.get(role, [])
            out[fe][ROLE_LABEL[role]] = be in allowed
    return out


def activity_for(a, limit=40):
    rows = []
    logs = list(BusinessLog.objects.filter(account=a).select_related('actor')[:limit])
    if a.club_id:
        logs += list(ClubTeamLog.objects.filter(club_id=a.club_id).select_related('actor')[:limit])
    logs.sort(key=lambda l: l.created_at, reverse=True)
    for l in logs[:limit]:
        if getattr(l, 'as_house', False):
            who = AGF
        else:
            n = uname(l.actor)
            who = {'who': n.split(' ')[0], 'initials': initials_of(n), 'color': ucolor(l.actor)}
        rows.append(dict(who, id=f'{"b" if isinstance(l, BusinessLog) else "c"}{l.id}', accountId=str(a.id),
                         text=l.action, at=iso(l.created_at)))
    return rows


def invoices_for(a):
    label = dict(BusinessInvoice.STATUSES)
    rows = [{'id': str(i.id), 'accountId': str(a.id), 'date': iso(i.created_at), 'desc': i.description,
             'amount': i.amount_cents / 100, 'status': label[i.status], 'receipt': i.receipt_url or None}
            for i in a.invoices.all()[:60]]
    if a.paying and not a.is_house and a.plan_renews_at and not a.offboarded:
        nxt = 'Starter' if a.plan_cancels else a.get_plan_display()
        rows.append({'id': f'next{a.id}', 'accountId': str(a.id), 'date': iso(a.plan_renews_at),
                     'desc': f'{nxt} plan · monthly', 'amount': BusinessAccount.PLAN_PRICES[nxt.lower()] // 100,
                     'status': 'Upcoming'})
    return rows


# -------------------------------------------------------------------- club

def club_for(a):
    from apps.social.community import current_goal
    c = a.club
    goal = current_goal(c)
    pinned = Announcement.objects.filter(club=c, pinned=True).order_by('-created_at').first()
    return {
        'accountId': str(a.id), 'name': c.name, 'activity': c.activity or 'Ride', 'description': c.description,
        'meetingSpot': c.meeting_spot, 'announcement': pinned.text if pinned else '',
        'goalLabel': goal['title'] if goal else 'Club miles this month',
        'goalTarget': round(goal['target'] / MILE) if goal else 0,
        'goalCurrent': round(goal['progress'] / MILE) if goal else 0,
        'members': c.memberships.count(),
    }


def suggestions_for(a, tz):
    from datetime import datetime
    out = []
    for s in RideSuggestion.objects.filter(club_id=a.club_id).select_related('member', 'club').order_by('-created_at')[:60]:
        card = svc.suggestion_card(s, tz)
        n = uname(s.member)
        p = s.proposal or {}
        try:
            start = iso(datetime.fromisoformat(p['start']))
        except (KeyError, TypeError, ValueError):
            start = iso(s.created_at)
        out.append({'id': str(s.id), 'accountId': str(a.id), 'memberName': n, 'initials': initials_of(n),
                    'color': ucolor(s.member), 'history': card['member']['line'], 'title': p.get('title', ''),
                    'start': start, 'place': p.get('meeting_spot', ''), 'route': card['line2'], 'note': s.note,
                    'status': s.status, 'eventId': str(s.event_id) if s.event_id else None})
    return out


def flags_for(a, tz):
    svc.name_flags(a.club, tz)  # finds new ones
    out = []
    for f in (NameFlag.objects.filter(club_id=a.club_id, event__start_time__gte=timezone.now() - timedelta(days=7),
                                      event__is_cancelled=False).select_related('event', 'event__host')):
        h = f.event.host
        out.append({'id': str(f.id), 'accountId': str(a.id), 'title': f.event.title,
                    'by': f'{h.first_name} {h.last_name[:1] + "." if h.last_name else ""}'.strip(),
                    'start': iso(f.event.start_time), 'status': 'ok' if f.status == 'allowed' else f.status})
    return out


# ------------------------------------------------------------------- state

def options():
    return {
        'neighborhoods': svc.neighborhood_options()[:16],
        'interests': [svc.INTEREST_LABELS[k] for k in PORTAL_INTERESTS],
        'categories': [label for _, label in BusinessAccount.CATEGORIES],
        'minGroup': svc.MIN_GROUP, 'stripe': billing.configured(), 'testBilling': settings.BUSINESS_TEST_BILLING,
        'partnerMonthly': PRO_MONTHLY, 'starterMonthly': STARTER_MONTHLY,
        'partnerLimit': FeaturedPlacement.PARTNER_EVENTS_A_MONTH,
        'prices': {k: v['price'] // 100 for k, v in FeaturedPlacement.PACKAGES.items()},
        'demo': demo_accounts() if settings.BUSINESS_DEMO else None,
    }


DEMO_ORDER = ['Lumen Yoga Studio', 'GoodCo Bike Club', 'Pedal & Pour', 'Ironside Strength', 'Greenleaf Juice Bar',
              'Tidewater Pilates']


def demo_accounts():
    """The prototype's sample logins (seed_portal_demo), BUSINESS_DEMO only."""
    accts = {a.name: a for a in BusinessAccount.objects.filter(name__in=DEMO_ORDER).select_related('club')}
    return [account_row(accts[n]) for n in DEMO_ORDER if n in accts]


def demo_user(acct):
    """Who a sample login signs in as: the person with the account's email, else its first owner."""
    from apps.users.models import User
    u = User.objects.filter(email__iexact=acct.work_email).first() if acct.work_email else None
    if u is None:
        bm = BusinessMember.objects.filter(account=acct, role='owner').select_related('user').order_by('created_at').first()
        u = bm.user if bm else None
    return u


def signed_out():
    return {'version': VERSION, 'signedIn': False, 'accountId': '', 'accounts': [], 'clubs': [], 'events': [],
            'suggestions': [], 'team': [], 'perms': {}, 'activity': [], 'invoices': [], 'flags': [], 'notif': {},
            'me': None, 'options': options()}


def build(request):
    from apps.users.age_gate import safe_zone
    acct, access = current(request)
    if acct is None:
        return signed_out()
    user = request.user
    upkeep(acct)
    me_id = str(user.id)
    state = signed_out()
    state.update(signedIn=True, accountId=str(acct.id))
    state['me'] = {'id': me_id, 'name': uname(user), 'email': user.email,
                   'role': ROLE_LABEL.get(access.role, 'Owner'),
                   'perms': {fe: access.can(be) for fe, be in PERM.items()},
                   'admin': acct.is_house and (access.role in ('owner', 'admin') or user.is_staff)}

    if acct.offboarded:
        # Only what the "no longer on A Good Fit for Business" page needs.
        state['accounts'] = [account_row(acct, me_id)]
        return state

    tz = safe_zone(user.timezone or 'America/New_York')
    partner = viewing(request, acct)
    scope = partner or acct  # whose portal is on screen
    if partner:
        state['viewAs'] = str(partner.id)
        state['accounts'] = [account_row(acct, me_id), account_row(partner, '')]
        full = [partner]
    elif acct.is_house and state['me']['admin']:
        others = list(BusinessAccount.objects.exclude(pk=acct.pk).select_related('club').order_by('created_at', 'id'))
        state['accounts'] = [account_row(acct, me_id, True)] + [account_row(a, '', True) for a in others]
        full = [acct] + others
    else:
        state['accounts'] = [account_row(acct, me_id)]
        full = [acct]

    state['events'] = events_for(full)
    state['team'] = [t for a in full for t in team_for(a)]
    state['invoices'] = [i for a in full if not a.is_house for i in invoices_for(a)]
    state['clubs'] = [club_for(a) for a in full if a.club_id]
    state['perms'] = {str(scope.id): grid_for(scope)}
    state['activity'] = activity_for(scope)
    if scope.club_id:
        state['suggestions'] = suggestions_for(scope, tz)
        state['flags'] = flags_for(scope, tz)
    prefs = (scope.notif_prefs or {}).get(me_id) or {}
    state['notif'] = {str(scope.id): dict(NOTIF_DEFAULT, **prefs)}
    return state
