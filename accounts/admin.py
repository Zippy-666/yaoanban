from django.contrib import admin

from .models import ElderProfile, Family, Profile

admin.site.register(Family)
admin.site.register(Profile)
admin.site.register(ElderProfile)
