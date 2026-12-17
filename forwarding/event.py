from __future__ import annotations


class QueuedMessageEvent:
    """Minimal event adapter used when a persisted job is replayed."""

    def __init__(self, message, client, chat_id, job) -> None:
        self.message = message
        self.client = client
        self.chat_id = chat_id
        self.forward_job = job
        self._sender = getattr(message, "sender", None)

    @property
    def chat(self):
        return getattr(self.message, "chat", None)

    @property
    def sender_id(self):
        return getattr(self.message, "sender_id", None)

    @property
    def sender(self):
        """Expose the cached sender expected by the live Telethon event API."""
        return self._sender or getattr(self.message, "sender", None)

    async def get_chat(self):
        getter = getattr(self.message, "get_chat", None)
        if getter:
            chat = await getter()
            if chat is not None:
                return chat
        return await self.client.get_entity(self.chat_id)
