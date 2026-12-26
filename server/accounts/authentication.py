from rest_framework.authentication import SessionAuthentication
from rest_framework.exceptions import APIException, NotAuthenticated

SESSION_USER_HEADER = "X-Session-User"


class SessionChanged(APIException):
    status_code = 409
    default_detail = "Your session changed. Please try again."
    default_code = "session_changed"


class WebsiteSessionAuthentication(SessionAuthentication):
    """Use the session cookie only when the website says whose session it expects.

    Browsers send the cookie with every request. Without this header, a guest form in a
    browser that is also signed in to the admin would register as that organizer. The
    header holds the user ID the page was loaded for, or "any" to ask who is signed in.
    """

    def authenticate(self, request):
        expected = request.headers.get(SESSION_USER_HEADER)
        if expected is None:
            return None
        user = request._request.user
        if not user.is_authenticated:
            # Not None: a submission would silently turn into a guest one.
            raise NotAuthenticated
        if expected not in ("any", str(user.pk)):
            raise SessionChanged
        self.enforce_csrf(request)
        return user, None

    def authenticate_header(self, request):
        # Without this, DRF answers 403, and the website would not see that a session ended.
        return "Session"
