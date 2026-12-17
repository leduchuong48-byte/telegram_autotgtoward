from telethon import TelegramClient
from forwarding.media_policy import require_download_permission


class DownloadControlledTelegramClient(TelegramClient):
    """Block both disk and memory downloads unless an explicit task scope allows them."""
    async def download_media(self, *args, **kwargs):
        require_download_permission()
        return await super().download_media(*args, **kwargs)

    async def download_file(self, *args, **kwargs):
        require_download_permission()
        return await super().download_file(*args, **kwargs)

    def _iter_download(self, *args, **kwargs):
        require_download_permission()
        return super()._iter_download(*args, **kwargs)
