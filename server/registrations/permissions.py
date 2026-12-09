from rest_framework.permissions import BasePermission


class IsRegistrationSubmitter(BasePermission):
    message = "You can only access registrations you submitted."

    def has_object_permission(self, request, view, obj) -> bool:
        return (
            request.user.is_authenticated
            and request.user.pk is not None
            and obj.submitted_by_id == request.user.pk
        )


def _authorize_registration(registration_id, *, credential, user):
    """A supplied credential must succeed; it never falls through to JWT authority."""
    from django.http import Http404
    from rest_framework.exceptions import ValidationError

    from .access import resolve_registration_access
    from .models import Registration

    if credential is not None:
        try:
            access = resolve_registration_access(
                credential, registration_id=registration_id
            )
        except ValidationError as error:  # malformed credential
            raise Http404("Saved registration not found.") from error
        return access.registration, access
    if user is not None and user.is_authenticated and user.pk is not None:
        try:
            return Registration.objects.get(
                pk=registration_id, submitted_by_id=user.pk
            ), None
        except Registration.DoesNotExist:
            pass
    raise Http404("Saved registration not found.")


def authorize_registration(registration_id, *, credential, user):
    """The registration, or Http404 for every kind of refusal."""
    return _authorize_registration(registration_id, credential=credential, user=user)[0]


def resolve_private_registration(request, registration_id):
    return _authorize_registration(
        registration_id,
        credential=request.headers.get("X-Registration-Access"),
        user=request.user,
    )
