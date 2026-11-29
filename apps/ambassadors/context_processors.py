def ambassador_context(request):
    """Expose `is_ambassador` and `ambassador` to every template."""
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated:
        return {'is_ambassador': False, 'ambassador': None}

    cached = getattr(request, '_ambassador_cache', None)
    if cached is not None:
        return cached

    try:
        amb = user.ambassador_profile
    except Exception:
        amb = None

    result = {
        'is_ambassador': amb is not None and amb.is_active,
        'ambassador': amb,
    }
    request._ambassador_cache = result
    return result