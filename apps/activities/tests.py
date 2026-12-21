import datetime as dt

from django.utils import timezone

from apps.social.tests import Base

from .models import Activity


class HealthImportTests(Base):
    """V2 Connected apps: workouts come in once, private until shared, never
    doubling one recorded in the app."""

    def workout(self, i, kind='run', hours_ago=5, minutes=40, **kw):
        start = timezone.now() - dt.timedelta(hours=hours_ago)
        return {'id': f'hk-{i}', 'type': kind, 'start': start.isoformat(),
                'end': (start + dt.timedelta(minutes=minutes)).isoformat(), 'distance_m': 8000, **kw}

    def test_connect_import_dedupe_and_share(self):
        c = self.client_for(self.me)
        r = c.post('/api/activities/import/', {'source': 'apple_health', 'workouts': [self.workout(1)]}, format='json')
        self.assertEqual(r.data['code'], 'not_connected')
        s = c.patch('/api/auth/settings/', {'health': {'source': 'apple_health'}}, format='json').data['health']
        self.assertEqual((s['source'], s['import'], s['share']), ('apple_health', True, False))

        # One recorded in the app at the same time as workout 2.
        rec = timezone.now() - dt.timedelta(hours=30)
        Activity.objects.create(user=self.me, type='ride', title='Morning ride', start_time=rec, duration=60,
                                moving_time=3600, distance=20000)
        batch = [self.workout(1), self.workout(2, 'ride', hours_ago=30, minutes=58), self.workout(3, 'yoga', 50),
                 self.workout(4, 'surfing', 70), {'id': 'bad'}]
        r = c.post('/api/activities/import/', {'source': 'apple_health', 'workouts': batch}, format='json')
        self.assertEqual(r.data, {'imported': 3, 'skipped': 2})
        a = Activity.objects.get(external_id='hk-1')
        self.assertEqual((a.source, a.type, a.visibility, a.distance, a.duration), ('apple_health', 'run', 'me', 8000, 40))
        self.assertEqual(Activity.objects.get(external_id='hk-4').type, 'class')
        # Again: nothing new.
        r = c.post('/api/activities/import/', {'source': 'apple_health', 'workouts': batch}, format='json')
        self.assertEqual(r.data['imported'], 0)
        # Posting to the feed applies to new imports.
        c.patch('/api/auth/settings/', {'health': {'share': True}}, format='json')
        c.post('/api/activities/import/', {'source': 'apple_health', 'workouts': [self.workout(5, hours_ago=90)]},
               format='json')
        self.assertEqual(Activity.objects.get(external_id='hk-5').visibility, self.me.default_visibility)
        self.assertEqual(c.get('/api/auth/settings/').data['health']['imported'], 4)
        # Import off: nothing comes in.
        c.patch('/api/auth/settings/', {'health': {'import': False}}, format='json')
        r = c.post('/api/activities/import/', {'source': 'apple_health', 'workouts': [self.workout(6, hours_ago=120)]},
                   format='json')
        self.assertEqual(r.data['imported'], 0)
