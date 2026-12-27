from django.urls import path

from . import views

urlpatterns = [
    path("", views.dashboard, name="family_dashboard"),
    path("elders/", views.elder_list, name="elder_list"),
    path("elders/new/", views.elder_create, name="elder_create"),
    path("elders/<int:elder_id>/", views.elder_detail, name="elder_detail"),
    path("elders/<int:elder_id>/edit/", views.elder_edit, name="elder_edit"),
    path("elders/<int:elder_id>/bind/", views.elder_bind, name="elder_bind"),
    path("elders/<int:elder_id>/medications/new/",
         views.medication_create, name="medication_create"),
    path("elders/<int:elder_id>/medications/<int:med_id>/edit/",
         views.medication_edit, name="medication_edit"),
    path("elders/<int:elder_id>/medications/<int:med_id>/delete/",
         views.medication_delete, name="medication_delete"),
    path("elders/<int:elder_id>/medications/<int:med_id>/restock/",
         views.medication_restock, name="medication_restock"),
    path("elders/<int:elder_id>/appointments/new/",
         views.appointment_create, name="appointment_create"),
    path("elders/<int:elder_id>/appointments/<int:appt_id>/edit/",
         views.appointment_edit, name="appointment_edit"),
    path("elders/<int:elder_id>/appointments/<int:appt_id>/delete/",
         views.appointment_delete, name="appointment_delete"),
]
