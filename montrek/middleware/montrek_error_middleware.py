from django.conf import settings
from django.contrib import messages
from django.http import JsonResponse
from baseclasses.utils import get_safe_redirect_url, htmx_aware_redirect
from django.urls import reverse

from baseclasses.errors.montrek_user_error import (
    MontrekError,
    MontrekNoValidDataError,
)
from baseclasses.views import MontrekApiViewMixin


class MontrekErrorMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        return response

    def process_exception(self, request, exception):
        if isinstance(exception, MontrekError):
            msg = exception.args[0]
            is_rest = MontrekApiViewMixin.is_rest_request(request)
            if isinstance(exception, MontrekNoValidDataError) and is_rest:
                # An API client cannot follow a redirect to a page
                return JsonResponse({"detail": msg}, status=404)
            messages.error(
                request,
                msg,
            )
            if exception.ignores_referer:
                redirect_url = reverse(settings.HOME_URL)
            else:
                redirect_url = get_safe_redirect_url(
                    request, request.META.get("HTTP_REFERER"), reverse("home")
                )
            return htmx_aware_redirect(request, redirect_url)
        return None
