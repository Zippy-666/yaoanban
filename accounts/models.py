"""账号模型：内置 User + Profile 扩展。

答辩要点：不改 Django 内置 User，业务字段（角色、所属家庭）
放在 OneToOne 扩展表 Profile 里，认证逻辑直接复用框架的。
Family 是数据隔离单位，所有业务查询都先按家庭过滤。
"""
import secrets
import string

from django.conf import settings
from django.db import models


def make_invite_code():
    """生成 6 位邀请码（字母+数字），家属创建家庭时自动生成。"""
    alphabet = string.ascii_uppercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(6))


class Family(models.Model):
    name = models.CharField("家庭名称", max_length=50)
    invite_code = models.CharField(
        "邀请码", max_length=12, unique=True, default=make_invite_code
    )
    created_at = models.DateTimeField("创建时间", auto_now_add=True)

    class Meta:
        verbose_name = "家庭"
        verbose_name_plural = "家庭"

    def __str__(self):
        return self.name


class Profile(models.Model):
    ROLE_CHOICES = [("family", "家属"), ("elder", "老人")]

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile"
    )
    family = models.ForeignKey(
        Family, on_delete=models.CASCADE, related_name="members", verbose_name="所属家庭"
    )
    role = models.CharField("角色", max_length=10, choices=ROLE_CHOICES)

    class Meta:
        verbose_name = "用户资料"
        verbose_name_plural = "用户资料"

    def __str__(self):
        return f"{self.user.username}（{self.get_role_display()}）"


class ElderProfile(models.Model):
    """老人档案：家属按爸爸/妈妈等称呼管理，可绑定老人登录账号。"""

    family = models.ForeignKey(
        Family, on_delete=models.CASCADE, related_name="elders", verbose_name="所属家庭"
    )
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="elder_profile",
        verbose_name="绑定的老人账号",
    )
    relation = models.CharField("称呼", max_length=20, help_text="如：爸爸、妈妈、爷爷")
    name = models.CharField("姓名", max_length=50)
    diseases = models.CharField("慢性病", max_length=200, blank=True)
    note = models.TextField("备注", blank=True)

    class Meta:
        verbose_name = "老人档案"
        verbose_name_plural = "老人档案"

    def __str__(self):
        return f"{self.relation}（{self.name}）"
