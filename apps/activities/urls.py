"""
URL patterns for Activities
"""

from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    ActivityListCreateView, ActivityDetailView, RecentActivitiesView, FeedView,
    ActivityStatsView, DailySummaryListView, TodaySummaryView,
    UpdateDailySummaryView
)
from .live_views import LiveActivityViewSet
from .record_views import ActivityDetailView as RecordedDetailView, ActivityPhotoView, RecordView
from . import health_import

app_name = 'activities'

# Router for live tracking
router = DefaultRouter()
router.register(r'live', LiveActivityViewSet, basename='live-activity')

urlpatterns = [
    # Activity CRUD
    path('', ActivityListCreateView.as_view(), name='activity-list-create'),
    path('<int:pk>/', ActivityDetailView.as_view(), name='activity-detail'),
    # Phase 2: Record -> Save -> Activity detail.
    path('record/', RecordView.as_view(), name='activity-record'),
    path('import/', health_import.ImportView.as_view(), name='activity-import'),
    path('<int:pk>/detail/', RecordedDetailView.as_view(), name='activity-view'),
    path('<int:pk>/photos/', ActivityPhotoView.as_view(), name='activity-photos'),
    path('recent/', RecentActivitiesView.as_view(), name='recent-activities'),
    path('feed/', FeedView.as_view(), name='activity-feed'),
    path('stats/', ActivityStatsView.as_view(), name='activity-stats'),

    # Daily Summaries
    path('summaries/', DailySummaryListView.as_view(), name='daily-summaries'),
    path('summaries/today/', TodaySummaryView.as_view(), name='today-summary'),
    path('summaries/update/', UpdateDailySummaryView.as_view(), name='update-summary'),

    # Live GPS Tracking
    path('', include(router.urls)),
]
