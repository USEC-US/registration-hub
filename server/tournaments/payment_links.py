"""Validate Facebook payment post links restricted to the club's own page."""

from urllib.parse import unquote, urlsplit

from django.core.exceptions import ValidationError

CLUB_FACEBOOK_PAGE = "hcmusec"
CLUB_FACEBOOK_URL = f"https://facebook.com/{CLUB_FACEBOOK_PAGE}"
FACEBOOK_HOSTS = frozenset(
    {"facebook.com", "www.facebook.com", "m.facebook.com", "web.facebook.com"}
)


def validate_club_facebook_url(value: str) -> None:
    if not value:
        return
    parsed = urlsplit(value)
    unquoted_path = unquote(parsed.path)
    raw_segments = unquoted_path.split("/")
    segments = [segment for segment in raw_segments if segment]
    if (
        value != value.strip()
        or parsed.scheme != "https"
        or parsed.username
        or parsed.password
        or parsed.port is not None
        or parsed.hostname not in FACEBOOK_HOSTS
        or "\\" in unquoted_path
        or any(segment in {".", ".."} for segment in raw_segments)
        or not segments
        or segments[0].lower() != CLUB_FACEBOOK_PAGE
    ):
        raise ValidationError("Enter an https://facebook.com/hcmusec link.")
