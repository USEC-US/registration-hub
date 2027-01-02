import gzip
import json

from django.test import Client, TestCase, override_settings

from activity.models import ActivityEvent
from activity.services import RequestOrigin, record_activity

URL = "/api/activity/source-ports/"


@override_settings(LOGPUSH_TOKEN="secret")
class SourcePortTests(TestCase):
    def setUp(self):
        # Logpush has no session or CSRF token.
        self.client = Client(enforce_csrf_checks=True)
        self.event = self.record("aaaa")

    def record(self, ray_id):
        return record_activity(
            ActivityEvent.Kind.LOGIN, origin=RequestOrigin("203.0.113.9", ray_id)
        )

    def send(self, body, token="secret"):
        headers = {} if token is None else {"X-Logpush-Token": token}
        return self.client.post(
            URL,
            body,
            content_type="application/x-ndjson",
            headers={"Content-Encoding": "gzip", **headers},
        )

    def push(self, body, token="secret"):
        return self.send(gzip.compress(body), token)

    def port(self, event=None):
        event = event or self.event
        event.refresh_from_db()
        return event.source_port

    def test_the_port_is_filled_in_by_ray_id(self):
        other = self.record("bbbb")

        response = self.push(
            b'{"RayID":"aaaa","ClientSrcPort":51234,'
            b'"EdgeStartTimestamp":"2026-12-30T00:00:00Z"}\n'
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual((self.port(), self.port(other)), (51234, None))

    def test_every_event_of_one_request_gets_the_port(self):
        proof = self.record("aaaa")

        self.push(b'{"RayID":"aaaa","ClientSrcPort":51234}\n')

        self.assertEqual((self.port(), self.port(proof)), (51234, 51234))

    def test_only_the_token_opens_it(self):
        body = b'{"RayID":"aaaa","ClientSrcPort":51234}\n'
        for token in ("wrong", "", None, "sécret"):
            with self.subTest(token=token):
                self.assertEqual(self.push(body, token).status_code, 403)
        with override_settings(LOGPUSH_TOKEN=""):
            self.assertEqual(self.push(body, "").status_code, 403)
            self.assertEqual(self.push(body, None).status_code, 403)

        self.assertIsNone(self.port())

    def test_only_post_is_allowed(self):
        self.assertEqual(self.client.get(URL).status_code, 405)

    def test_cloudflares_test_upload_is_accepted(self):
        self.assertEqual(self.push(b'{"content":"test"}').status_code, 200)

    def test_unreadable_bodies_are_refused(self):
        whole = gzip.compress(b'{"RayID":"aaaa","ClientSrcPort":51234}\n')
        corrupt = whole[:12] + b"\xff\xff\xff" + whole[15:]
        for name, body in {
            "not gzip": b"{}",
            "cut off": whole[:-9],
            "corrupt": corrupt,
        }.items():
            with self.subTest(name):
                self.assertEqual(self.send(body).status_code, 400)

    def test_a_small_upload_cannot_unpack_into_a_huge_one(self):
        self.assertEqual(self.push(b" " * (10 * 1024 * 1024 + 1)).status_code, 413)
        self.assertEqual(self.push(b" " * (10 * 1024 * 1024)).status_code, 200)

    def test_repeated_batches_keep_the_first_port(self):
        self.push(b'{"RayID":"aaaa","ClientSrcPort":51234}\n')
        self.push(b'{"RayID":"aaaa","ClientSrcPort":9}\n')

        self.assertEqual(self.port(), 51234)

    def test_unknown_ray_ids_are_ignored(self):
        response = self.push(b'{"RayID":"cccc","ClientSrcPort":51234}\n')

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(self.port())

    def test_events_without_a_ray_id_never_match(self):
        direct = self.record("")

        self.push(b'{"RayID":"","ClientSrcPort":51234}\n')

        self.assertIsNone(self.port(direct))

    def test_broken_lines_do_not_spoil_the_batch(self):
        for ray in ("b0", "b1", "b2", "b3", "b4"):
            self.record(ray)

        response = self.push(
            b"{broken\n"
            b"\xff\xfe\n"
            b"[1]\n"
            b'{"RayID":["b0"],"ClientSrcPort":1}\n'
            b'{"RayID":"b0","ClientSrcPort":0}\n'
            b'{"RayID":"b1","ClientSrcPort":70000}\n'
            b'{"RayID":"b2","ClientSrcPort":"5"}\n'
            b'{"RayID":"b3","ClientSrcPort":true}\n'
            b'{"RayID":"b4"}\n'
            b'{"RayID":"\\u0000","ClientSrcPort":5}\n'
            b"\n"
            b'{"RayID":"aaaa","ClientSrcPort":51234}\n'
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.port(), 51234)
        self.assertEqual(
            ActivityEvent.objects.filter(source_port__isnull=False).count(), 1
        )

    def test_the_port_is_printed_for_the_second_copy(self):
        with (
            self.assertLogs("activity", "INFO") as logs,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.push(b'{"RayID":"aaaa","ClientSrcPort":51234}\n')

        self.assertEqual(
            [json.loads(record.getMessage()) for record in logs.records],
            [{"activity": "source_port", "ray_id": "aaaa", "source_port": 51234}],
        )
