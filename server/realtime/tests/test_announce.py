import pytest
from django.db import transaction

from realtime.announce import announce
from realtime.tests.notifications import captured_notifications

pytestmark = pytest.mark.django_db(transaction=True)


def test_committed_announce_is_delivered():
    def act():
        with transaction.atomic():
            announce("division:7", revision=3)

    assert captured_notifications(act) == [{"topic": "division:7", "revision": 3}]


def test_rolled_back_announce_is_not_delivered():
    def act():
        with transaction.atomic():
            announce("division:7", revision=3)
            transaction.set_rollback(True)

    assert captured_notifications(act) == []


def test_identical_announcements_in_one_transaction_deliver_once():
    def act():
        with transaction.atomic():
            announce("registration:5")
            announce("registration:5")

    assert captured_notifications(act) == [{"topic": "registration:5"}]


def test_invalid_topic_is_refused():
    with pytest.raises(ValueError):
        announce("stage:1")
