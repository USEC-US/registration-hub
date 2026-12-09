from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from rest_framework_simplejwt.authentication import JWTAuthentication

from realtime.listener import ensure_listener
from realtime.topics import ALL_GROUP, group_name, parse_topic
from registrations.permissions import authorize_registration

MAX_TOPICS = 20
MALFORMED = 4400


@database_sync_to_async
def _may_read_registration(topic, access_token, registration_access):
    try:
        user = None
        if registration_access is None and access_token is not None:
            authenticator = JWTAuthentication()
            user = authenticator.get_user(
                authenticator.get_validated_token(access_token)
            )
        authorize_registration(
            int(topic.split(":")[1]), credential=registration_access, user=user
        )
    except Exception:  # noqa: BLE001 - every failure must look the same to the client
        return False
    return True


class RealtimeConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        self.topics: set[str] = set()
        ensure_listener()
        await self.channel_layer.group_add(ALL_GROUP, self.channel_name)
        await self.accept()

    async def disconnect(self, code):
        await self.channel_layer.group_discard(ALL_GROUP, self.channel_name)
        for topic in self.topics:
            await self.channel_layer.group_discard(group_name(topic), self.channel_name)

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
        try:
            return await super().decode_json(text_data)
        except ValueError:
            return None

    async def _subscribe(self, topic, content):
        if topic not in self.topics and len(self.topics) >= MAX_TOPICS:
            allowed = False
        elif topic.startswith("registration:"):
            allowed = await _may_read_registration(
                topic, content.get("access_token"), content.get("registration_access")
            )
        else:
            allowed = True
        if allowed:
            self.topics.add(topic)
            await self.channel_layer.group_add(group_name(topic), self.channel_name)
        await self.send_json(
            {"type": "subscribed" if allowed else "denied", "topic": topic}
        )

    async def _unsubscribe(self, topic):
        self.topics.discard(topic)
        await self.channel_layer.group_discard(group_name(topic), self.channel_name)

    async def realtime_changed(self, event):
        message = {"type": "changed", "topic": event["topic"]}
        if "revision" in event:
            message["revision"] = event["revision"]
        await self.send_json(message)

    async def realtime_resync(self, event):
        await self.send_json({"type": "resync"})
