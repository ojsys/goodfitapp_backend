from django.urls import path

from . import handoff
from . import portal_views as pv
from . import views as v

A = 'a/<int:acct>/'
urlpatterns = [
    # The portal (portal/src): one state snapshot, server-checked actions.
    path('mine/', handoff.MineView.as_view()),
    path('handoff/', handoff.HandoffView.as_view()),
    path('portal/state/', pv.StateView.as_view()),
    path('portal/login/', pv.LoginView.as_view()),
    path('portal/logout/', pv.LogoutView.as_view()),
    path('portal/signup/', pv.SignupView.as_view()),
    path('portal/do/<str:action>/', pv.DoView.as_view()),
    path('portal/people/', pv.PeopleView.as_view()),
    path('portal/reach/', pv.ReachView.as_view()),
    path('portal/demo/login/', pv.DemoLoginView.as_view()),
    path('portal/demo/reset/', pv.DemoResetView.as_view()),
    path('session/', v.SessionView.as_view()),
    path('login/', v.LoginView.as_view()),
    path('logout/', v.LogoutView.as_view()),
    path('signup/', v.SignupView.as_view()),
    path(A + 'overview/', v.OverviewView.as_view()),
    path(A + 'options/', v.OptionsView.as_view()),
    path(A + 'reach/', v.ReachView.as_view()),
    path(A + 'featured/', v.FeaturedListView.as_view()),
    path(A + 'featured/<int:pk>/', v.FeaturedView.as_view()),
    path(A + 'featured/<int:pk>/submit/', v.SubmitView.as_view()),
    path(A + 'featured/<int:pk>/results/', v.ResultsView.as_view()),
    path(A + 'suggestions/', v.SuggestionsView.as_view()),
    path(A + 'suggestions/<int:pk>/<str:action>/', v.SuggestionActionView.as_view()),
    path(A + 'flags/<int:pk>/<str:action>/', v.FlagActionView.as_view()),
    path(A + 'team/', v.TeamView.as_view()),
    path(A + 'team/invite/', v.InviteView.as_view()),
    path(A + 'team/grid/', v.GridView.as_view()),
    path(A + 'team/<int:uid>/', v.TeamMemberView.as_view()),
    path(A + 'billing/', v.BillingView.as_view()),
    path(A + 'billing/<str:kind>/', v.BillingView.as_view()),
    path(A + 'settings/', v.SettingsView.as_view()),
    path('stripe/webhook/', v.StripeWebhookView.as_view()),
    path('featured/<int:pk>/seen/', v.SeenView.as_view()),
    path('featured/<int:pk>/tap/', v.TapView.as_view()),
    path('invites/<int:pk>/<str:action>/', v.InviteAnswerView.as_view()),
]
