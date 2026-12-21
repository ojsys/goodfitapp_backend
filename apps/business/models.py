"""Business accounts, the people who can act for them, featured placements
and what members did with them (counts only)."""

from django.conf import settings
from django.db import models
from django.utils import timezone

User = settings.AUTH_USER_MODEL


class BusinessAccount(models.Model):
    CATEGORIES = [
        ('yoga', 'Yoga or Pilates studio'), ('gym', 'Gym or fitness studio'), ('shop', 'Run or bike shop'),
        ('cafe', 'Cafe or healthy food'), ('wellness', 'Wellness services'), ('community', 'Community group'),
        ('other', 'Other'),
    ]
    STATUSES = [('pending', 'Waiting for verification'), ('verified', 'Verified'), ('rejected', 'Not approved')]
    # Pricing set A (locked 12/18): Partner Starter $49, Partner Pro $149 a
    # month. No free tier: Starter billing starts once the business is
    # verified. The house account has no plan and no billing.
    PLANS = [('none', 'No plan'), ('starter', 'Starter'), ('pro', 'Pro')]
    PLAN_PRICES = {'starter': 4900, 'pro': 14900}
    PLAN_STATUSES = [('', '—'), ('active', 'Active'), ('past_due', 'Payment failed'), ('canceled', 'Canceled')]

    name = models.CharField(max_length=120)
    # Tile on the portal ("PP" on #A65F2E). Blank: worked out from the name.
    tile_initials = models.CharField(max_length=3, blank=True)
    tile_color = models.CharField(max_length=7, blank=True)
    category = models.CharField(max_length=10, choices=CATEGORIES, default='other')
    address = models.CharField(max_length=200, blank=True)
    website = models.CharField(max_length=200, blank=True, help_text='Website or Instagram')
    work_email = models.EmailField(blank=True)
    status = models.CharField(max_length=10, choices=STATUSES, default='pending')
    verified_at = models.DateTimeField(null=True, blank=True)
    review_note = models.CharField(max_length=300, blank=True, help_text='Shown to the business if not approved')
    # GoodCo, the parent company: Partner capabilities, no billing, free featured events.
    is_house = models.BooleanField(default=False)
    plan = models.CharField(max_length=10, choices=PLANS, default='none')
    plan_status = models.CharField(max_length=10, choices=PLAN_STATUSES, blank=True)
    plan_renews_at = models.DateTimeField(null=True, blank=True)
    # Partners can start and run a club.
    club = models.OneToOneField('social.Club', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='business')
    agreed_at = models.DateTimeField(null=True, blank=True, help_text='Community Guidelines and Featured Events Policy')
    stripe_customer_id = models.CharField(max_length=80, blank=True)
    stripe_payment_method = models.CharField(max_length=80, blank=True)
    stripe_subscription_id = models.CharField(max_length=80, blank=True)
    # Switched Pro -> Starter: Pro stays on until plan_renews_at.
    plan_cancels = models.BooleanField(default=False)
    # Role -> permissions for accounts without a club (club accounts use the
    # club's grid). Owners always have everything.
    permissions = models.JSONField(default=dict, blank=True)
    # Portal notification choices per person: {user_id: {review, suggestions, weekly, billing}}.
    notif_prefs = models.JSONField(default=dict, blank=True)
    # Discontinued by GoodCo. Records stay for reporting.
    offboarded_at = models.DateTimeField(null=True, blank=True)
    offboard_reason = models.CharField(max_length=80, blank=True)
    offboard_note = models.TextField(blank=True, help_text='Internal only')
    # Bumped on offboarding: portal sessions signed in before it are signed out.
    session_epoch = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name

    @property
    def verified(self):
        return self.status == 'verified' or self.is_house

    @property
    def offboarded(self):
        return self.offboarded_at is not None

    @property
    def paying(self):
        """On Starter or Pro with billing running."""
        return self.plan in self.PLAN_PRICES and self.plan_status in ('active', 'past_due')

    @property
    def partner(self):
        """Pro capabilities: included featured events, full results, team
        roles, the Community hub. The house account has them too."""
        return self.is_house or (self.plan == 'pro' and self.paying)

    @property
    def tier(self):
        return 'House' if self.is_house else 'Pro' if self.partner else 'Starter'

    @property
    def initials(self):
        if self.tile_initials:
            return self.tile_initials
        if self.club_id and self.club.initials:
            return self.club.initials
        words = [w for w in self.name.replace('&', ' ').split() if w[:1].isalnum()]
        return (words[0][0] if words else '?').upper()


class BusinessMember(models.Model):
    """Someone who can sign in to the portal for this account. Club teams
    also get in through their club role (social.ClubMembership)."""
    ROLES = [('owner', 'Owner'), ('admin', 'Admin'), ('organizer', 'Organizer'), ('ride_leader', 'Ride leader')]
    account = models.ForeignKey(BusinessAccount, on_delete=models.CASCADE, related_name='members')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='business_memberships')
    role = models.CharField(max_length=12, choices=ROLES, default='owner')
    # Shown under their name on Team: "Studio manager".
    title = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['account', 'user'], name='business_member_once')]


