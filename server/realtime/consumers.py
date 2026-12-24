import time

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from rest_framework_simplejwt.authentication import JWTAuthentication

from realtime.listener import ensure_listener
from realtime.topics import ALL_GROUP, group_name, parse_topic
from registrations.permissions import authorize_registration
from tournaments.models import TournamentGame

MAX_TOPICS = 20
MAX_MESSAGE_BYTES = 4096
MAX_DENIALS = 5
MALFORMED = 4400
RATE_DENIED = 4429


@database_sync_to_async
def _may_read_registration(topic, access_token, registration_access):
    try:
        user = None
        expires_at = None
        if registration_access is None and access_token is not None:
            authenticator = JWTAuthentication()
            validated_token = authenticator.get_validated_token(access_token)
            user = authenticator.get_user(validated_token)
            exp = validated_token.get("exp")
            if isinstance(exp, (int, float)):
                expires_at = float(exp)
        authorize_registration(
            int(topic.split(":")[1]), credential=registration_access, user=user
        )
    except Exception:  # noqa: BLE001 - every failure must look the same to the client
        return False, None
    return True, expires_at


@database_sync_to_async
def _is_public_division(topic):
    return TournamentGame.objects.filter(
        pk=int(topic.split(":")[1]), tournament__is_published=True
    ).exists()


class RealtimeConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        self.topics: set[str] = set()
        self.topic_expiries: dict[str, float] = {}
        self.denials = 0
        ensure_listener()
        await self.channel_layer.group_add(ALL_GROUP, self.channel_name)
        await self.accept()

    async def disconnect(self, code):
        await self.channel_layer.group_discard(ALL_GROUP, self.channel_name)
        for topic in self.topics:
            await self.channel_layer.group_discard(group_name(topic), self.channel_name)

    async def receive(self, text_data=None, bytes_data=None, **kwargs):
        if not text_data:
            await self.close(code=MALFORMED)
            return
        await super().receive(text_data=text_data, **kwargs)

    async def receive_json(self, content, **kwargs):
        kind = content.get("type") if isinstance(content, dict) else None
        topic = (
            parse_topic(content.get("topic"))
            if kind in ("subscribe", "unsubscribe")
            else None
        )
        if topic is None:
            await self.close(code=MALFORMED)
        elif kind == "subscribe":
            await self._subscribe(topic, content)
        else:
            await self._unsubscribe(topic)

    async def decode_json(self, text_data):
        if len(text_data.encode("utf-8")) > MAX_MESSAGE_BYTES:
            return None
        try:
            return await super().decode_json(text_data)
        except ValueError:
            return None

    async def _subscribe(self, topic, content):
        expires_at = None
        if topic not in self.topics and len(self.topics) >= MAX_TOPICS:
            allowed = False
        elif topic.startswith("registration:"):
            allowed, expires_at = await _may_read_registration(
                topic, content.get("access_token"), content.get("registration_access")
            )
        else:
            allowed = await _is_public_division(topic)
        if allowed:
            self.topics.add(topic)
            if expires_at is not None:
                self.topic_expiries[topic] = expires_at
            else:
                self.topic_expiries.pop(topic, None)
            await self.channel_layer.group_add(group_name(topic), self.channel_name)
        await self.send_json(
            {"type": "subscribed" if allowed else "denied", "topic": topic}
        )
        if not allowed and topic.startswith("registration:"):
            self.denials += 1
            if self.denials >= MAX_DENIALS:
                await self.close(code=RATE_DENIED)

    async def _unsubscribe(self, topic):
        self.topics.discard(topic)
        self.topic_expiries.pop(topic, None)
        await self.channel_layer.group_discard(group_name(topic), self.channel_name)

    async def realtime_changed(self, event):
        topic = event["topic"]
        expires_at = self.topic_expiries.get(topic)
        if expires_at is not None and time.time() >= expires_at:
            await self._unsubscribe(topic)
            await self.send_json({"type": "expired", "topic": topic})
            return
        message = {"type": "changed", "topic": topic}
        if "revision" in event:
            message["revision"] = event["revision"]
        await self.send_json(message)

    async def realtime_resync(self, event):
        await self.send_json({"type": "resync"})
