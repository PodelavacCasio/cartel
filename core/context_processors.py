"""Expose role flags to every template (used by the navigation bar)."""


def navigation(request):
    user = getattr(request, "user", None)
    profile = getattr(user, "profile", None) if user and user.is_authenticated else None
    return {
        "current_profile": profile,
        "can_manage_clients": bool(profile and profile.can_manage_clients),
        "can_manage_projects": bool(profile and profile.can_manage_projects),
        "is_operator": bool(profile and profile.is_operator),
        "current_org": getattr(profile, "organization", None) if profile else None,
    }
