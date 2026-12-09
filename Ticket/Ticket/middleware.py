import logging
import time

from django.core.cache import cache
from django.contrib.auth import logout
from django.http import JsonResponse
from django.urls import Resolver404, resolve
from redis.exceptions import RedisError


logger = logging.getLogger(__name__)

API_URL_NAMES = {
    "register",
    "varification_code",
    "resend_code",
    "login",
    "session_activity",
    "book_seat",
    "hold_seat",
    "start_ticket_payment",
    "abandon_ticket_payment",
    "superuser_login",
    "admin_profile_create",
    "admin_profile_get",
    "admin_profile_edit",
    "admin_profile_delete",
    "train_create",
    "train_export",
    "train_import",
    "train_get",
    "train_edit",
    "train_delete",
    "schedule_create",
    "schedule_export",
    "schedule_import",
    "schedule_get",
    "schedule_edit",
    "schedule_delete",
    "driver_create",
    "driver_get",
    "driver_edit",
    "driver_delete",
    "admin_profile_update",
}


class ApiRateLimitMiddleware:
    limit = 100
    window_seconds = 60
    cache_timeout_seconds = 120

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if self._is_api_request(request):
            now = time.time()
            window_id = int(now // self.window_seconds)
            identity = self._get_identity(request)
            cache_key = f"api-rate-limit:{window_id}:{identity}"

            try:
                if cache.add(cache_key, 1, self.cache_timeout_seconds):
                    request_count = 1
                else:
                    request_count = cache.incr(cache_key)
            except RedisError:
                logger.exception("API rate-limit cache is unavailable.")
                return JsonResponse(
                    {"error": "Rate limiting is temporarily unavailable."},
                    status=503,
                )

            if request_count > self.limit:
                retry_after = self.window_seconds - (int(now) % self.window_seconds)
                response = JsonResponse(
                    {"error": "API rate limit exceeded. Try again shortly."},
                    status=429,
                )
                response["Retry-After"] = str(retry_after)
                return response

        return self.get_response(request)

    @staticmethod
    def _is_api_request(request):
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return True
        if "application/json" in request.headers.get("Accept", ""):
            return True
        try:
            return resolve(request.path_info).url_name in API_URL_NAMES
        except Resolver404:
            return False

    @staticmethod
    def _get_identity(request):
        if request.user.is_authenticated:
            return f"user:{request.user.pk}"
        return f"ip:{request.META.get('REMOTE_ADDR', 'unknown')}"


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
