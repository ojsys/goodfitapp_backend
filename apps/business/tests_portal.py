"""The web portal (Web-Portal-Handoff): one state snapshot per person and
server-checked actions. What the server must enforce: each partner sees only
its own data, roles, plan rules, charges only on approval, house-only admin
tools, offboarding revokes sessions, View as partner is read-only and logged,
and partners only ever see counts."""

from datetime import timedelta

import json

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.events.models import Event, EventRSVP
from apps.social.models import Club, ClubMembership
from apps.social.tests import member

from .models import BusinessAccount, BusinessInvoice, BusinessLog, BusinessMember, FeaturedPlacement
from .tests import future

P = '/api/business/portal/'


@override_settings(STRIPE_SECRET_KEY='', BUSINESS_TEST_BILLING=True)
class PortalTests(TestCase):
    def tearDown(self):
        cache.clear()

    def setUp(self):
        self.lena = member('lena@lumen.example', 'Lena Moreau', timezone='America/New_York')
        self.lumen = BusinessAccount.objects.create(name='Lumen Yoga Studio', category='yoga', status='verified',
                                                    work_email='lena@lumen.example', address='88 DeKalb Ave, Brooklyn, NY')
        BusinessMember.objects.create(account=self.lumen, user=self.lena, role='owner')
        self.ivan = member('ivan@ironside.example', 'Ivan Stone')
        self.iron = BusinessAccount.objects.create(name='Ironside Strength', category='gym', status='verified',
                                                   work_email='ivan@ironside.example')
        BusinessMember.objects.create(account=self.iron, user=self.ivan, role='owner')
        self.marv = member('marv@goodco.example', 'Marv Mills')
        self.house = BusinessAccount.objects.create(name='GoodCo Bike Club', category='community', is_house=True,
                                                    status='verified')
        BusinessMember.objects.create(account=self.house, user=self.marv, role='owner')
        self.fan = member('maya@example.com', 'Maya Ruiz')
        self.fan.neighborhood, self.fan.interests = 'Fort Greene', ['yoga']
        self.fan.save()

    def client_for(self, user):
        c = APIClient(enforce_csrf_checks=False)
        c.force_login(user)
        return c

    def state(self, c):
        r = c.get(P + 'state/')
        self.assertEqual(r.status_code, 200)
        return r.data['state']

    def do(self, c, action, **data):
        return c.post(f'{P}do/{action}/', data, format='json')

    def featured(self, c, submit=True, pkg='spotlight', **kw):
        date, time_ = future(5)
        body = dict(title='Sunrise Flow', date=date, time=time_, place='Fort Greene Park', details='Free.',
                    hoods=['Fort Greene'], interests=['Yoga'], pkg=pkg, submit=submit, timezone='America/New_York')
        body.update(kw)
        return self.do(c, 'featured.save', **body)

    # ------------------------------------------------------------ scoping

    def test_partner_sees_only_its_own_data(self):
        self.featured(self.client_for(self.ivan))
        s = self.state(self.client_for(self.lena))
        self.assertEqual([a['id'] for a in s['accounts']], [str(self.lumen.id)])
        self.assertEqual(s['events'], [])
        self.assertFalse(s['me']['admin'])
        # House admin sees every partner and the review queue.
        h = self.state(self.client_for(self.marv))
        self.assertTrue(h['me']['admin'])
        self.assertEqual({a['name'] for a in h['accounts']}, {'GoodCo Bike Club', 'Lumen Yoga Studio', 'Ironside Strength'})
        self.assertEqual([e['status'] for e in h['events']], ['review'])

    def test_signed_out_state(self):
        r = APIClient().get(P + 'state/')
        self.assertFalse(r.data['state']['signedIn'])
        self.assertTrue(r.data['csrf'])

    def test_login_and_signup(self):
        c = APIClient()
        self.lena.set_password('a-long-password-1')
        self.lena.save()
        r = c.post(P + 'login/', {'email': 'lena@lumen.example', 'password': 'nope'}, format='json')
        self.assertEqual(r.status_code, 400)
        r = c.post(P + 'login/', {'email': 'lena@lumen.example', 'password': 'a-long-password-1'}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data['state']['accountId'], str(self.lumen.id))
        c2 = APIClient()
        r = c2.post(P + 'signup/', {'name': 'Greenleaf Juice Bar', 'person': 'Gia Park', 'category': 'Cafe or healthy food',
                                    'address': '12 Fulton St, Brooklyn', 'web': '@greenleaf', 'email': 'gia@greenleaf.example',
                                    'password': 'a-long-password-2', 'agree': True}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        s = r.data['state']
        acct = s['accounts'][0]
        self.assertEqual((acct['name'], acct['verified'], acct['plan'], acct['category']),
                         ('Greenleaf Juice Bar', False, 'Starter', 'Cafe or healthy food'))
        self.assertEqual(s['me']['name'], 'Gia Park')

    # -------------------------------------------------------- permissions

    def test_role_grid_checked_on_the_server(self):
        rl = member('rio@example.com', 'Rio Lane')
        BusinessMember.objects.create(account=self.lumen, user=rl, role='ride_leader')
        c = self.client_for(rl)
        self.assertFalse(self.state(c)['me']['perms']['feature'])
        r = self.featured(c)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.data['code'], 'forbidden')
        # The owner lets ride leaders feature events.
        r = self.do(self.client_for(self.lena), 'team.grid', perm='feature', role='Ride leader', on=True)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.featured(c).status_code, 200)
        # Only owners change the grid, and billing stays owners-only.
        self.assertEqual(self.do(c, 'team.grid', perm='create', role='Organizer', on=True).status_code, 403)
        self.assertEqual(self.do(self.client_for(self.lena), 'team.grid', perm='billing', role='Admin', on=True)
                         .status_code, 409)

    def test_admin_tools_are_house_only(self):
        c = self.client_for(self.lena)
        for action in ('admin.verify', 'admin.offboard', 'admin.reactivate', 'viewas.start'):
            r = self.do(c, action, id=self.iron.id, reason='Asked to leave')
            self.assertEqual(r.status_code, 403, action)
        organizer = member('ola@goodco.example', 'Ola Org')
        BusinessMember.objects.create(account=self.house, user=organizer, role='organizer')
        self.assertEqual(self.do(self.client_for(organizer), 'admin.verify', id=self.iron.id).status_code, 403)

    # ----------------------------------------------- review and charging

    def test_charged_only_on_approval_and_only_when_verified(self):
        self.lumen.status = 'pending'
        self.lumen.save()
        c = self.client_for(self.lena)
        r = self.featured(c)
        self.assertEqual(r.data['code'], 'unverified')  # saved as a draft
        eid = r.data['draft']
        self.lumen.status = 'verified'
        self.lumen.save()
        self.assertEqual(self.featured(c, id=eid).status_code, 200)
        self.assertFalse(BusinessInvoice.objects.exists())
        h = self.client_for(self.marv)
        # Unverified partners' events can't be approved.
        self.lumen.status = 'pending'
        self.lumen.save()
        self.assertEqual(self.do(h, 'admin.approve', id=eid).data['code'], 'unverified')
        self.assertEqual(self.do(h, 'admin.verify', id=self.lumen.id).status_code, 200)
        r = self.do(h, 'admin.approve', id=eid)
        self.assertEqual(r.status_code, 200, r.data)
        # Pricing set A: verifying starts Starter ($49); approval charges Spotlight ($29).
        self.lumen.refresh_from_db()
        self.assertEqual((self.lumen.plan, self.lumen.plan_status), ('starter', 'active'))
        amounts = sorted((i.description.split(' · ')[0], i.amount_cents, i.status) for i in BusinessInvoice.objects.all())
        self.assertEqual(amounts, [('Spotlight', 2900, 'not_billed'), ('Starter plan', 4900, 'not_billed')])
        ev = next(e for e in self.state(c)['events'] if e['id'] == eid)
        self.assertIn(ev['status'], ('live', 'scheduled'))
        # Partner activity shows GoodCo's actions as "A Good Fit".
        acts = self.state(c)['activity']
        self.assertTrue(any(a['who'] == 'A Good Fit' and 'verified' in a['text'] for a in acts))

    def test_send_back_returns_to_drafts_with_note(self):
        eid = self.featured(self.client_for(self.lena)).data['id']
        r = self.do(self.client_for(self.marv), 'admin.sendback', id=eid, note='Add the price at the door.')
        self.assertEqual(r.status_code, 200, r.data)
        ev = self.state(self.client_for(self.lena))['events'][0]
        self.assertEqual((ev['status'], ev['reviewNote']), ('draft', 'Add the price at the door.'))

    def test_pro_limit_and_club_on_either_tier(self):
        """Pricing set A: clubs are open to Starter and Pro once verified; Pro
        includes 4 featured events a month."""
        c = self.client_for(self.lena)
        self.lumen.status = 'pending'
        self.lumen.save()
        r = self.do(c, 'club.start', name='Lumen Run Club', activity='Run', description='Easy miles every Sunday morning.')
        self.assertEqual(r.data['code'], 'verify_first')
        self.lumen.status = 'verified'
        self.lumen.save()
        self.assertEqual(self.featured(c, pkg='partner').data['code'], 'partner_required')
        self.assertEqual(self.do(c, 'billing.upgrade', returnUrl='http://localhost/').status_code, 200)
        self.lumen.refresh_from_db()
        self.assertEqual((self.lumen.plan, self.lumen.tier), ('pro', 'Pro'))
        for i in range(4):
            self.assertEqual(self.featured(c, pkg='partner', title=f'Flow {i}').status_code, 200)
        self.assertEqual(self.featured(c, pkg='partner', title='Flow 5').data['code'], 'partner_limit')
        r = self.do(c, 'club.start', name='Lumen Run Club', activity='Run', description='Easy miles every Sunday morning.')
        self.assertEqual(r.status_code, 200, r.data)
        s = self.state(c)
        self.assertEqual(s['clubs'][0]['name'], 'Lumen Run Club')
        self.assertTrue(ClubMembership.objects.filter(club__name='Lumen Run Club', user=self.lena, role='owner').exists())

    # ------------------------------------------------------- club events

    def test_club_event_create_and_cancel_notifies(self):
        club = Club.objects.create(name='GoodCo Bike Club', initials='GC', is_house=True)
        self.house.club = club
        self.house.save()
        ClubMembership.objects.create(club=club, user=self.marv, role='owner')
        c = self.client_for(self.marv)
        date, time_ = future(3)
        r = self.do(c, 'clubevent.save', title='Saturday Shakeout', activity='Ride', date=date, time=time_,
                    place='Grand Army Plaza', distance='12 mi', pace='Social pace', noDrop=True, capacity='30',
                    leaderId=str(self.marv.id), timezone='America/New_York')
        self.assertEqual(r.status_code, 200, r.data)
        e = Event.objects.get(pk=r.data['id'])
        self.assertEqual((e.kind, e.club_id, round(e.distance_m)), ('club', club.id, 19312))
        EventRSVP.objects.create(event=e, user=self.fan, status='going')
        self.assertEqual(self.do(c, 'event.cancel', id=e.id).status_code, 200)
        self.assertTrue(self.fan.notifications.filter(kind='ride_update').exists())
        # Another account can't touch it.
        self.assertEqual(self.do(self.client_for(self.lena), 'event.cancel', id=e.id).status_code, 404)

    # ------------------------------------------------ offboard, view-as

    def test_offboard_revokes_sessions_ends_events_and_hides_club(self):
        club = Club.objects.create(name='Lumen Club', initials='L')
        self.lumen.club = club
        self.lumen.save()
        c = self.client_for(self.lena)
        self.state(c)  # signs the session to the account
        eid = self.featured(c).data['id']
        h = self.client_for(self.marv)
        self.do(h, 'admin.approve', id=eid)
        EventRSVP.objects.create(event_id=eid, user=self.fan, status='going')
        r = self.do(h, 'admin.offboard', id=self.lumen.id, reason='Asked to leave', note='')
        self.assertEqual(r.status_code, 200, r.data)
        # The old session is signed out.
        self.assertFalse(self.state(c)['signedIn'])
        # Signing in again shows only the discontinued page; nothing can change.
        c = self.client_for(self.lena)
        s = self.state(c)
        self.assertEqual(s['accounts'][0]['status'], 'offboarded')
        self.assertEqual(s['events'], [])
        self.assertEqual(self.do(c, 'profile.save', name='X').data['code'], 'offboarded')
        p = FeaturedPlacement.objects.get(event_id=eid)
        self.assertEqual((p.status, p.ended_by_offboard, p.event.is_cancelled), ('cancelled', True, True))
        self.assertTrue(Club.objects.get(pk=club.pk).hidden)
        self.assertTrue(self.fan.notifications.filter(kind='ride_update').exists())
        # Reactivate: back on Pay as you go, ended events stay ended.
        self.assertEqual(self.do(h, 'admin.reactivate', id=self.lumen.id).status_code, 200)
        s = self.state(self.client_for(self.lena))
        self.assertEqual((s['accounts'][0]['status'], s['accounts'][0]['plan']), ('active', 'Starter'))
        self.assertEqual(s['events'][0]['status'], 'canceled')
        self.assertFalse(Club.objects.get(pk=club.pk).hidden)

    def test_view_as_partner_is_read_only_and_logged(self):
        self.featured(self.client_for(self.lena))
        h = self.client_for(self.marv)
        self.assertEqual(self.do(h, 'viewas.start', id=self.lumen.id).status_code, 200)
        s = self.state(h)
        self.assertEqual(s['viewAs'], str(self.lumen.id))
        self.assertEqual({a['id'] for a in s['accounts']}, {str(self.house.id), str(self.lumen.id)})
        self.assertTrue(all(e['accountId'] == str(self.lumen.id) for e in s['events']))
        for action in ('profile.save', 'featured.save', 'admin.verify', 'team.grid'):
            r = self.do(h, action, name='Hacked', id=self.lumen.id)
            self.assertEqual(r.data['code'], 'read_only', action)
        self.assertTrue(BusinessLog.objects.filter(account=self.lumen, as_house=True,
                                                   action__startswith='viewed your portal').exists())
        self.assertTrue(BusinessLog.objects.filter(account=self.house, action__contains='Lumen').exists())
        self.assertEqual(self.do(h, 'viewas.exit').status_code, 200)
        self.assertNotIn('viewAs', self.state(h))

    # ------------------------------------------------------------ privacy

    def test_partners_only_see_counts(self):
        c = self.client_for(self.lena)
        eid = self.featured(c).data['id']
        self.do(self.client_for(self.marv), 'admin.approve', id=eid)
        for i in range(3):
            u = member(f'rsvp{i}@example.com', f'Secret Person{i}')
            u.neighborhood = 'Fort Greene'
            u.save()
            EventRSVP.objects.create(event_id=eid, user=u, status='going')
        raw = json.dumps(self.state(c))
        self.assertNotIn('Secret', raw)
        self.assertNotIn('rsvp0@example.com', raw)
        ev = self.state(c)['events'][0]
        self.assertEqual(ev['stats']['rsvps'], 3)
        self.assertEqual(ev['stats']['hoods'], [])  # under the minimum group size

    def test_starter_vs_pro_team_results_and_switch_back(self):
        """Pricing set A: what Pro adds, enforced on the server."""
        c = self.client_for(self.lena)
        self.lumen.status = 'verified'
        self.lumen.plan, self.lumen.plan_status = 'starter', 'active'
        self.lumen.save()
        # Team roles are Pro only.
        r = self.do(c, 'team.invite', userId=self.marv.id, role='Organizer')
        self.assertEqual(r.data['code'], 'pro_required')
        # Starter gets no check-in counts (show-up rate is a Pro result).
        eid = self.featured(c).data['id']
        self.do(self.client_for(self.marv), 'admin.approve', id=eid)
        ev = next(e for e in self.state(c)['events'] if e['id'] == eid)
        self.assertIsNone((ev.get('stats') or {}).get('checkins'))
        # Cost per RSVP is worked out on the server, for Pro only.
        self.assertEqual(((ev['stats'] or {}).get('cost'), ev['stats'].get('costPerRsvp')), (None, None))
        # Pro, then back to Starter: Pro stays on until renewal.
        self.assertEqual(self.do(c, 'billing.upgrade', returnUrl='http://localhost/').status_code, 200)
        from apps.events.models import EventRSVP
        from apps.social.tests import member
        for i in range(4):
            EventRSVP.objects.create(event_id=int(eid), user=member(f'fan{i}@example.com', f'Fan {i}'), status='going')
        ev = next(e for e in self.state(c)['events'] if e['id'] == eid)
        self.assertEqual((ev.get('stats') or {}).get('checkins'), 0)
        self.assertEqual((ev['stats']['cost'], ev['stats']['costPerRsvp']), (29.0, 7.25))  # Spotlight $29 / 4
        self.assertEqual(self.do(c, 'billing.downgrade').status_code, 200)
        self.lumen.refresh_from_db()
        self.assertEqual((self.lumen.tier, self.lumen.plan_cancels), ('Pro', True))
        BusinessAccount.objects.filter(pk=self.lumen.pk).update(plan_renews_at=timezone.now() - timedelta(minutes=1))
        self.state(c)  # upkeep runs on each request
        self.lumen.refresh_from_db()
        self.assertEqual((self.lumen.plan, self.lumen.tier, self.lumen.plan_cancels), ('starter', 'Starter', False))


