"""Shared HTTP response helpers."""

from django.http import HttpResponseBadRequest
from django.utils.deprecation import MiddlewareMixin


class RejectNulBytesMiddleware(MiddlewareMixin):
    """PostgreSQL text cannot hold NUL, so a lookup with one would be a 500."""

    def process_request(self, request):
        if "\x00" in request.path_info or "%00" in request.META.get("QUERY_STRING", ""):
            return HttpResponseBadRequest("NUL bytes are not allowed.")


class PrivateResponseMixin:
    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response
