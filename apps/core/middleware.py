# apps/core/middleware.py  (NEW FILE)

from .school import resolve_current_school


class CurrentSchoolMiddleware:
    """Attach request.school. Must sit AFTER SessionMiddleware and AuthenticationMiddleware."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.school = resolve_current_school(request)
        return self.get_response(request)