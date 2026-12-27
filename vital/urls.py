from django.urls import path

from . import views

urlpatterns = [
    path("elders/<int:elder_id>/plans/new/", views.plan_create, name="plan_create"),
    path("elders/<int:elder_id>/plans/<int:plan_id>/delete/",
         views.plan_delete, name="plan_delete"),
    path("elders/<int:elder_id>/records/new/", views.record_create,
         name="record_create"),
    path("elders/<int:elder_id>/charts/", views.charts, name="vital_charts"),
]
