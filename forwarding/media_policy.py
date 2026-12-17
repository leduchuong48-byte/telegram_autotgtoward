"""Task-local media download policy and cancellation-safe temporary storage."""
from __future__ import annotations

import contextvars
import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

_download_allowed = contextvars.ContextVar('telegram_media_download_allowed', default=False)


class DownloadForbidden(RuntimeError):
    pass


@contextmanager
def download_scope(allowed: bool):
    token = _download_allowed.set(bool(allowed))
    try:
        yield
    finally:
        _download_allowed.reset(token)


def require_download_permission():
    if not _download_allowed.get():
        raise DownloadForbidden('允许转发的来源禁止下载媒体；请使用原生转发或服务器媒体引用')


async def source_requires_download(event) -> bool:
    """Only a positively identified protected source may use legacy downloads."""
    message = event.message
    chat = getattr(event, 'chat', None) or getattr(message, 'chat', None)
    if chat is None and hasattr(event, 'get_chat'):
        chat = await event.get_chat()
    return getattr(chat, 'noforwards', False) is True


async def materialize_media(context, message):
    if not getattr(context, 'downloads_allowed', False):
        raise DownloadForbidden('此任务禁止下载媒体')
    from utils.constants import TEMP_DIR
    directory = getattr(context, 'media_temp_directory', None)
    if directory is None:
        Path(TEMP_DIR).mkdir(parents=True, exist_ok=True)
        directory = tempfile.mkdtemp(prefix='job-', dir=TEMP_DIR)
        # Register BEFORE the await; partial files are removed on cancellation.
        context.media_temp_directory = directory
    with download_scope(True):
        file_path = await message.download_media(str(directory) + os.sep)
    if file_path and file_path not in context.media_files:
        context.media_files.append(file_path)
    return file_path


def cleanup_media_directory(context):
    directory = getattr(context, 'media_temp_directory', None)
    if directory:
        shutil.rmtree(directory)
        context.media_temp_directory = None


def cleanup_abandoned_downloads(root):
    """Called at startup before workers; only directories owned by this helper."""
    root = Path(root)
    if root.exists():
        for directory in root.glob('job-*'):
            if directory.is_dir() and not directory.is_symlink():
                shutil.rmtree(directory)
