import json
import logging
import threading
import time
import urllib.request

logger = logging.getLogger(__name__)

REPEAT_AFTER_SECONDS = 600
ATTEMPTS = 3


class DiscordErrorHandler(logging.Handler):
    """Posts unhandled request errors to a Discord webhook.

    Only the method, URL pattern and exception type are sent. The real path, the
    error message and the traceback can contain player data, so they stay in the logs.
    """

    def __init__(self, webhook_url, site):
        super().__init__(logging.ERROR)
        self.webhook_url = webhook_url
        self.site = site
        self.last_sent = {}

    def emit(self, record):
        # A 5xx response returned on purpose, such as a failed health check, has no
        # exception.
        if not record.exc_info or not record.exc_info[0]:
            return
        request = getattr(record, "request", None)
        match = getattr(request, "resolver_match", None)
        method = getattr(request, "method", None) or "?"
        route = f"/{match.route}" if match else "unknown route"
        error = f"{method} {route}: {record.exc_info[0].__name__}"

        now = time.monotonic()
        if now - self.last_sent.get(error, float("-inf")) < REPEAT_AFTER_SECONDS:
            return
        self.last_sent[error] = now
        # In the background, so a slow Discord does not hold up other requests.
        threading.Thread(target=self.send, args=(error,), daemon=True).start()

    def send(self, error):
        for attempt in range(1, ATTEMPTS + 1):
            try:
                self.post(f"Server error on {self.site}\n`{error}`")
                return
            except Exception as failure:  # noqa: BLE001
                if attempt < ATTEMPTS:
                    time.sleep(retry_delay(failure))
                    continue
                # Not the message, which can contain the secret webhook URL.
                logger.warning(
                    "Discord alert not sent: %s %s",
                    type(failure).__name__,
                    getattr(failure, "code", ""),
                )
        # Nobody was told, so the next one must not be skipped as a repeat.
        self.last_sent.pop(error, None)

    def post(self, content):
        request = urllib.request.Request(
            self.webhook_url,
            data=json.dumps(
                {"content": content, "allowed_mentions": {"parse": []}}
            ).encode(),
            headers={
                "Content-Type": "application/json",
                # Discord may block clients without a User-Agent in this format.
                "User-Agent": "DiscordBot (error alerts, 1.0)",
            },
        )
        with urllib.request.urlopen(request, timeout=10):
            pass


def retry_delay(failure):
    """Seconds to wait: what Discord asks for when rate limited, up to a minute."""
    headers = getattr(failure, "headers", None) or {}
    retry_after = headers.get("Retry-After", "")
    return min(int(retry_after), 60) if retry_after.isdecimal() else 5
