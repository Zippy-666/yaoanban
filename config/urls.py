"""总路由：根路径按登录状态和角色跳转，不出现 404。"""
from django.contrib import admin
from django.shortcuts import redirect
from django.urls import include, path


def home(request):
    """根路径 /：未登录去登录页，家属去家属端，老人去老人端。"""
    if not request.user.is_authenticated:
        return redirect("login")
    profile = getattr(request.user, "profile", None)
    if profile is not None and profile.role == "elder":
        return redirect("elder_today")
    return redirect("family_dashboard")


urlpatterns = [
    path("", home, name="home"),
    path("admin/", admin.site.urls),
    path("accounts/", include("accounts.urls")),
    path("family/", include("medication.urls")),
    path("family/", include("vital.urls")),
    path("elder/", include("medication.elder_urls")),
]
