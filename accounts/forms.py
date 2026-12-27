"""注册与老人档案表单。"""
from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User

from .models import ElderProfile, Family


class RegisterForm(UserCreationForm):
    """注册选身份：家属可创建家庭或凭邀请码加入；老人必须凭邀请码加入。"""

    role = forms.ChoiceField(
        label="你来做什么", choices=[("family", "我来管爸妈的药"), ("elder", "我自己吃药")]
    )
    family_name = forms.CharField(
        label="创建家庭名称（新建家庭时填）", max_length=50, required=False
    )
    invite_code = forms.CharField(
        label="家庭邀请码（加入已有家庭时填）", max_length=12, required=False
    )

    class Meta:
        model = User
        fields = ["username", "password1", "password2"]

    def clean(self):
        cleaned = super().clean()
        role = cleaned.get("role")
        invite = (cleaned.get("invite_code") or "").strip().upper()
        family_name = (cleaned.get("family_name") or "").strip()
        cleaned["invite_code"] = invite
        if invite:
            family = Family.objects.filter(invite_code=invite).first()
            if family is None:
                self.add_error("invite_code", "邀请码不存在，请向家人确认后再填。")
            cleaned["family"] = family
        elif role == "elder":
            self.add_error("invite_code", "自己吃药的话，需要填写家人给的家庭邀请码。")
        elif not family_name:
            self.add_error("family_name", "请填写家庭名称，或填写邀请码加入已有家庭。")
        return cleaned


class ElderProfileForm(forms.ModelForm):
    class Meta:
        model = ElderProfile
        fields = ["relation", "name", "diseases", "note", "user"]
        labels = {"user": "绑定的长辈账号（可不绑）"}

    def __init__(self, *args, family=None, **kwargs):
        super().__init__(*args, **kwargs)
        # 只能绑定本家庭、角色为老人、且未被其他档案绑定的账号。
        qs = User.objects.filter(profile__family=family, profile__role="elder")
        qs = qs.filter(elder_profile__isnull=True)
        if self.instance.pk and self.instance.user_id:
            qs = qs | User.objects.filter(id=self.instance.user_id)
        self.fields["user"].queryset = qs.distinct()
        self.fields["user"].required = False
