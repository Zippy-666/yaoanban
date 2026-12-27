"""权限工具：角色校验 + 按家庭隔离取数据。

答辩要点：权限在后端视图里校验，不靠前端隐藏按钮；
改 URL 里的 id 访问别家数据，因为查询带了 family 过滤，结果是 404。
"""
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404

from .models import ElderProfile


def _require_role(role):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapper(request, *args, **kwargs):
            profile = getattr(request.user, "profile", None)
            if profile is None or profile.role != role:
                raise PermissionDenied("该账号无权访问此页面")
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


family_required = _require_role("family")
elder_required = _require_role("elder")


def get_family_elder_or_404(request, elder_id):
    """只在当前用户家庭范围内找老人，别家的 id 直接 404。"""
    return get_object_or_404(
        ElderProfile, id=elder_id, family=request.user.profile.family
    )
