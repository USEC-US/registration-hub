import gzip
import hmac
import io
import json
import zlib

from django.conf import settings
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .services import fill_source_ports

# The Logpush job is set to smaller batches. See docs/deployment/logging.md.
MAX_UNPACKED_BYTES = 10 * 1024 * 1024


@csrf_exempt
@require_POST
def source_ports(request):
    """Receives Cloudflare Logpush batches: gzip, with one JSON object per line."""
    token = request.headers.get("X-Logpush-Token", "")
    if not settings.LOGPUSH_TOKEN or not hmac.compare_digest(
        token.encode(), settings.LOGPUSH_TOKEN.encode()
    ):
        return HttpResponse(status=403)
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(request.body)) as file:
            body = file.read(MAX_UNPACKED_BYTES + 1)
    except (OSError, EOFError, zlib.error):
        return HttpResponse(status=400)
    if len(body) > MAX_UNPACKED_BYTES:
        return HttpResponse(status=413)

    # A refused batch is lost for good, so skip only the unusable lines.
    ports = {}
    for line in body.splitlines():
        try:
            entry = json.loads(line)
            ray_id, port = entry["RayID"], entry["ClientSrcPort"]
        except (ValueError, KeyError, TypeError):
            continue
        if type(ray_id) is str and type(port) is int and 0 < port < 65536:
            ports[ray_id] = port
    fill_source_ports(ports)
    return HttpResponse(status=200)
