import time

from django.contrib.auth import logout


class IdleTimeoutMiddleware:
    timeout_seconds = 30 * 60
    session_activity_key = "_idle_timeout_last_activity"

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            last_activity = request.session.get(self.session_activity_key)
            now = time.time()
            if (
                isinstance(last_activity, (int, float))
                and now - last_activity >= self.timeout_seconds
            ):
                logout(request)

        response = self.get_response(request)

        if request.user.is_authenticated:
            request.session[self.session_activity_key] = time.time()
            request.session.set_expiry(self.timeout_seconds)

        return response