class DemoModeTests(TestCase):
    """The prototype's sample logins and reset exist only with BUSINESS_DEMO."""

    @override_settings(BUSINESS_DEMO=False)
    def test_off_in_production(self):
        c = APIClient(enforce_csrf_checks=False)
        state = c.get('/api/business/portal/state/').json()['state']
        self.assertIsNone(state['options']['demo'])
        self.assertEqual(c.post('/api/business/portal/demo/login/', {'account': 1}, format='json').status_code, 404)
        self.assertEqual(c.post('/api/business/portal/demo/reset/', {}, format='json').status_code, 404)

    @override_settings(BUSINESS_DEMO=True)
    def test_sample_login_signs_in_as_owner(self):
        import os
        from unittest import mock
        from django.core.management import call_command
        with mock.patch.dict(os.environ, {'PORTAL_DEMO_PASSWORD': 'a-strong-test-password-91'}):
            call_command('seed_portal_demo', verbosity=0)
        c = APIClient()
        state = c.get('/api/business/portal/state/').json()['state']
        self.assertEqual([a['name'] for a in state['options']['demo']][:2], ['Lumen Yoga Studio', 'GoodCo Bike Club'])
        lumen = state['options']['demo'][0]['id']
        r = c.post('/api/business/portal/demo/login/', {'account': lumen}, format='json')
        self.assertEqual(r.status_code, 200)
        s = r.json()['state']
        self.assertEqual(s['me']['name'], 'Maya Ortiz')
        live = next(e for e in s['events'] if e['title'] == 'Sunrise Flow in the Park')
        self.assertEqual((sum(live['stats']['viewsByDay']), live['stats']['taps'], live['stats']['rsvps']), (8160, 1240, 118))
