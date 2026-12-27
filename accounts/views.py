from django.contrib import messages
from django.contrib.auth import login
from django.db import transaction
from django.shortcuts import redirect, render

from .forms import RegisterForm
from .models import Family, Profile


def register(request):
    if request.method == "POST":
        form = RegisterForm(request.POST)
        if form.is_valid():
            with transaction.atomic():
                user = form.save()
                family = form.cleaned_data.get("family")
                if family is None:  # 家属新建家庭，邀请码自动生成
                    family = Family.objects.create(
                        name=form.cleaned_data["family_name"].strip()
                    )
                Profile.objects.create(
                    user=user, family=family, role=form.cleaned_data["role"]
                )
            login(request, user)
            messages.success(
                request, f"注册成功，家庭邀请码是 {family.invite_code}，可发给家人加入。"
            )
            return redirect("home")
    else:
        role = request.GET.get("role")
        form = RegisterForm(initial={"role": role} if role in ("family", "elder") else None)
    return render(request, "accounts/register.html", {"form": form})
