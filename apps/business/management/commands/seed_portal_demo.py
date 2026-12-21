"""
The web portal handoff's sample data (Web-Portal-Handoff/03-Code/portal-app/
src/seed.ts), as real rows, so the portal looks exactly like the client's
screens (Web-Portal-Handoff/02-Screens/Built-portal).

    python manage.py seed_portal_demo

Six businesses: Lumen Yoga Studio and Pedal & Pour (Pro), Ironside
Strength (Starter), Greenleaf Juice Bar (waiting for verification),
Tidewater Pilates (offboarded) and GoodCo Bike Club (house account, super
admin, runs its club). Counts are real rows: about 2,000 sample members,
featured views per member per day, RSVPs whose neighborhoods and interests
give the screens' percentages, and club activities for the monthly goal.

Logins: the sample logins on Log in (BUSINESS_DEMO), or any of the emails
below with password goodfit123. Running it again replaces the sample data
(and Settings > Reset sample data runs it). Dates are relative to today.
Refuses to run unless DEBUG or BUSINESS_DEMO is on.
"""

import datetime as dt
import random
from collections import Counter

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.business.launch import clear_of_launch
from apps.activities.models import Activity
from apps.events.models import Event, EventRSVP
from apps.routes.models import Route
from apps.social.models import Announcement, Club, ClubGoal, ClubMembership, ClubTeamLog, RideSuggestion
from apps.users.models import User

from ...models import (BusinessAccount, BusinessInvoice, BusinessLog, BusinessMember, FeaturedImpression,
                       FeaturedPlacement, NameFlag, TeamInvite)

# Event times are wall-clock times on this computer, like the prototype's (which uses the browser's).
def _local_zone():
    """This computer's zone (Django sets the process to UTC, so ask the system)."""
    import os
    from zoneinfo import ZoneInfo
    name = os.environ.get('PORTAL_DEMO_TZ') or os.path.realpath('/etc/localtime').partition('zoneinfo/')[2]
    try:
        return ZoneInfo(name or 'UTC')
    except Exception:
        return ZoneInfo('UTC')


TZ = _local_zone()
MILE = 1609.344
POOL_DOMAIN = 'members.portal-demo.agoodfit.app'
PASSWORD = 'goodfit123'  # development; on a shared server set PORTAL_DEMO_PASSWORD
HOODS = ['Fort Greene', 'Clinton Hill', 'Prospect Heights', 'Boerum Hill', 'Park Slope', 'Williamsburg', 'Bed-Stuy',
         'Greenpoint']
# Members per neighborhood, largest first, so Feature an event lists them in the screens' order.
HOOD_SIZES = [400, 350, 300, 250, 220, 190, 160, 130]
INTEREST_KEY = {'Yoga': 'yoga', 'Pilates': 'pilates', 'Running': 'running', 'Cycling': 'cycling', 'Walking': 'walking',
                'Strength': 'strength'}
OTHER_INTERESTS = ['hiking', 'hiit', 'crossfit', 'swimming', 'walking', 'pilates', 'running', 'strength', 'cycling']

PEOPLE = {
    # key: (name, email, avatar color)
    'maya': ('Maya Ortiz', 'hello@lumenyoga.com', '#15201A'),
    'devon': ('Devon Brooks', 'devon@lumenyoga.com', '#C93A18'),
    'tess': ('Tess Grant', 'tess@lumenyoga.com', '#2F5A4A'),
    'marvel': ('Marvel Marcel', 'team@goodcobikeclub.com', '#C93A18'),
    'drew': ('Drew Bennett', 'drew@goodcobikeclub.com', '#164A3A'),
    'shari': ('Shari Brown', 'shari@goodcobikeclub.com', '#2F5A4A'),
    'alex': ('Alex Rivera', 'alex@goodcobikeclub.com', '#5C7A73'),
    'sasha': ('Sasha Kim', 'sasha@goodcobikeclub.com', '#8F4A33'),
    'jordan': ('Jordan Reyes', 'jordan@portal-demo.agoodfit.app', '#7A5A12'),
    'nia': ('Nia Patel', 'nia@portal-demo.agoodfit.app', '#5C7A73'),
    'ricky': ('Ricky Torres', 'ricky@portal-demo.agoodfit.app', '#2F5A4A'),
    'kei': ('Kei Watanabe', 'shop@pedalandpour.com', '#C93A18'),
    'rosa': ('Rosa Bell', 'coach@ironsidestrength.com', '#5C7A73'),
    'ama': ('Ama Pierce', 'hi@greenleafjuice.com', '#2F5A4A'),
    'lia': ('Lia Lopez', 'studio@tidewaterpilates.com', '#7A5A12'),
}
ACCOUNT_NAMES = ['Lumen Yoga Studio', 'GoodCo Bike Club', 'Pedal & Pour', 'Ironside Strength', 'Greenleaf Juice Bar',
                 'Tidewater Pilates']


