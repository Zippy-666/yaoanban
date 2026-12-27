from django.contrib import admin

from .models import Appointment, DoseRecord, Medication, MedicationSchedule

admin.site.register(Medication)
admin.site.register(MedicationSchedule)
admin.site.register(DoseRecord)
admin.site.register(Appointment)
