from django.contrib import admin

from .models import MeasurementPlan, MeasurementRecord

admin.site.register(MeasurementPlan)
admin.site.register(MeasurementRecord)