def next_dow(dow):
    """Days from today to the next given weekday (0 = Sunday), at least 1. Same as the prototype."""
    today = (timezone.localdate().weekday() + 1) % 7
    d = (dow - today + 7) % 7
    return d or 7


def at(days, time='09:00'):
    h, m = map(int, time.split(':'))
    d = timezone.localtime(timezone.now(), TZ).date() + dt.timedelta(days=days)
    return dt.datetime(d.year, d.month, d.day, h, m, tzinfo=TZ)


def counts(total, shares):
    """[(label, pct)] -> [(label, n)] summing to total, each rounding back to its pct."""
    out, used = [], 0
    for i, (label, p) in enumerate(shares):
        if i == len(shares) - 1:
            out.append((label, total - used))
            break
        n = round(p * total / 100)
        while round(100 * n / total) > p:
            n -= 1
        while round(100 * n / total) < p:
            n += 1
        out.append((label, n))
        used += n
    return out


class Command(BaseCommand):
    help = 'The web portal handoff sample data (development and demos only).'

    def handle(self, *args, **opts):
        if not (settings.DEBUG or getattr(settings, 'BUSINESS_DEMO', False)):
            raise CommandError('seed_portal_demo only runs with DEBUG or BUSINESS_DEMO on.')
        import os
        self.password = os.environ.get('PORTAL_DEMO_PASSWORD') or PASSWORD
        if not settings.DEBUG and self.password == PASSWORD:
            raise CommandError('On a server, set PORTAL_DEMO_PASSWORD to a strong password for the sample accounts.')
        random.seed(7)
        with transaction.atomic():
            self.clear()
            self.build()
        self.stdout.write(self.style.SUCCESS(
            'Portal sample data ready. Log in with a sample login, or e.g. hello@lumenyoga.com and the sample password.'))

    # ------------------------------------------------------------- clear

    def clear(self):
        emails = [p[1] for p in PEOPLE.values()]
        demo_users = User.objects.filter(email__in=emails) | User.objects.filter(email__endswith='@' + POOL_DOMAIN)
        accts = BusinessAccount.objects.filter(name__in=ACCOUNT_NAMES) | BusinessAccount.objects.filter(is_house=True)
        Event.objects.filter(placement__account__in=accts).delete()
        Club.objects.filter(owner__in=demo_users).delete()
        # Other sample data's rides using GoodCo's name would show up as extra name flags.
        Event.objects.filter(kind='community', title__icontains='GoodCo').delete()
        accts.delete()
        Route.objects.filter(owner__in=demo_users).delete()
        demo_users.delete()

    # ------------------------------------------------------------- build

    def person(self, key, **extra):
        name, email, color = PEOPLE[key]
        first, _, last = name.partition(' ')
        u = User.objects.create_user(email, self.password, first_name=first, last_name=last, intents=['community'],
                                     interests=['cycling'], photo_step_done=True, guidelines_agreed_at=timezone.now(),
                                     guidelines_version='2026-10-29', avatar_color=color, **extra)
        return u

    def build(self):
        now = timezone.now()
        sun, sat, wed = next_dow(0), next_dow(6), next_dow(3)
        p = {k: self.person(k) for k in PEOPLE}

        # ------------------------------------------------------ accounts
        def account(name, initials, color, category, address, web, email, owner, joined, **kw):
            a = BusinessAccount.objects.create(name=name, tile_initials=initials, tile_color=color, category=category,
                                               address=address, website=web, work_email=email, agreed_at=joined, **kw)
            BusinessAccount.objects.filter(pk=a.pk).update(created_at=joined)
            a.refresh_from_db()
            return a

        lumen = account('Lumen Yoga Studio', 'L', '#15201A', 'yoga', '88 DeKalb Ave, Brooklyn, NY', '@lumenyogabk',
                        'hello@lumenyoga.com', p['maya'], at(-96), status='verified', verified_at=at(-95),
                        plan='pro', plan_status='active', plan_renews_at=at(1))
        goodco = account('GoodCo Bike Club', 'GC', '#164A3A', 'community', 'Grand Army Plaza, Brooklyn, NY',
                         '@goodcobikeclub', 'team@goodcobikeclub.com', p['marvel'], at(-400), status='verified',
                         is_house=True, verified_at=at(-400))
        pedal = account('Pedal & Pour', 'PP', '#C93A18', 'shop', '410 Myrtle Ave, Brooklyn, NY', '@pedalandpour',
                        'shop@pedalandpour.com', p['kei'], at(-41), status='verified', verified_at=at(-40),
                        plan='pro', plan_status='active', plan_renews_at=at(19))
        iron = account('Ironside Strength', 'IS', '#5C7A73', 'gym', '77 Franklin St, Brooklyn, NY',
                       'ironsidestrength.com', 'coach@ironsidestrength.com', p['rosa'], at(-18), status='verified',
                       verified_at=at(-17), plan='starter', plan_status='active', plan_renews_at=at(12))
        green = account('Greenleaf Juice Bar', 'GJ', '#2F5A4A', 'cafe', '233 Grand St, Brooklyn, NY', '@greenleafbk',
                        'hi@greenleafjuice.com', p['ama'], at(0, '10:15'), plan='starter')
        tide = account('Tidewater Pilates', 'TP', '#7A5A12', 'yoga', '19 Water St, Brooklyn, NY', '@tidewaterpilates',
                       'studio@tidewaterpilates.com', p['lia'], at(-130), status='verified', verified_at=at(-129),
                       offboarded_at=at(-12), offboard_reason='Broke the Featured Events Policy',
                       offboard_note='Listed a free class that charged at the door, twice.', plan='starter',
                       plan_status='canceled')

        def bm(acct, key, role, title, days):
            m = BusinessMember.objects.create(account=acct, user=p[key], role=role, title=title)
            BusinessMember.objects.filter(pk=m.pk).update(created_at=at(days))

        bm(lumen, 'maya', 'owner', 'Founder', -96)
        bm(lumen, 'devon', 'admin', 'Studio manager', -90)
        bm(lumen, 'tess', 'organizer', 'Lead instructor', -80)
        bm(goodco, 'marvel', 'owner', 'Co-founder', -400)
        bm(pedal, 'kei', 'owner', 'Owner', -41)
        bm(iron, 'rosa', 'owner', 'Head coach', -18)
        bm(green, 'ama', 'owner', '', 0)
        bm(tide, 'lia', 'owner', 'Owner', -130)
        goodco.notif_prefs = {str(p['marvel'].id): {'review': True, 'suggestions': True, 'weekly': False,
                                                   'billing': False}}
        goodco.save(update_fields=['notif_prefs'])

        # ------------------------------------------------- sample members
        pool = self.members(p)

        # ---------------------------------------------------- GoodCo club
        club = Club.objects.create(
            name='GoodCo Bike Club', initials='GC', color='#164A3A', is_house=True, owner=p['drew'],
            neighborhood='Prospect Heights', location='Brooklyn, NY', founded_year=2021, tagline='Rides every weekend',
            interests=['cycling'], activity='Ride', meeting_spot='Grand Army Plaza',
            description='Brooklyn’s friendliest group rides. No-drop social rides every Sunday, faster loops on '
                        'Saturdays, and coffee after every one.')
        goodco.club = club
        goodco.save(update_fields=['club'])
        team = [('drew', 'owner', 'Co-founder', at(-1200)), ('shari', 'owner', 'Co-founder', at(-1199)),
                ('marvel', 'owner', 'Co-founder', at(-1198)),
                ('alex', 'organizer', '', dt.datetime(2025, 3, 12, 12, tzinfo=TZ)),
                ('sasha', 'ride_leader', '', dt.datetime(2025, 6, 9, 12, tzinfo=TZ))]
        for key, role, title, joined in team:
            m = ClubMembership.objects.create(club=club, user=p[key], role=role, title=title)
            ClubMembership.objects.filter(pk=m.pk).update(joined_at=joined)
        members = pool[:1248 - len(team)]
        ClubMembership.objects.bulk_create([ClubMembership(club=club, user=u, role='member') for u in members])
        inv = TeamInvite.objects.create(club=club, user=p['jordan'], role='ride_leader', invited_by=p['marvel'])
        TeamInvite.objects.filter(pk=inv.pk).update(created_at=now - dt.timedelta(days=3))
        Announcement.objects.create(club=club, author=p['drew'], pinned=True,
                                    text='Long days are back. Sunday rollout is still 8:00, so bring two bottles and sunscreen.')
        month = timezone.localtime(now, TZ).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        ClubGoal.objects.create(club=club, title='Club miles this month', target_m=2000 * MILE, starts_at=month,
                                ends_at=(month + dt.timedelta(days=32)).replace(day=1))
        # 1,720 miles so far this month.
        start = max(month, now - dt.timedelta(days=5))
        span = max(60, int((now - start).total_seconds() // 60) - 60)
        Activity.objects.bulk_create([
            Activity(user=members[i], type='ride', title='Morning ride', duration=60, distance=10 * MILE,
                     start_time=start + dt.timedelta(minutes=(i * 37) % span), visibility='followers')
            for i in range(172)])

        # ------------------------------------------------------- events
        def event(acct, title, start, place, details, host, kind='featured', **kw):
            return Event.objects.create(title=title, description=details, host=host, host_name=acct.name, vibe='Social',
                                        start_time=clear_of_launch(start), location_name=place, location_address=place, kind=kind,
                                        host_label=f'Hosted by {acct.name}' + (' · Verified business' if acct.verified else ''),
                                        **kw)

        def featured(acct, host, title, start, place, details, status, pkg, hoods, interests, created, going=0,
                     feature_start=None, stats=None, ended_by_offboard=False):
            active = status in ('approved',)
            e = event(acct, title, start, place, details, host, is_active=active or ended_by_offboard,
                      is_cancelled=status == 'cancelled', club=acct.club,
                      activity_type='ride' if 'Cycling' in interests else 'class',
                      tags=[INTEREST_KEY[i] for i in interests])
            fp = FeaturedPlacement.objects.create(
                account=acct, event=e, package=pkg, neighborhoods=hoods, interests=[INTEREST_KEY[i] for i in interests],
                status=status, created_by=host, price_cents=FeaturedPlacement.PACKAGES[pkg]['price'],
                submitted_at=created if status != 'draft' else None, ended_by_offboard=ended_by_offboard,
                payment=('house' if acct.is_house else 'included' if pkg == 'partner' else 'charged')
                if status == 'approved' else '')
            FeaturedPlacement.objects.filter(pk=fp.pk).update(created_at=created)
            if feature_start:
                n = len(stats['views'])
                ends = start if start > now else feature_start.replace(hour=15) + dt.timedelta(days=n - 1)
                fp.starts_at, fp.ends_at, fp.reviewed_at, fp.reviewed_by = feature_start, ends, feature_start, p['drew']
                fp.save(update_fields=['starts_at', 'ends_at', 'reviewed_at', 'reviewed_by'])
                self.views(fp, feature_start, stats['views'], stats['taps'], pool)
                self.rsvps(e, going, stats['checkins'], stats['hoods'], stats['interests'], pool)
            elif going:
                self.rsvps(e, going, 0, [], [], pool)
            return e

        featured(lumen, p['maya'], 'Sunrise Flow in the Park', at(1, '07:30'), 'Fort Greene Park',
                 'A slow, grounding flow as the sun comes up. All levels welcome. Bring a mat or borrow one of ours.',
                 'approved', 'partner', ['Fort Greene', 'Clinton Hill', 'Prospect Heights', 'Boerum Hill'],
                 ['Yoga', 'Running'], at(-8), going=118, feature_start=at(-5, '12:00'), stats={
                     'views': [700, 980, 1240, 1400, 1840, 2000], 'taps': 1240, 'checkins': 0,
                     'hoods': [('Fort Greene', 34), ('Clinton Hill', 22), ('Prospect Heights', 18), ('Boerum Hill', 14),
                               ('Other', 12)],
                     'interests': [('Yoga', 61), ('Running', 18), ('Cycling', 13), ('Other', 8)]})
        featured(lumen, p['maya'], 'Pilates on the Pier', at(8, '09:00'), 'Pier 6, Brooklyn Bridge Park',
                 'A 50-minute mat Pilates class on the pier. All levels, mats provided. Free for A Good Fit members.',
                 'in_review', 'boost', ['Fort Greene', 'Clinton Hill', 'Boerum Hill'], ['Yoga', 'Pilates'],
                 at(0, '08:10'))
        featured(lumen, p['tess'], 'Full Moon Flow', at(16, '19:00'), 'Lumen Yoga Studio', '', 'draft', 'partner',
                 ['Fort Greene'], ['Yoga'], at(-2))
        featured(lumen, p['maya'], 'Strawberry Moon Yin', at(-14, '19:30'), 'Lumen Yoga Studio',
                 'Long holds and slow breath to close out the week.', 'approved', 'boost',
                 ['Fort Greene', 'Clinton Hill', 'Bed-Stuy'], ['Yoga'], at(-24), going=88,
                 feature_start=at(-21, '12:00'), stats={
                     'views': [900, 1100, 1150, 1200, 1050, 980, 840], 'taps': 1010, 'checkins': 64,
                     'hoods': [('Fort Greene', 38), ('Clinton Hill', 27), ('Bed-Stuy', 19), ('Other', 16)],
                     'interests': [('Yoga', 72), ('Pilates', 15), ('Other', 13)]})
        featured(lumen, p['maya'], 'Summer Solstice Flow', at(-52, '08:00'), 'Fort Greene Park',
                 'Celebrate the turn of the season with a sunrise flow.', 'approved', 'partner',
                 ['Fort Greene', 'Clinton Hill'], ['Yoga'], at(-62), going=96, feature_start=at(-59, '12:00'), stats={
                     'views': [380, 520, 610, 640, 700, 690, 780], 'taps': 690, 'checkins': 72,
                     'hoods': [('Fort Greene', 41), ('Clinton Hill', 30), ('Other', 29)],
                     'interests': [('Yoga', 68), ('Walking', 14), ('Other', 18)]})
        featured(pedal, p['kei'], 'Espresso Ride and Tune-Up Clinic', at(sat, '09:00'), 'Pedal & Pour, 410 Myrtle Ave',
                 'A 10-mile social loop, then a free tune-up clinic and coffee at the shop.', 'in_review', 'partner',
                 ['Fort Greene', 'Clinton Hill', 'Bed-Stuy'], ['Cycling'], at(0, '07:40'))
        featured(pedal, p['kei'], 'Night Lights Ride', at(-9, '19:00'), 'Pedal & Pour, 410 Myrtle Ave',
                 'Bring lights, we bring snacks.', 'approved', 'partner', ['Fort Greene', 'Clinton Hill'], ['Cycling'],
                 at(-20), going=47, feature_start=at(-16, '12:00'), stats={
                     'views': [520, 610, 700, 640, 590, 560, 480], 'taps': 430, 'checkins': 39,
                     'hoods': [('Clinton Hill', 40), ('Fort Greene', 35), ('Other', 25)],
                     'interests': [('Cycling', 81), ('Other', 19)]})
        featured(iron, p['rosa'], 'Saturday Strength Social', at(-2, '10:00'), 'Ironside Strength, 77 Franklin St',
                 'Partner workouts for every level, then smoothies.', 'approved', 'spotlight',
                 ['Greenpoint', 'Williamsburg'], ['Strength'], at(-10), going=22, feature_start=at(-5, '12:00'), stats={
                     'views': [380, 450, 410], 'taps': 190, 'checkins': 17,
                     'hoods': [('Greenpoint', 52), ('Williamsburg', 33), ('Other', 15)],
                     'interests': [('Strength', 70), ('Running', 18), ('Other', 12)]})
        featured(iron, p['rosa'], 'Learn to Deadlift Workshop', at(10, '11:00'), 'Ironside Strength, 77 Franklin St',
                 'A 60-minute intro to safe lifting. Free for A Good Fit members.', 'in_review', 'boost',
                 ['Greenpoint', 'Williamsburg'], ['Strength'], at(-1, '16:20'))
        featured(tide, p['lia'], 'Free Intro Mat Class', at(-14, '09:00'), 'Tidewater Pilates, 19 Water St',
                 'A free intro class.', 'cancelled', 'boost', ['Boerum Hill'], ['Pilates'], at(-22), going=31,
                 ended_by_offboard=True)
        featured(goodco, p['marvel'], 'Summer Kickoff Ride', at(sun + 7, '09:00'), 'Grand Army Plaza',
                 'Kick off the long days together. All paces, cold brew after.', 'approved', 'partner',
                 ['Prospect Heights', 'Park Slope', 'Fort Greene', 'Bed-Stuy'], ['Cycling'], at(-3), going=64,
                 feature_start=at(-2, '12:00'), stats={
                     'views': [1300, 1720, 1610], 'taps': 610, 'checkins': 0,
                     'hoods': [('Park Slope', 31), ('Prospect Heights', 26), ('Fort Greene', 17), ('Bed-Stuy', 12),
                               ('Other', 14)],
                     'interests': [('Cycling', 77), ('Running', 12), ('Other', 11)]})

        def club_event(title, start, place, details, created, activity, leader, route, miles, pace, no_drop, cap,
                       going):
            e = event(goodco, title, start, place, details, leader, kind='club', club=club, leader=leader,
                      activity_type=activity, route_name=route, distance_m=miles * MILE, pace=pace, no_drop=no_drop,
                      max_attendees=cap, who_can_join='anyone')
            Event.objects.filter(pk=e.pk).update(created_at=created)
            EventRSVP.objects.bulk_create([EventRSVP(event=e, user=u, status='going')
                                           for u in random.sample(members, going)])
            return e

        club_event('Sunday Social Ride', at(sun, '08:00'), 'Grand Army Plaza',
                   'Our weekly no-drop social ride. Coffee stop at the halfway point.', at(-6), 'ride', p['drew'],
                   'Prospect Park to Coney Island', 22, 'Social pace', True, 40, 15)
        club_event('Greenpoint Shakeout', at(sat, '08:00'), 'McCarren Park',
                   'A brisk loop through Greenpoint and Long Island City.', at(-4), 'ride', p['alex'],
                   'Greenpoint loop', 12, 'Steady pace', False, 25, 9)
        harbor = club_event('Harbor Sunset Walk', at(wed, '17:30'), 'Brooklyn Bridge Park, Pier 1',
                            'An easy walk along the water at golden hour.', at(-10), 'walk', p['alex'],
                            'Pier 1 to Pier 6', 2, 'Easy pace', True, 50, 21)
        club_event('Prospect Park Hill Repeats', at(-6, '18:30'), 'Prospect Park, Grand Army Plaza entrance',
                   'Five times up Zoo Hill, regroup at the top.', at(-15), 'ride', p['sasha'], 'Zoo Hill x 5', 4,
                   'Steady pace', False, 20, 18)

        # ----------------------------------------------- suggested rides
        def route(name, miles, owner):
            return Route.objects.create(owner=owner, name=name, distance_m=miles * MILE, line=[], is_loop=True)

        def suggestion(key, title, start, place, rt, pace, no_drop, note, status='new', ev=None):
            s = RideSuggestion.objects.create(member=p[key], club=club, note=note, status=status, event=ev,
                                              reviewed_by=p['shari'] if ev else None, proposal={
                                                  'title': title, 'start': start.isoformat(), 'meeting_spot': place,
                                                  'route': rt.id, 'pace': pace, 'no_drop': no_drop, 'capacity': 30,
                                                  'activity_type': 'ride', 'who_can_join': 'anyone'})
            return s

        suggestion('alex', 'Harbor Sunset Walk', at(wed, '17:30'), 'Brooklyn Bridge Park, Pier 1',
                   route('Pier 1 to Pier 6', 2, p['alex']), 'easy pace', False,
                   'Golden hour walk for anyone who wants a slower week.', status='approved', ev=harbor)
        suggestion('sasha', 'Women’s Hill Repeats', at(wed + 7, '18:30'), 'Prospect Park',
                   route('Zoo Hill x 5', 4, p['sasha']), 'steady', False, 'Monthly women’s session. Lights required.')
        suggestion('nia', 'Brownstone Roll', at(sun + 7, '10:00'), 'Herbert Von King Park',
                   route('Bed-Stuy loop', 6, p['nia']), 'easy pace', False,
                   'Slow architecture ride through Bed-Stuy and Clinton Hill.')
        suggestion('jordan', 'Sunrise Coffee Spin', at(sat + 7, '07:00'), 'Grand Army Plaza',
                   route('Prospect Park Loop', 3.4, p['jordan']), 'social', True,
                   'Easy loop, then coffee at the plaza. Great for newer riders.')
        # Jordan has hosted 3 community rides with 41 riders.
        riders = iter(random.sample(pool, 41))
        for i, n in enumerate([14, 13, 14]):
            e = Event.objects.create(title=f'Saturday Coffee Loop {i + 1}', description='', host=p['jordan'],
                                     host_name='Jordan Reyes', vibe='Social', start_time=at(-30 - 7 * i, '08:00'),
                                     location_name='Grand Army Plaza', location_address='Grand Army Plaza',
                                     kind='community')
            EventRSVP.objects.bulk_create([EventRSVP(event=e, user=next(riders), status='going') for _ in range(n)])
        # A community ride using the club's name.
        Event.objects.create(title='GoodCo Late Night Loop', description='', host=p['ricky'], host_name='Ricky Torres',
                             vibe='Social', start_time=at(sat - 1 if sat - 1 > 0 else 6, '23:00'),
                             location_name='Grand Army Plaza', location_address='Grand Army Plaza', kind='community')

        # --------------------------------------------------- activity log
        def club_log(key, text, when):
            ClubTeamLog.objects.filter(pk=ClubTeamLog.objects.create(club=club, actor=p[key], action=text).pk) \
                .update(created_at=when)

        def biz_log(acct, key, text, when):
            BusinessLog.objects.filter(pk=BusinessLog.objects.create(account=acct, actor=p[key], action=text).pk) \
                .update(created_at=when)

        club_log('drew', 'created Sunday Social Ride', at(-1, '18:12'))
        club_log('alex', 'pinned a message in Greenpoint Shakeout', at(-2, '19:05'))
        club_log('shari', 'removed a message in Sunday Social Ride after a report', at(-3, '08:51'))
        club_log('shari', 'approved Alex’s suggested ride, Harbor Sunset Walk', at(-10, '12:20'))
        club_log('marvel', 'invited Jordan Reyes as a ride leader', at(-17, '10:02'))
        biz_log(lumen, 'maya', 'submitted Pilates on the Pier for review', at(0, '08:10'))
        biz_log(lumen, 'tess', 'started a draft, Full Moon Flow', at(-2, '16:40'))
        biz_log(lumen, 'maya', 'featured Sunrise Flow in the Park', at(-5, '09:00'))

        # ------------------------------------------------------- invoices
        for acct, days, desc, amount in [
                (lumen, -21, 'Boost · Strawberry Moon Yin', 79), (lumen, -29, 'Pro plan · monthly', 149),
                (lumen, -59, 'Pro plan · monthly', 149), (pedal, -11, 'Pro plan · monthly', 149),
                (pedal, -41, 'Pro plan · monthly', 149), (iron, -18, 'Starter plan · monthly', 49),
                (iron, -9, 'Spotlight · Saturday Strength Social', 29),
                (tide, -40, 'Boost · Sunset Reformer on the Pier', 79), (tide, -20, 'Boost · Free Intro Mat Class', 79)]:
            BusinessInvoice.objects.create(account=acct, description=desc, amount_cents=amount * 100, status='paid',
                                           created_at=at(days))
        NameFlag.objects.filter(club=club).delete()

    # ---------------------------------------------------------- numbers

    def members(self, p):
        """About 2,000 sample members, by neighborhood (largest first)."""
        users = []
        pw = make_password(None)
        now = timezone.now()
        i = 0
        for hood, size in zip(HOODS, HOOD_SIZES):
            for _ in range(size):
                i += 1
                users.append(User(email=f'm{i:04d}@{POOL_DOMAIN}', password=pw, first_name='Member', last_name=str(i),
                                  display_name=f'Member {i}', neighborhood=hood, intents=['community'],
                                  interests=[random.choice(list(INTEREST_KEY.values()))], photo_step_done=True,
                                  guidelines_agreed_at=now, guidelines_version='2026-10-29'))
        User.objects.bulk_create(users, batch_size=500)
        pool = list(User.objects.filter(email__endswith='@' + POOL_DOMAIN).order_by('email'))
        random.shuffle(pool)
        self.used = set()
        return pool

    def views(self, fp, start, per_day, taps, pool):
        rows = []
        for d, n in enumerate(per_day):
            day = (start + dt.timedelta(days=d)).date()
            for u in random.sample(pool, n):
                rows.append(FeaturedImpression(placement=fp, user=u, day=day, surface='events'))
        for r in random.sample(rows, taps):
            r.tapped = True
        FeaturedImpression.objects.bulk_create(rows, batch_size=2000)

    def rsvps(self, event, going, checkins, hoods, interests, pool):
        """RSVPs from members whose neighborhoods and first interests give these shares."""
        free = [u for u in pool if u.id not in self.used]
        by_hood = {}
        for u in free:
            by_hood.setdefault(u.neighborhood, []).append(u)
        named = [h for h, _ in hoods if h != 'Other']
        others = [h for h in HOODS if h not in named]
        picks = []
        for label, n in (counts(going, hoods) if hoods else [('Other', going)]):
            for k in range(n):
                hood = label if label != 'Other' else others[k % len(others)]
                picks.append(by_hood[hood].pop())
        want = []
        named_i = [i for i, _ in interests if i != 'Other']
        spare = [k for k in OTHER_INTERESTS if k not in {INTEREST_KEY[i] for i in named_i}]
        for label, n in (counts(going, interests) if interests else []):
            want += [INTEREST_KEY[label]] * n if label != 'Other' else [spare[k % len(spare)] for k in range(n)]
        random.shuffle(picks)
        for u, interest in zip(picks, want):
            u.interests = [interest]
        if want:
            User.objects.bulk_update(picks, ['interests'])
        self.used |= {u.id for u in picks}
        when = event.start_time
        EventRSVP.objects.bulk_create([
            EventRSVP(event=event, user=u, status='going', checked_in=k < checkins,
                      check_in_time=when if k < checkins else None) for k, u in enumerate(picks)])
        got = Counter(u.neighborhood for u in picks)
        return got
