from django.urls import path

from . import views

urlpatterns = [
    path("", views.elder_today, name="elder_today"),
    path("checkin/<int:dose_id>/", views.elder_checkin, name="elder_checkin"),
    path("trends/", views.elder_trends, name="elder_trends"),
    path("record/", views.elder_record_create, name="elder_record_create"),
]
