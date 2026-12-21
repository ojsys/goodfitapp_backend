import datetime as dt

from django.test import override_settings
from django.utils import timezone

from apps.activities.models import Activity
from apps.social.models import Club, ClubGoal, ClubMembership
from apps.social.tests import Base

from .models import Event, EventRSVP


@override_settings(CHECK_IN_RADIUS_M=500)
class ShowedUpTests(Base):
    """V2 "I showed up": opens at the start time when you're nearby; adds a
    time-only activity to your week, your club's goal and the feed; Undo."""

    def setUp(self):
        super().setUp()
        self.club = Club.objects.create(name='Brooklyn Runners', initials='BR')
        ClubMembership.objects.create(club=self.club, user=self.me)
        now = timezone.now()
        month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        ClubGoal.objects.create(club=self.club, title='Club miles', target_m=100000, starts_at=month,
                                ends_at=month + dt.timedelta(days=40))
        self.e = Event.objects.create(
            title='Track Night 5K', description='', host=self.friend, host_name='Brooklyn Runners', vibe='Social',
            start_time=now + dt.timedelta(minutes=20), location_name='McCarren Track', location_address='x',
            latitude=40.7205, longitude=-73.9510, club=self.club, activity_type='run', duration_min=45)
        EventRSVP.objects.create(event=self.e, user=self.me, status='going')
        self.c = self.client_for(self.me)
        self.url = f'/api/events/{self.e.id}/check-in/'

    def test_today_card_then_check_in_and_undo(self):
        card = self.c.get('/api/social/events/').data['today']
        self.assertEqual((card['event'], card['open'], card['done'], card['needs_location']),
                         (self.e.id, False, False, True))
        self.assertTrue(card['kicker'].startswith('Today · '))
        self.assertEqual(card['sub'], 'Brooklyn Runners · McCarren Track')
        # Not open before the start.
        self.assertEqual(self.c.post(self.url, {'lat': 40.7205, 'lng': -73.9510}, format='json').data['code'],
                         'not_now')
        Event.objects.filter(pk=self.e.pk).update(start_time=timezone.now() - dt.timedelta(minutes=2))
        # Location needed, and close enough.
        self.assertEqual(self.c.post(self.url, {}, format='json').data['code'], 'location_required')
        self.assertEqual(self.c.post(self.url, {'lat': 40.7300, 'lng': -73.9510}, format='json').data['code'],
                         'not_nearby')  # ~1 km away
        r = self.c.post(self.url, {'lat': 40.7209, 'lng': -73.9512}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        month = timezone.localtime(self.e.start_time).strftime('%B')
        self.assertEqual(r.data['credit'],
                         f'Added to your week and to Brooklyn Runners’ {month} goal. Your crew can give you props.')
        a = Activity.objects.get(pk=r.data['activity'])
        self.assertEqual((a.user, a.type, a.title, a.club, a.duration, a.distance),
                         (self.me, 'run', 'Track Night 5K', self.club, 45, 0))
        # Again is harmless: one activity.
        self.c.post(self.url, {'lat': 40.7209, 'lng': -73.9512}, format='json')
        self.assertEqual(Activity.objects.filter(user=self.me).count(), 1)
        card = self.c.get('/api/social/events/').data['today']
        self.assertEqual((card['done'], card['kicker']), (True, 'Checked in'))
        # Undo.
        r = self.c.delete(self.url)
        self.assertEqual(r.data, {'checked_in': False})
        self.assertFalse(Activity.objects.filter(user=self.me).exists())
        self.assertFalse(EventRSVP.objects.get(event=self.e, user=self.me).checked_in)

    def test_no_coordinates_no_location_and_other_kinds(self):
        Event.objects.filter(pk=self.e.pk).update(start_time=timezone.now() - dt.timedelta(minutes=2),
                                                  latitude=None, longitude=None, activity_type='pickleball',
                                                  club=None)
        r = self.c.post(self.url, {}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data['credit'], 'Added to your week. Your crew can give you props.')
        self.assertEqual(Activity.objects.get(pk=r.data['activity']).type, 'pickleball')

    def test_closes_six_hours_after_start(self):
        Event.objects.filter(pk=self.e.pk).update(start_time=timezone.now() - dt.timedelta(hours=7))
        self.assertEqual(self.c.post(self.url, {'lat': 40.7205, 'lng': -73.9510}, format='json').data['code'],
                         'not_now')
