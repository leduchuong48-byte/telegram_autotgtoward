from types import SimpleNamespace

import pytest

from filters.base_filter import BaseFilter
from filters.filter_chain import FilterChain


class MaterializingStopFilter(BaseFilter):
    def __init__(self, media_path):
        super().__init__()
        self._media_path = media_path

    async def process(self, context):
        return await self._process(context)

    async def _process(self, context):
        context.media_files.append(str(self._media_path))
        return False


@pytest.mark.asyncio
async def test_filter_chain_cleans_materialized_media_on_early_exit(tmp_path):
    media_path = tmp_path / "materialized-media.bin"
    media_path.write_bytes(b"payload")
    message = SimpleNamespace(
        text="message",
        buttons=None,
        grouped_id=None,
    )
    event = SimpleNamespace(message=message)
    chain = FilterChain().add_filter(MaterializingStopFilter(media_path))

    result = await chain.process(
        SimpleNamespace(),
        event,
        "-100123",
        SimpleNamespace(),
    )

    assert result["ok"] is False
    assert media_path.exists() is False