class BusinessLog(models.Model):
    """Portal actions for accounts without a club (club accounts use the
    club's team log)."""
    account = models.ForeignKey(BusinessAccount, on_delete=models.CASCADE, related_name='log')
    actor = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    action = models.CharField(max_length=200)
    # Done by GoodCo on this partner's account (verify, review, offboard,
    # View as partner): shown as "A Good Fit" in the partner's activity.
    as_house = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class BusinessInvoice(models.Model):
    """What a business paid (or will pay): featured events charged on
    approval, and Starter/Pro plan months from Stripe."""
    STATUSES = [('paid', 'Paid'), ('upcoming', 'Upcoming'), ('not_billed', 'Not billed'), ('failed', 'Failed')]
    account = models.ForeignKey(BusinessAccount, on_delete=models.CASCADE, related_name='invoices')
    description = models.CharField(max_length=200)
    amount_cents = models.PositiveIntegerField()
    status = models.CharField(max_length=10, choices=STATUSES, default='paid')
    placement = models.ForeignKey('FeaturedPlacement', on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='invoices')
    stripe_id = models.CharField(max_length=80, blank=True)
    receipt_url = models.URLField(max_length=500, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['stripe_id'], condition=~models.Q(stripe_id=''),
                                               name='invoice_stripe_once')]


class TeamInvite(models.Model):
    """Invites go to the member in the app and must be accepted."""
    STATUSES = [('pending', 'Pending'), ('accepted', 'Accepted'), ('declined', 'Declined'), ('cancelled', 'Cancelled')]
    club = models.ForeignKey('social.Club', on_delete=models.CASCADE, related_name='team_invites')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='team_invites')
    role = models.CharField(max_length=12, choices=BusinessMember.ROLES[1:], default='ride_leader')
    invited_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    status = models.CharField(max_length=10, choices=STATUSES, default='pending')
    created_at = models.DateTimeField(auto_now_add=True)
    answered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']


class FeaturedPlacement(models.Model):
    # price (cents), days on the app, where it shows.
    PACKAGES = {
        'spotlight': {'name': 'Spotlight', 'price': 2900, 'days': 3, 'where': ['events'],
                      'line': '3 days on Events', 'detail': 'Top slot on the Events tab'},
        'boost': {'name': 'Boost', 'price': 7900, 'days': 7, 'where': ['events', 'home'],
                  'line': '7 days on Events and Home', 'detail': 'Events plus a card in Home feeds'},
        # Included with Partner Pro (4 a month); the key stays 'partner'.
        'partner': {'name': 'Pro', 'price': 14900, 'days': 7, 'where': ['events', 'home', 'hub'],
                    'line': 'Up to 4 events a month',
                    'detail': 'Events, Home and the Community hub, plus full results and team roles'},
    }
    PARTNER_EVENTS_A_MONTH = 4
    STATUSES = [('draft', 'Draft'), ('in_review', 'In review'), ('approved', 'Approved'),
                ('rejected', 'Not approved'), ('cancelled', 'Cancelled')]
    PAYMENTS = [('', 'Not charged yet'), ('charged', 'Charged'), ('house', 'House account (free)'),
                ('included', 'Included in Pro'), ('not_billed', 'Approved without billing (Stripe off)'),
                ('failed', 'Charge failed')]

    account = models.ForeignKey(BusinessAccount, on_delete=models.CASCADE, related_name='placements')
    event = models.OneToOneField('events.Event', on_delete=models.CASCADE, related_name='placement')
    package = models.CharField(max_length=10, choices=[(k, v['name']) for k, v in PACKAGES.items()],
                               default='spotlight')
    # Targeting: neighborhoods and declared interests only. Never dating
    # status, age or health data.
    neighborhoods = models.JSONField(default=list, blank=True)
    interests = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=10, choices=STATUSES, default='draft')
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    price_cents = models.PositiveIntegerField(default=0)
    payment = models.CharField(max_length=10, choices=PAYMENTS, blank=True)
    stripe_payment_intent = models.CharField(max_length=80, blank=True)
    review_note = models.CharField(max_length=300, blank=True, help_text='Shown to the business if not approved')
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    # Ended early because GoodCo discontinued the partner.
    ended_by_offboard = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.event.title} ({self.get_package_display()}, {self.shown_status})'

    @property
    def spec(self):
        return self.PACKAGES[self.package]

    @property
    def shown_status(self):
        """Draft, In review, Scheduled, Live, Ended, Not approved, Cancelled."""
        if self.status != 'approved':
            return self.status
        now = timezone.now()
        if self.ends_at and now >= self.ends_at:
            return 'ended'
        if self.starts_at and now < self.starts_at:
            return 'scheduled'
        return 'live'


class FeaturedImpression(models.Model):
    """One row per member per day a placement was on screen: views are
    member-days, a tap marks the row. Only counts ever leave the server."""
    placement = models.ForeignKey(FeaturedPlacement, on_delete=models.CASCADE, related_name='impressions')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='+')
    day = models.DateField()
    surface = models.CharField(max_length=8, default='events')
    tapped = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['placement', 'user', 'day'], name='impression_once_a_day')]
        indexes = [models.Index(fields=['placement', 'day'])]


class NameFlag(models.Model):
    """A community ride that uses a club's name without being run by it."""
    STATUSES = [('open', 'Open'), ('asked', 'Asked to rename'), ('allowed', 'Allowed')]
    club = models.ForeignKey('social.Club', on_delete=models.CASCADE, related_name='name_flags')
    event = models.ForeignKey('events.Event', on_delete=models.CASCADE, related_name='name_flags')
    status = models.CharField(max_length=8, choices=STATUSES, default='open')
    decided_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['club', 'event'], name='name_flag_once')]
