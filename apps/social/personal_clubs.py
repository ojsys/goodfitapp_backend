"""Personal clubs (V2, 12/18): anyone can start a club, with light checks.

- a verified phone
- an account at least PERSONAL_CLUB_MIN_ACCOUNT_DAYS old (7)
- PERSONAL_CLUBS_PER_MEMBER personal club at a time (1)

Partner clubs (BusinessAccount.club) are separate and don't count. The member
who starts one is its owner, shown as "Organizer" (Community-Hub).
"""

import datetime as dt

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.users.phone import masked

from .models import Club, ClubMembership, ClubTeamLog

ACTIVITIES = ('Ride', 'Run', 'Walk', 'Yoga', 'Pickleball')
# Interest keys a club's main activity puts it under (Clubs Near You matching).
ACTIVITY_INTERESTS = {'Ride': ['cycling'], 'Run': ['running'], 'Walk': ['walking'], 'Yoga': ['yoga'],
                      'Pickleball': ['pickleball']}


class NotAllowed(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def personal_clubs(user):
    return Club.objects.filter(owner=user, personal=True, hidden=False)


def eligibility(user):
    """The three checks on "Start your own club", in order."""
    days = settings.PERSONAL_CLUB_MIN_ACCOUNT_DAYS
    joined = user.created_at
    old_enough = timezone.now() - joined >= dt.timedelta(days=days)
    ready_on = timezone.localtime(joined + dt.timedelta(days=days))
    have, cap = personal_clubs(user).count(), settings.PERSONAL_CLUBS_PER_MEMBER
    phone_ok = bool(user.phone and user.phone_verified_at)
    checks = [
        {'key': 'phone', 'ok': phone_ok, 'title': 'Verified phone',
         'sub': masked(user.phone) if phone_ok else 'Add your mobile number. We text you a code.'},
        {'key': 'age', 'ok': old_enough, 'title': f'Account is {days}+ days old',
         'sub': f"Member since {timezone.localtime(joined):%B}" if old_enough
         else f"You can start one on {ready_on:%B %-d}."},
        {'key': 'limit', 'ok': have < cap, 'title': 'One personal club at a time',
         'sub': f'You have {have} of {cap}'},
    ]
    return {'ok': all(c['ok'] for c in checks), 'checks': checks,
            'club': next(({'id': c.id, 'name': c.name} for c in personal_clubs(user)[:1]), None)}


def _initials(name):
    words = [w for w in name.split() if w[:1].isalnum()]
    return (''.join(w[0] for w in words[:2]) or name[:2]).upper()


def create(user, data):
    e = eligibility(user)
    if not e['ok']:
        first = next(c for c in e['checks'] if not c['ok'])
        raise NotAllowed(f"club_{first['key']}", f"{first['title']}: {first['sub']}")
    name = ' '.join((data.get('name') or '').split())
    if len(name) < 2:
        raise NotAllowed('name', 'Name your crew.')
    if len(name) > 60:
        raise NotAllowed('name', 'Keep the name under 60 characters.')
    activity = data.get('activity') or 'Ride'
    if activity not in ACTIVITIES:
        raise NotAllowed('activity', 'Pick a main activity.')
    online = data.get('where') == 'online'
    spot = '' if online else ' '.join((data.get('meeting_spot') or '').split())[:120]
    with transaction.atomic():
        club = Club.objects.create(
            name=name, initials=_initials(name), color='#C93A18', personal=True, meets_online=online,
            activity=activity, meeting_spot=spot, owner=user, neighborhood=user.neighborhood or '',
            interests=ACTIVITY_INTERESTS[activity], tagline='Just started · invite your crew',
            founded_year=timezone.now().year)
        ClubMembership.objects.create(club=club, user=user, role='owner', title='Organizer')
        ClubTeamLog.objects.create(club=club, actor=user, action='started the club')
    return club
