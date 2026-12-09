import json

from asgiref.testing import ApplicationCommunicator


class WebsocketCommunicator(ApplicationCommunicator):
    """A minimal stand-in for channels.testing's, which imports daphne (not installed)."""

    def __init__(self, application, path):
        super().__init__(
            application,
            {
                "type": "websocket",
                "path": path,
                "raw_path": path.encode(),
                "query_string": b"",
                "headers": [],
                "subprotocols": [],
                "scheme": "ws",
                "server": ("testserver", 80),
                "client": ("127.0.0.1", 1),
                "root_path": "",
            },
        )

    async def connect(self, timeout=1):
        await self.send_input({"type": "websocket.connect"})
        output = await self.receive_output(timeout)
        return output["type"] == "websocket.accept", output.get("subprotocol")

    async def send_to(self, text_data):
        await self.send_input({"type": "websocket.receive", "text": text_data})

    async def send_json_to(self, data):
        await self.send_to(json.dumps(data))

    async def receive_json_from(self, timeout=1):
        output = await self.receive_output(timeout)
        assert output["type"] == "websocket.send", output
        return json.loads(output["text"])

    async def disconnect(self, code=1000, timeout=1):
        await self.send_input({"type": "websocket.disconnect", "code": code})
        await self.wait(timeout)
