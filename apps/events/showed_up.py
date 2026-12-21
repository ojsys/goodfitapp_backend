"""'I showed up' (V2, launch scope): a one-tap check-in at an event.

- The card shows on Events for an event you're going to today. The button
  opens at the start time and stays open six hours.
- You must be nearby: the app reads your location once, when you tap (no
  background tracking), and the server checks it's within
  CHECK_IN_RADIUS_M of the meeting spot. Events with no coordinates (online,
  or a spot we couldn't place) skip the check.
- No tracking needed: checking in adds an activity (time only) to your week,
  your club's goal and the feed, so your crew can give props. Undo removes it.
"""

import math
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.activities.models import Activity
from apps.users.age_gate import safe_zone

from .models import EventRSVP

OPEN_FOR = timedelta(hours=6)
# Event activity -> the activity a check-in records.
KINDS = {'ride': 'ride', 'run': 'run', 'walk': 'walk', 'hike': 'hike', 'yoga': 'yoga', 'strength': 'strength',
         'pilates': 'pilates', 'hiit': 'hiit', 'crossfit': 'crossfit', 'pickleball': 'pickleball',
         'tennis': 'tennis', 'class': 'class'}


class CheckInError(Exception):
    def __init__(self, code, message, http=400):
        super().__init__(message)
        self.code, self.message, self.http = code, message, http


def is_open(event, now=None):
    now = now or timezone.now()
    return event.start_time <= now <= event.start_time + OPEN_FOR


def _meters(lat1, lng1, lat2, lng2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371000 * 2 * math.asin(math.sqrt(a))


def needs_location(event):
    return event.latitude is not None and event.longitude is not None


def credit_line(event, user):
    """'Added to your week and to Brooklyn Runners’ June goal.'"""
    from apps.social.community import current_goal
    goal = current_goal(event.club, user) if event.club_id else None
    if goal:
        month = event.start_time.astimezone(safe_zone(user.timezone)).strftime('%B')
        name = event.club.name
        owner = f'{name}’' if name.endswith('s') else f'{name}’s'
        return f'Added to your week and to {owner} {month} goal. Your crew can give you props.'
    return 'Added to your week. Your crew can give you props.'


def today_card(user, request=None):
    """The top card on Events: the next event you're going to today."""
    tz = safe_zone(user.timezone)
    now = timezone.now()
    local = now.astimezone(tz)
    day_end = local.replace(hour=23, minute=59, second=59)
    r = (EventRSVP.objects.filter(user=user, status='going', event__is_cancelled=False,
                                  event__start_time__gte=now - OPEN_FOR, event__start_time__lte=day_end)
         .select_related('event', 'event__club').order_by('event__start_time').first())
    if not r:
        return None
    e = r.event
    host = e.club.name if e.club_id else e.host_name
    return {
        'event': e.id,
        'title': e.title,
        'sub': ' · '.join(x for x in [host, e.location_name] if x),
        'kicker': 'Checked in' if r.checked_in else f"Today · {e.start_time.astimezone(tz):%-I:%M %p} · You’re going",
        'opens_at': e.start_time.isoformat(),
        'open': is_open(e, now),
        'needs_location': needs_location(e),
        'done': r.checked_in,
        'credit': credit_line(e, user) if r.checked_in else '',
    }


def check_in(event, user, lat=None, lng=None, share_name=False):
    rsvp = EventRSVP.objects.filter(event=event, user=user, status='going').first()
    if rsvp is None:
        raise CheckInError('not_going', 'RSVP first, then check in at the event.')
    if not is_open(event):
        raise CheckInError('not_now', 'Check-in opens at the start time.', 409)
    if needs_location(event):
        try:
            far = _meters(float(lat), float(lng), event.latitude, event.longitude)
        except (TypeError, ValueError):
            raise CheckInError('location_required', 'Share your location to check in. We only use it once.')
        if far > settings.CHECK_IN_RADIUS_M:
            raise CheckInError('not_nearby', 'You’re not at the meeting spot yet. Check in when you get there.', 409)
    with transaction.atomic():
        rsvp = EventRSVP.objects.select_for_update().get(pk=rsvp.pk)
        if not rsvp.checked_in:
            minutes = event.duration_min or 60
            rsvp.check_in_activity = Activity.objects.create(
                user=user, type=KINDS.get(event.activity_type, 'class'), title=event.title,
                start_time=event.start_time, end_time=event.start_time + timedelta(minutes=minutes), source='check_in',
                duration=minutes, moving_time=minutes * 60, elapsed_time=minutes * 60, distance=0,
                club=event.club, visibility='followers', start_address=event.location_name[:500])
        rsvp.checked_in = True
        rsvp.check_in_time = rsvp.check_in_time or timezone.now()
        rsvp.share_name = bool(share_name) and event.kind == 'featured'
        rsvp.save(update_fields=['checked_in', 'check_in_time', 'share_name', 'check_in_activity', 'updated_at'])
    return {'checked_in': True, 'share_name': rsvp.share_name, 'activity': rsvp.check_in_activity_id,
            'credit': credit_line(event, user)}


def undo(event, user):
    rsvp = EventRSVP.objects.filter(event=event, user=user, status='going', checked_in=True).first()
    if rsvp is None:
        return {'checked_in': False}
    with transaction.atomic():
        if rsvp.check_in_activity_id:
            Activity.objects.filter(pk=rsvp.check_in_activity_id, user=user).delete()
        rsvp.checked_in, rsvp.check_in_time, rsvp.share_name, rsvp.check_in_activity = False, None, False, None
        rsvp.save(update_fields=['checked_in', 'check_in_time', 'share_name', 'check_in_activity', 'updated_at'])
    return {'checked_in': False}
