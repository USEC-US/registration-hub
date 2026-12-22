from pathlib import Path

from django.conf import settings
from django.views.static import serve


def serve_tournament_media(request, path):
    # The only public uploads. Rooted here so payment proofs stay out of reach.
    return serve(request, path, document_root=Path(settings.MEDIA_ROOT, "tournaments"))
