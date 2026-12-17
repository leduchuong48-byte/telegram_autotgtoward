from forwarding.telethon_transport import should_hide_forward_source, set_privacy_mode
from forwarding.comment_transport import normalize_comment_forward_scope, normalize_comment_forward_max_count
from utils.rule_setting_guide import GUIDE, SECTIONS
from fastapi import APIRouter, Depends, status, Request
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from models.models import (
    get_session,
    User,
    ForwardRule,
    Keyword,
    MediaTypes,
    MediaExtensions,
    RuleSync,
    Chat,
    ReplaceRule,
    PushConfig,
    ForwardReceipt,
    ForwardJobRecord,
)
from typing import List
from sqlalchemy.orm import joinedload
from sqlalchemy import func
from .auth import get_current_user
from datetime import datetime
import logging
import asyncio
import re
from enum import Enum
from utils.common import get_db_ops, get_user_client, get_bot_client, get_user_id
import os
import pytz
from utils.settings import load_ai_models, load_summary_times, load_delay_times
from ai.openai_base_provider import OpenAIBaseProvider
from utils.chat_id import normalize_chat_peer_key, build_chat_id_aliases
from web.app.core.app_state import build_app_state
from managers.backfill_manager import (
    BackfillParams,
    start_backfill_task,
    start_video_forward_task,
    get_backfill_status,
    stop_backfill_task_by_rule,
    _get_env_bool,
    _get_env_float,
    _get_env_int,
)
from enums.enums import ForwardMode, AddMode, CompareMode, HandleMode, MessageMode, PreviewMode
from forwarding.mode import ForwardingMode, get_forwarding_mode
from scheduler.summary_scheduler import SummaryScheduler

# 配置日志
logger = logging.getLogger(__name__)
summary_run_tasks = {}
summary_run_status = {}


async def load_runtime_ai_models():
    try:
        models = await OpenAIBaseProvider().get_models()
        if models:
            return models
    except Exception as exc:
        logger.warning("WebUI 拉取实时 AI 模型失败: %s", exc)
    return load_ai_models("list")


async def init_db_ops():
    return await get_db_ops()

def _enum_value(value, default=None):
    if value is None:
        return default
    if isinstance(value, Enum):
        return value.value
    return value


def _parse_forward_mode(value, fallback: ForwardMode) -> ForwardMode:
    if isinstance(value, ForwardMode):
        return value
    if isinstance(value, str):
        for mode in ForwardMode:
            if mode.value == value:
                return mode
    return fallback


def _parse_add_mode(value, fallback: AddMode) -> AddMode:
    if isinstance(value, AddMode):
        return value
    if isinstance(value, str):
        for mode in AddMode:
            if mode.value == value:
                return mode
    return fallback


def _parse_compare_mode(value, fallback: CompareMode) -> CompareMode:
    if isinstance(value, CompareMode):
        return value
    if isinstance(value, str):
        for mode in CompareMode:
            if mode.value == value:
                return mode
    return fallback


def _normalize_list(value) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw_items = re.split(r"[\n,]+", value)
    elif isinstance(value, list):
        raw_items = value
    else:
        raw_items = list(value)

    seen = set()
    items = []
    for item in raw_items:
        if item is None:
            continue
        text = str(item).strip()
        if not text:
            continue
        if text in seen:
            continue
        seen.add(text)
        items.append(text)
    return items


def _parse_handle_mode(value, fallback: HandleMode) -> HandleMode:
    if isinstance(value, HandleMode):
        return value
    if isinstance(value, str):
        for mode in HandleMode:
            if mode.value == value or mode.name == value:
                return mode
    return fallback


def _parse_message_mode(value, fallback: MessageMode) -> MessageMode:
    if isinstance(value, MessageMode):
        return value
    if isinstance(value, str):
        for mode in MessageMode:
            if mode.value == value or mode.name == value:
                return mode
    return fallback


def _parse_preview_mode(value, fallback: PreviewMode) -> PreviewMode:
    if isinstance(value, PreviewMode):
        return value
    if isinstance(value, str):
        for mode in PreviewMode:
            if mode.value == value or mode.name == value:
                return mode
    return fallback


def _parse_datetime(text: str, timezone) -> datetime:
    formats = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d")
    for fmt in formats:
        try:
            dt = datetime.strptime(text, fmt)
            if fmt == "%Y-%m-%d":
                dt = dt.replace(hour=0, minute=0, second=0)
            return timezone.localize(dt)
        except ValueError:
            continue
    raise ValueError("时间格式错误，请使用 YYYY-MM-DD 或 YYYY-MM-DD HH:MM[:SS]")


def _serialize_rule_filters(rule: ForwardRule) -> dict:
    keywords = rule.keywords or []
    blacklist = [k.keyword for k in keywords if k.is_blacklist and not k.is_regex]
    blacklist_regex = [k.keyword for k in keywords if k.is_blacklist and k.is_regex]
    whitelist = [k.keyword for k in keywords if not k.is_blacklist and not k.is_regex]
    whitelist_regex = [k.keyword for k in keywords if not k.is_blacklist and k.is_regex]

    media_types = rule.media_types
    media_types_data = {
        "photo": bool(getattr(media_types, "photo", False)),
        "document": bool(getattr(media_types, "document", False)),
        "video": bool(getattr(media_types, "video", False)),
        "audio": bool(getattr(media_types, "audio", False)),
        "voice": bool(getattr(media_types, "voice", False)),
        "text": bool(getattr(media_types, "text", False))
    }

    media_extensions = [item.extension for item in (rule.media_extensions or [])]

    return {
        "forward_mode": _enum_value(rule.forward_mode, ForwardMode.BLACKLIST.value),
        "enable_reverse_blacklist": bool(rule.enable_reverse_blacklist),
        "enable_reverse_whitelist": bool(rule.enable_reverse_whitelist),
        "keyword_blacklist": blacklist,
        "keyword_blacklist_regex": blacklist_regex,
        "keyword_whitelist": whitelist,
        "keyword_whitelist_regex": whitelist_regex,
        "enable_media_type_filter": bool(rule.enable_media_type_filter),
        "media_type_filter_mode": _enum_value(rule.media_type_filter_mode, AddMode.BLACKLIST.value),
        "media_types": media_types_data,
        "enable_media_size_filter": bool(rule.enable_media_size_filter),
        "max_media_size": rule.max_media_size,
        "media_size_filter_mode": _enum_value(rule.media_size_filter_mode, CompareMode.LESS.value),
        "is_send_over_media_size_message": bool(rule.is_send_over_media_size_message),
        "enable_media_duration_filter": bool(rule.enable_media_duration_filter),
        "media_duration_minutes": rule.media_duration_minutes,
        "media_duration_filter_mode": _enum_value(rule.media_duration_filter_mode, CompareMode.LESS.value),
        "enable_extension_filter": bool(rule.enable_extension_filter),
        "extension_filter_mode": _enum_value(rule.extension_filter_mode, AddMode.BLACKLIST.value),
        "media_extensions": media_extensions,
        "media_allow_text": bool(rule.media_allow_text)
    }


def _apply_rule_filters_to_rule(target_rule: ForwardRule, db_session, payload: dict) -> None:
    forward_mode = _parse_forward_mode(payload.get("forward_mode"), target_rule.forward_mode)
    media_type_mode = _parse_add_mode(payload.get("media_type_filter_mode"), target_rule.media_type_filter_mode)
    extension_mode = _parse_add_mode(payload.get("extension_filter_mode"), target_rule.extension_filter_mode)
    media_size_mode = _parse_compare_mode(payload.get("media_size_filter_mode"), target_rule.media_size_filter_mode)
    media_duration_mode = _parse_compare_mode(payload.get("media_duration_filter_mode"), target_rule.media_duration_filter_mode)

    keyword_blacklist = _normalize_list(payload.get("keyword_blacklist", []))
    keyword_blacklist_regex = _normalize_list(payload.get("keyword_blacklist_regex", []))
    keyword_whitelist = _normalize_list(payload.get("keyword_whitelist", []))
    keyword_whitelist_regex = _normalize_list(payload.get("keyword_whitelist_regex", []))
    update_keywords = any(
        key in payload for key in [
            "keyword_blacklist", "keyword_blacklist_regex",
            "keyword_whitelist", "keyword_whitelist_regex"
        ]
    )

    media_types_payload = payload.get("media_types")
    update_media_types = isinstance(media_types_payload, dict)
    media_types_data = {
        "photo": bool(media_types_payload.get("photo")) if update_media_types else False,
        "document": bool(media_types_payload.get("document")) if update_media_types else False,
        "video": bool(media_types_payload.get("video")) if update_media_types else False,
        "audio": bool(media_types_payload.get("audio")) if update_media_types else False,
        "voice": bool(media_types_payload.get("voice")) if update_media_types else False,
        "text": bool(media_types_payload.get("text")) if update_media_types else False
    }

    media_extensions = _normalize_list(payload.get("media_extensions", []))
    media_extensions = [ext.lstrip('.').lower() for ext in media_extensions if ext]
    update_media_extensions = "media_extensions" in payload

    target_rule.forward_mode = forward_mode
    if "enable_reverse_blacklist" in payload:
        target_rule.enable_reverse_blacklist = bool(payload.get("enable_reverse_blacklist"))
    if "enable_reverse_whitelist" in payload:
        target_rule.enable_reverse_whitelist = bool(payload.get("enable_reverse_whitelist"))
    if "add_mode" in payload:
        target_rule.add_mode = _parse_add_mode(payload.get("add_mode"), target_rule.add_mode)
    if "is_filter_user_info" in payload:
        target_rule.is_filter_user_info = bool(payload.get("is_filter_user_info"))

    if "enable_media_type_filter" in payload:
        target_rule.enable_media_type_filter = bool(payload.get("enable_media_type_filter"))
    target_rule.media_type_filter_mode = media_type_mode

    if "enable_media_size_filter" in payload:
        target_rule.enable_media_size_filter = bool(payload.get("enable_media_size_filter"))
    if "max_media_size" in payload:
        target_rule.max_media_size = int(payload.get("max_media_size") or 0)
    target_rule.media_size_filter_mode = media_size_mode
    if "is_send_over_media_size_message" in payload:
        target_rule.is_send_over_media_size_message = bool(payload.get("is_send_over_media_size_message"))

    if "enable_media_duration_filter" in payload:
        target_rule.enable_media_duration_filter = bool(payload.get("enable_media_duration_filter"))
    if "media_duration_minutes" in payload:
        target_rule.media_duration_minutes = int(payload.get("media_duration_minutes") or 0)
    target_rule.media_duration_filter_mode = media_duration_mode

    if "enable_extension_filter" in payload:
        target_rule.enable_extension_filter = bool(payload.get("enable_extension_filter"))
    target_rule.extension_filter_mode = extension_mode
    if "media_allow_text" in payload:
        target_rule.media_allow_text = bool(payload.get("media_allow_text"))

    if update_media_types:
        media_types = db_session.query(MediaTypes).filter_by(rule_id=target_rule.id).first()
        if not media_types:
            media_types = MediaTypes(rule_id=target_rule.id)
            db_session.add(media_types)
        for field, value in media_types_data.items():
            setattr(media_types, field, value)

    if update_media_extensions:
        db_session.query(MediaExtensions).filter(MediaExtensions.rule_id == target_rule.id).delete()
        for ext in media_extensions:
            if not ext:
                continue
            db_session.add(MediaExtensions(rule_id=target_rule.id, extension=ext))

    if update_keywords:
        db_session.query(Keyword).filter(Keyword.rule_id == target_rule.id).delete()
        for keyword in keyword_blacklist:
            db_session.add(Keyword(
                rule_id=target_rule.id,
                keyword=keyword,
                is_regex=False,
                is_blacklist=True
            ))
        for keyword in keyword_blacklist_regex:
            db_session.add(Keyword(
                rule_id=target_rule.id,
                keyword=keyword,
                is_regex=True,
                is_blacklist=True
            ))
        for keyword in keyword_whitelist:
            db_session.add(Keyword(
                rule_id=target_rule.id,
                keyword=keyword,
                is_regex=False,
                is_blacklist=False
            ))
        for keyword in keyword_whitelist_regex:
            db_session.add(Keyword(
                rule_id=target_rule.id,
                keyword=keyword,
                is_regex=True,
                is_blacklist=False
            ))


async def _apply_rule_filters(rule_id: int, payload: dict) -> tuple[bool, str, int]:
    db_session = get_session()
    try:
        db_ops_instance = await init_db_ops()

        rule = db_session.query(ForwardRule).filter(ForwardRule.id == rule_id).first()
        if not rule:
            return False, "规则不存在", status.HTTP_404_NOT_FOUND

        updated_rule_ids = []
        _apply_rule_filters_to_rule(rule, db_session, payload)
        updated_rule_ids.append(rule.id)

        if rule.enable_sync:
            sync_rules = db_session.query(RuleSync).filter(RuleSync.rule_id == rule.id).all()
            for sync_rule in sync_rules:
                target_rule = db_session.query(ForwardRule).get(sync_rule.sync_rule_id)
                if not target_rule:
                    continue
                _apply_rule_filters_to_rule(target_rule, db_session, payload)
                updated_rule_ids.append(target_rule.id)

        db_session.commit()

        if db_ops_instance:
            for updated_id in updated_rule_ids:
                await db_ops_instance.sync_to_server(db_session, updated_id)

        return True, "筛选设置已更新", status.HTTP_200_OK
    except Exception as e:
        db_session.rollback()
        logger.error(f"更新筛选设置失败: {str(e)}")
        return False, f"更新筛选设置失败: {str(e)}", status.HTTP_500_INTERNAL_SERVER_ERROR
    finally:
        db_session.close()


def _serialize_rule_detail(rule: ForwardRule, db_session) -> dict:
    filters = _serialize_rule_filters(rule)
    keywords = {
        "forward_mode": filters.get("forward_mode"),
        "add_mode": _enum_value(rule.add_mode, AddMode.BLACKLIST.value),
        "enable_reverse_blacklist": filters.get("enable_reverse_blacklist"),
        "enable_reverse_whitelist": filters.get("enable_reverse_whitelist"),
        "is_filter_user_info": bool(rule.is_filter_user_info),
        "blacklist": filters.get("keyword_blacklist", []),
        "blacklist_regex": filters.get("keyword_blacklist_regex", []),
        "whitelist": filters.get("keyword_whitelist", []),
        "whitelist_regex": filters.get("keyword_whitelist_regex", []),
        "is_replace": bool(rule.is_replace),
    }
    media_filters = {
        "enable_media_type_filter": filters.get("enable_media_type_filter"),
        "media_type_filter_mode": filters.get("media_type_filter_mode"),
        "media_types": filters.get("media_types", {}),
        "enable_media_size_filter": filters.get("enable_media_size_filter"),
        "max_media_size": filters.get("max_media_size"),
        "media_size_filter_mode": filters.get("media_size_filter_mode"),
        "is_send_over_media_size_message": filters.get("is_send_over_media_size_message"),
        "enable_media_duration_filter": filters.get("enable_media_duration_filter"),
        "media_duration_minutes": filters.get("media_duration_minutes"),
        "media_duration_filter_mode": filters.get("media_duration_filter_mode"),
        "enable_extension_filter": filters.get("enable_extension_filter"),
        "extension_filter_mode": filters.get("extension_filter_mode"),
        "media_extensions": filters.get("media_extensions", []),
        "media_allow_text": filters.get("media_allow_text"),
    }
    replace_rules = db_session.query(ReplaceRule).filter(ReplaceRule.rule_id == rule.id).all()
    replace_rules_data = [
        {
            "id": item.id,
            "pattern": item.pattern,
            "content": item.content or "",
        }
        for item in replace_rules
    ]
    push_configs = db_session.query(PushConfig).filter(PushConfig.rule_id == rule.id).all()
    push_configs_data = [
        {
            "id": item.id,
            "push_channel": item.push_channel,
            "enable_push_channel": bool(item.enable_push_channel),
            "media_send_mode": item.media_send_mode,
        }
        for item in push_configs
    ]

    basic = {
        "enable_rule": bool(rule.enable_rule),
        "use_bot": bool(rule.use_bot),
        "handle_mode": _enum_value(rule.handle_mode, HandleMode.FORWARD.value),
        "message_mode": _enum_value(rule.message_mode, MessageMode.MARKDOWN.value),
        "is_preview": _enum_value(rule.is_preview, PreviewMode.FOLLOW.value),
        "enable_push": bool(rule.enable_push),
        "enable_only_push": bool(rule.enable_only_push),
        "enable_sync": bool(rule.enable_sync),
        "source_chat_id": rule.source_chat.telegram_chat_id if rule.source_chat else "",
        "target_chat_id": rule.target_chat.telegram_chat_id if rule.target_chat else "",
        "source_chat_name": rule.source_chat.name if rule.source_chat else "",
        "target_chat_name": rule.target_chat.name if rule.target_chat else "",
    }

    style = {
        "strict_hide_sender": should_hide_forward_source(rule),
        "hide_forward_source": should_hide_forward_source(rule),
        "is_original_sender": bool(rule.is_original_sender),
        "is_original_time": bool(rule.is_original_time),
        "is_original_link": bool(rule.is_original_link),
        "userinfo_template": rule.userinfo_template or "",
        "time_template": rule.time_template or "",
        "original_link_template": rule.original_link_template or "",
        "enable_comment_button": bool(rule.enable_comment_button),
        "enable_comment_forward": bool(getattr(rule, "enable_comment_forward", False)),
        "comment_forward_scope": normalize_comment_forward_scope(getattr(rule, "comment_forward_scope", None)),
        "comment_forward_max_count": normalize_comment_forward_max_count(getattr(rule, "comment_forward_max_count", 30)),
        "is_delete_original": bool(rule.is_delete_original),
    }

    ai = {
        "is_ai": bool(rule.is_ai),
        "ai_model": rule.ai_model or "",
        "ai_prompt": rule.ai_prompt or "",
        "enable_ai_upload_image": bool(rule.enable_ai_upload_image),
        "is_keyword_after_ai": bool(rule.is_keyword_after_ai),
        "is_summary": bool(rule.is_summary),
        "summary_time": rule.summary_time or "",
        "summary_prompt": rule.summary_prompt or "",
        "is_top_summary": bool(rule.is_top_summary),
    }

    advanced = {
        "is_ufb": bool(rule.is_ufb),
        "ufb_domain": rule.ufb_domain or "",
        "ufb_item": rule.ufb_item or "",
        "enable_delay": bool(rule.enable_delay),
        "delay_seconds": rule.delay_seconds,
    }

    return {
        "rule_id": rule.id,
        "basic": basic,
        "keywords": keywords,
        "media_filters": media_filters,
        "replace_rules": replace_rules_data,
        "push_configs": push_configs_data,
        "ai": ai,
        "style": style,
        "advanced": advanced,
    }


def _parse_bool(value, fallback=None):
    if value is None:
        return fallback
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return fallback
        return cleaned.lower() in ("1", "true", "yes", "on")
    return bool(value)


def _get_or_create_chat(db_session, telegram_chat_id: str) -> Chat:
    canonical_id = normalize_chat_peer_key(telegram_chat_id)
    aliases = build_chat_id_aliases(canonical_id)
    candidates = list(aliases) if aliases else [str(telegram_chat_id).strip()]

    chats = db_session.query(Chat).filter(Chat.telegram_chat_id.in_(candidates)).all()
    if chats:
        preferred = None
        for item in chats:
            if item.telegram_chat_id == canonical_id:
                preferred = item
                break
        if preferred is None:
            preferred = chats[0]

        for item in chats:
            if item.id == preferred.id:
                continue
            db_session.query(ForwardRule).filter(ForwardRule.source_chat_id == item.id).update(
                {ForwardRule.source_chat_id: preferred.id},
                synchronize_session=False,
            )
            db_session.query(ForwardRule).filter(ForwardRule.target_chat_id == item.id).update(
                {ForwardRule.target_chat_id: preferred.id},
                synchronize_session=False,
            )
            if not preferred.name and item.name:
                preferred.name = item.name
            if not preferred.current_add_id and item.current_add_id:
                preferred.current_add_id = normalize_chat_peer_key(item.current_add_id) or item.current_add_id
            db_session.delete(item)

        if canonical_id and preferred.telegram_chat_id != canonical_id:
            preferred.telegram_chat_id = canonical_id
        return preferred

    chat = Chat(telegram_chat_id=canonical_id or str(telegram_chat_id).strip(), name=None)
    db_session.add(chat)
    db_session.flush()
    return chat


async def _apply_rule_settings(rule_id: int, payload: dict) -> tuple[bool, str, int]:
    db_session = get_session()
    try:
        db_ops_instance = await init_db_ops()

        rule = db_session.query(ForwardRule).filter(ForwardRule.id == rule_id).first()
        if not rule:
            return False, "规则不存在", status.HTTP_404_NOT_FOUND

        sync_enabled = bool(rule.enable_sync)
        basic = payload.get("basic", {}) if isinstance(payload.get("basic"), dict) else {}
        keywords = payload.get("keywords", {}) if isinstance(payload.get("keywords"), dict) else {}
        media_filters = payload.get("media_filters", {}) if isinstance(payload.get("media_filters"), dict) else {}
        ai = payload.get("ai", {}) if isinstance(payload.get("ai"), dict) else {}
        style = payload.get("style", {}) if isinstance(payload.get("style"), dict) else {}
        advanced = payload.get("advanced", {}) if isinstance(payload.get("advanced"), dict) else {}
        replace_rules = payload.get("replace_rules") if isinstance(payload.get("replace_rules"), list) else None
        push_configs = payload.get("push_configs") if isinstance(payload.get("push_configs"), list) else None

        filter_payload = {}
        if keywords:
            filter_payload.update({
                "forward_mode": keywords.get("forward_mode"),
                "add_mode": keywords.get("add_mode"),
                "enable_reverse_blacklist": keywords.get("enable_reverse_blacklist"),
                "enable_reverse_whitelist": keywords.get("enable_reverse_whitelist"),
                "is_filter_user_info": keywords.get("is_filter_user_info"),
                "keyword_blacklist": keywords.get("blacklist", []),
                "keyword_blacklist_regex": keywords.get("blacklist_regex", []),
                "keyword_whitelist": keywords.get("whitelist", []),
                "keyword_whitelist_regex": keywords.get("whitelist_regex", []),
            })
            if "is_replace" in keywords:
                rule.is_replace = _parse_bool(keywords.get("is_replace"), rule.is_replace)
        if media_filters:
            filter_payload.update({
                "enable_media_type_filter": media_filters.get("enable_media_type_filter"),
                "media_type_filter_mode": media_filters.get("media_type_filter_mode"),
                "media_types": media_filters.get("media_types", {}),
                "enable_media_size_filter": media_filters.get("enable_media_size_filter"),
                "max_media_size": media_filters.get("max_media_size"),
                "media_size_filter_mode": media_filters.get("media_size_filter_mode"),
                "is_send_over_media_size_message": media_filters.get("is_send_over_media_size_message"),
                "enable_media_duration_filter": media_filters.get("enable_media_duration_filter"),
                "media_duration_minutes": media_filters.get("media_duration_minutes"),
                "media_duration_filter_mode": media_filters.get("media_duration_filter_mode"),
                "enable_extension_filter": media_filters.get("enable_extension_filter"),
                "extension_filter_mode": media_filters.get("extension_filter_mode"),
                "media_extensions": media_filters.get("media_extensions", []),
                "media_allow_text": media_filters.get("media_allow_text"),
            })

        if not filter_payload:
            for key in [
                "forward_mode", "add_mode", "enable_reverse_blacklist", "enable_reverse_whitelist",
                "keyword_blacklist", "keyword_blacklist_regex", "keyword_whitelist", "keyword_whitelist_regex",
                "enable_media_type_filter", "media_type_filter_mode", "media_types",
                "enable_media_size_filter", "max_media_size", "media_size_filter_mode",
                "is_send_over_media_size_message", "enable_media_duration_filter",
                "media_duration_minutes", "media_duration_filter_mode", "enable_extension_filter",
                "extension_filter_mode", "media_extensions", "media_allow_text"
            ]:
                if key in payload:
                    filter_payload[key] = payload.get(key)

        def apply_basic_fields(target_rule: ForwardRule, allow_enable_rule: bool, allow_enable_sync: bool, allow_chat_update: bool):
            if "enable_rule" in basic and allow_enable_rule:
                target_rule.enable_rule = _parse_bool(basic.get("enable_rule"), target_rule.enable_rule)
            if "use_bot" in basic:
                target_rule.use_bot = _parse_bool(basic.get("use_bot"), target_rule.use_bot)
            if "handle_mode" in basic:
                target_rule.handle_mode = _parse_handle_mode(basic.get("handle_mode"), target_rule.handle_mode)
            if "message_mode" in basic:
                target_rule.message_mode = _parse_message_mode(basic.get("message_mode"), target_rule.message_mode)
            if "is_preview" in basic:
                target_rule.is_preview = _parse_preview_mode(basic.get("is_preview"), target_rule.is_preview)
            if "enable_push" in basic:
                target_rule.enable_push = _parse_bool(basic.get("enable_push"), target_rule.enable_push)
            if "enable_only_push" in basic:
                target_rule.enable_only_push = _parse_bool(basic.get("enable_only_push"), target_rule.enable_only_push)
            if "enable_sync" in basic and allow_enable_sync:
                target_rule.enable_sync = _parse_bool(basic.get("enable_sync"), target_rule.enable_sync)
            if allow_chat_update:
                if "source_chat_id" in basic and basic.get("source_chat_id"):
                    source_chat = _get_or_create_chat(db_session, str(basic.get("source_chat_id")).strip())
                    target_rule.source_chat_id = source_chat.id
                if "target_chat_id" in basic and basic.get("target_chat_id"):
                    target_chat = _get_or_create_chat(db_session, str(basic.get("target_chat_id")).strip())
                    target_rule.target_chat_id = target_chat.id

        def apply_ai_fields(target_rule: ForwardRule):
            if "is_ai" in ai:
                target_rule.is_ai = _parse_bool(ai.get("is_ai"), target_rule.is_ai)
            if "ai_model" in ai:
                target_rule.ai_model = ai.get("ai_model") or ""
            if "ai_prompt" in ai:
                target_rule.ai_prompt = ai.get("ai_prompt") or ""
            if "enable_ai_upload_image" in ai:
                target_rule.enable_ai_upload_image = _parse_bool(
                    ai.get("enable_ai_upload_image"), target_rule.enable_ai_upload_image
                )
            if "is_keyword_after_ai" in ai:
                target_rule.is_keyword_after_ai = _parse_bool(
                    ai.get("is_keyword_after_ai"), target_rule.is_keyword_after_ai
                )
            if "is_summary" in ai:
                target_rule.is_summary = _parse_bool(ai.get("is_summary"), target_rule.is_summary)
            if "summary_time" in ai:
                target_rule.summary_time = ai.get("summary_time") or ""
            if "summary_prompt" in ai:
                target_rule.summary_prompt = ai.get("summary_prompt") or ""
            if "is_top_summary" in ai:
                target_rule.is_top_summary = _parse_bool(ai.get("is_top_summary"), target_rule.is_top_summary)

        def apply_style_fields(target_rule: ForwardRule, allow_templates: bool):
            privacy_key = "strict_hide_sender" if "strict_hide_sender" in style else "hide_forward_source"
            if privacy_key in style:
                set_privacy_mode(target_rule, _parse_bool(style.get(privacy_key), should_hide_forward_source(target_rule)))
            if "is_original_sender" in style:
                target_rule.is_original_sender = _parse_bool(style.get("is_original_sender"), target_rule.is_original_sender)
            if "is_original_time" in style:
                target_rule.is_original_time = _parse_bool(style.get("is_original_time"), target_rule.is_original_time)
            if "is_original_link" in style:
                target_rule.is_original_link = _parse_bool(style.get("is_original_link"), target_rule.is_original_link)
            if "enable_comment_button" in style:
                target_rule.enable_comment_button = _parse_bool(
                    style.get("enable_comment_button"), target_rule.enable_comment_button
                )
            if "enable_comment_forward" in style:
                target_rule.enable_comment_forward = _parse_bool(
                    style.get("enable_comment_forward"), getattr(target_rule, "enable_comment_forward", False)
                )
            if "comment_forward_scope" in style:
                target_rule.comment_forward_scope = normalize_comment_forward_scope(
                    style.get("comment_forward_scope")
                )
            if "comment_forward_max_count" in style:
                target_rule.comment_forward_max_count = normalize_comment_forward_max_count(
                    style.get("comment_forward_max_count"),
                    getattr(target_rule, "comment_forward_max_count", 30),
                )
            if "is_delete_original" in style:
                target_rule.is_delete_original = _parse_bool(style.get("is_delete_original"), target_rule.is_delete_original)
            if allow_templates:
                if "userinfo_template" in style:
                    target_rule.userinfo_template = style.get("userinfo_template") or ""
                if "time_template" in style:
                    target_rule.time_template = style.get("time_template") or ""
                if "original_link_template" in style:
                    target_rule.original_link_template = style.get("original_link_template") or ""

        def apply_advanced_fields(target_rule: ForwardRule, allow_ufb_meta: bool):
            if "is_ufb" in advanced:
                target_rule.is_ufb = _parse_bool(advanced.get("is_ufb"), target_rule.is_ufb)
            if "enable_delay" in advanced:
                target_rule.enable_delay = _parse_bool(advanced.get("enable_delay"), target_rule.enable_delay)
            if "delay_seconds" in advanced:
                try:
                    target_rule.delay_seconds = int(advanced.get("delay_seconds") or 0)
                except (TypeError, ValueError):
                    pass
            if allow_ufb_meta:
                if "ufb_domain" in advanced:
                    target_rule.ufb_domain = advanced.get("ufb_domain") or None
                if "ufb_item" in advanced:
                    target_rule.ufb_item = advanced.get("ufb_item") or None

        def apply_replace_rules(target_rule: ForwardRule):
            if replace_rules is None:
                return
            db_session.query(ReplaceRule).filter(ReplaceRule.rule_id == target_rule.id).delete()
            for item in replace_rules:
                pattern = (item.get("pattern") if isinstance(item, dict) else "") or ""
                if not pattern:
                    continue
                content = item.get("content") if isinstance(item, dict) else ""
                db_session.add(ReplaceRule(
                    rule_id=target_rule.id,
                    pattern=pattern,
                    content=content or ""
                ))
            if replace_rules and "is_replace" not in keywords:
                target_rule.is_replace = True

        def apply_push_configs(target_rule: ForwardRule):
            if push_configs is None:
                return
            db_session.query(PushConfig).filter(PushConfig.rule_id == target_rule.id).delete()
            for item in push_configs:
                if not isinstance(item, dict):
                    continue
                push_channel = (item.get("push_channel") or "").strip()
                if not push_channel:
                    continue
                enable_push_channel = _parse_bool(item.get("enable_push_channel"), True)
                media_send_mode = item.get("media_send_mode") or "Single"
                db_session.add(PushConfig(
                    rule_id=target_rule.id,
                    push_channel=push_channel,
                    enable_push_channel=enable_push_channel,
                    media_send_mode=media_send_mode
                ))

        apply_basic_fields(rule, allow_enable_rule=True, allow_enable_sync=True, allow_chat_update=True)
        apply_ai_fields(rule)
        apply_style_fields(rule, allow_templates=True)
        apply_advanced_fields(rule, allow_ufb_meta=True)
        if filter_payload:
            _apply_rule_filters_to_rule(rule, db_session, filter_payload)
        apply_replace_rules(rule)
        apply_push_configs(rule)

        updated_rule_ids = [rule.id]
        if sync_enabled:
            sync_rules = db_session.query(RuleSync).filter(RuleSync.rule_id == rule.id).all()
            for sync_rule in sync_rules:
                target_rule = db_session.query(ForwardRule).get(sync_rule.sync_rule_id)
                if not target_rule:
                    continue
                apply_basic_fields(target_rule, allow_enable_rule=False, allow_enable_sync=False, allow_chat_update=False)
                apply_ai_fields(target_rule)
                apply_style_fields(target_rule, allow_templates=False)
                apply_advanced_fields(target_rule, allow_ufb_meta=False)
                if filter_payload:
                    _apply_rule_filters_to_rule(target_rule, db_session, filter_payload)
                apply_replace_rules(target_rule)
                apply_push_configs(target_rule)
                updated_rule_ids.append(target_rule.id)

        db_session.commit()

        if db_ops_instance and filter_payload:
            for updated_id in updated_rule_ids:
                await db_ops_instance.sync_to_server(db_session, updated_id)

        return True, "规则配置已更新", status.HTTP_200_OK
    except Exception as e:
        db_session.rollback()
        logger.error(f"更新规则配置失败: {str(e)}")
        return False, f"更新规则配置失败: {str(e)}", status.HTTP_500_INTERNAL_SERVER_ERROR
    finally:
        db_session.close()

router = APIRouter()
rule_api_router = APIRouter()
templates = Jinja2Templates(directory="web/app/templates")

@router.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request, user=Depends(get_current_user)):
    state = build_app_state(bool(user))
    if not state["auth"]["authenticated"]:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    if not state["routing"]["allow_dashboard"]:
        return RedirectResponse(
            url=state["routing"]["default_route"],
            status_code=status.HTTP_302_FOUND,
        )

    db_session = get_session()
    try:
        rules = (
            db_session.query(ForwardRule)
            .options(
                joinedload(ForwardRule.source_chat),
                joinedload(ForwardRule.target_chat),
            )
            .order_by(ForwardRule.id)
            .all()
        )
        rules_list = [
            {
                "id": rule.id,
                "enable_rule": bool(rule.enable_rule),
                "source_chat": {
                    "id": rule.source_chat.id,
                    "name": rule.source_chat.name,
                } if rule.source_chat else None,
                "target_chat": {
                    "id": rule.target_chat.id,
                    "name": rule.target_chat.name,
                } if rule.target_chat else None,
            }
            for rule in rules
        ]
        return templates.TemplateResponse(
            "dashboard.html",
            {
                "request": request,
                "setting_guide": GUIDE,
                "setting_sections": SECTIONS,
                "user": user,
                "rules": rules_list,
                "ai_models": await load_runtime_ai_models(),
                "summary_times": load_summary_times(),
                "delay_times": load_delay_times(),
            },
        )
    finally:
        db_session.close()

@router.get("/rules/{rule_id}/delete")
async def delete_rule(rule_id: int, user=Depends(get_current_user)):
    if not user:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)

    db_session = get_session()
    try:
        target_rule = (
            db_session.query(ForwardRule)
            .filter(ForwardRule.id == rule_id)
            .first()
        )
        if not target_rule:
            return RedirectResponse(
                url="/dashboard?error=规则不存在",
                status_code=status.HTTP_302_FOUND,
            )
        pending_job_count = db_session.query(ForwardJobRecord).filter(
            ForwardJobRecord.rule_id == rule_id,
            ForwardJobRecord.status.in_(("queued", "running", "retry")),
        ).count()
        if pending_job_count:
            return RedirectResponse(
                url="/dashboard?error=当前规则仍有待处理作业，请稍后再删除",
                status_code=status.HTTP_302_FOUND,
            )
        for model in (
            ForwardJobRecord,
            ForwardReceipt,
            MediaExtensions,
            MediaTypes,
            Keyword,
            ReplaceRule,
            PushConfig,
        ):
            db_session.query(model).filter(model.rule_id == rule_id).delete(
                synchronize_session=False
            )
        db_session.query(RuleSync).filter(
            RuleSync.rule_id == rule_id
        ).delete(synchronize_session=False)
        db_session.query(RuleSync).filter(
            RuleSync.sync_rule_id == rule_id
        ).delete(synchronize_session=False)
        db_session.delete(target_rule)
        db_session.commit()
        return RedirectResponse(
            url="/dashboard?success=规则已删除",
            status_code=status.HTTP_302_FOUND,
        )
    except Exception as exc:
        db_session.rollback()
        logger.error("删除规则失败: rule=%s err=%s", rule_id, exc)
        return RedirectResponse(
            url="/dashboard?error=删除规则失败",
            status_code=status.HTTP_302_FOUND,
        )
    finally:
        db_session.close()

@router.get("/filters/{rule_id}")
async def get_rule_filters(rule_id: int, user = Depends(get_current_user)):
    if not user:
        return JSONResponse({"success": False, "message": "未登录"}, status_code=status.HTTP_401_UNAUTHORIZED)

    db_session = get_session()
    try:
        rule = db_session.query(ForwardRule).options(
            joinedload(ForwardRule.keywords),
            joinedload(ForwardRule.media_types),
            joinedload(ForwardRule.media_extensions)
        ).filter(ForwardRule.id == rule_id).first()

        if not rule:
            return JSONResponse({"success": False, "message": "规则不存在"}, status_code=status.HTTP_404_NOT_FOUND)

        filters = _serialize_rule_filters(rule)
        return JSONResponse({"success": True, "filters": filters})
    finally:
        db_session.close()


@router.get("/rules/{rule_id}")
async def get_rule_detail(rule_id: int, user = Depends(get_current_user)):
    if not user:
        return JSONResponse({"success": False, "message": "未登录"}, status_code=status.HTTP_401_UNAUTHORIZED)

    db_session = get_session()
    try:
        rule = db_session.query(ForwardRule).options(
            joinedload(ForwardRule.source_chat),
            joinedload(ForwardRule.target_chat),
            joinedload(ForwardRule.keywords),
            joinedload(ForwardRule.media_types),
            joinedload(ForwardRule.media_extensions)
        ).filter(ForwardRule.id == rule_id).first()

        if not rule:
            return JSONResponse({"success": False, "message": "规则不存在"}, status_code=status.HTTP_404_NOT_FOUND)

        detail = _serialize_rule_detail(rule, db_session)
        return JSONResponse({"success": True, "rule": detail})
    finally:
        db_session.close()


@router.post("/rules")
async def create_rule(request: Request, user = Depends(get_current_user)):
    if not user:
        return JSONResponse({"success": False, "message": "未登录"}, status_code=status.HTTP_401_UNAUTHORIZED)

    try:
        payload = await request.json()
    except Exception:
        payload = None

    if not isinstance(payload, dict):
        return JSONResponse({"success": False, "message": "请求数据无效"}, status_code=status.HTTP_400_BAD_REQUEST)

    basic = payload.get("basic") if isinstance(payload.get("basic"), dict) else {}
    source_chat_id = str(basic.get("source_chat_id") or "").strip()
    target_chat_id = str(basic.get("target_chat_id") or "").strip()
    if not source_chat_id or not target_chat_id:
        return JSONResponse({"success": False, "message": "请填写源与目标频道 ID"}, status_code=status.HTTP_400_BAD_REQUEST)

    canonical_source_chat_id = normalize_chat_peer_key(source_chat_id)
    canonical_target_chat_id = normalize_chat_peer_key(target_chat_id)

    db_session = get_session()
    new_rule_id = None
    try:
        source_chat = _get_or_create_chat(db_session, source_chat_id)
        target_chat = _get_or_create_chat(db_session, target_chat_id)

        exists = db_session.query(ForwardRule).filter(
            ForwardRule.source_chat_id == source_chat.id,
            ForwardRule.target_chat_id == target_chat.id
        ).first()
        if exists:
            return JSONResponse(
                {"success": False, "message": "规则已存在", "rule_id": exists.id},
                status_code=status.HTTP_409_CONFLICT
            )

        max_id = db_session.query(func.max(ForwardRule.id)).scalar() or 0
        new_rule_id = int(max_id) + 1
        rule = ForwardRule(
            id=new_rule_id,
            source_chat_id=source_chat.id,
            target_chat_id=target_chat.id
        )
        if canonical_source_chat_id and canonical_source_chat_id == canonical_target_chat_id:
            rule.forward_mode = ForwardMode.WHITELIST
            rule.add_mode = AddMode.WHITELIST

        db_session.add(rule)
        db_session.commit()
    except Exception as e:
        db_session.rollback()
        logger.error(f"创建规则失败: {str(e)}")
        return JSONResponse({"success": False, "message": "创建规则失败"}, status_code=status.HTTP_500_INTERNAL_SERVER_ERROR)
    finally:
        db_session.close()

    success, message, status_code = await _apply_rule_settings(new_rule_id, payload)
    if not success:
        cleanup_session = get_session()
        try:
            stale_rule = cleanup_session.query(ForwardRule).get(new_rule_id)
            if stale_rule:
                cleanup_session.delete(stale_rule)
                cleanup_session.commit()
        finally:
            cleanup_session.close()
        return JSONResponse({"success": False, "message": message}, status_code=status_code)

    return JSONResponse({"success": True, "rule_id": new_rule_id, "message": "规则已创建"})


@router.put("/rules/{rule_id}")
async def update_rule_detail(rule_id: int, request: Request, user = Depends(get_current_user)):
    if not user:
        return JSONResponse({"success": False, "message": "未登录"}, status_code=status.HTTP_401_UNAUTHORIZED)

    try:
        payload = await request.json()
    except Exception:
        payload = None

    if not isinstance(payload, dict):
        return JSONResponse({"success": False, "message": "请求数据无效"}, status_code=status.HTTP_400_BAD_REQUEST)

    success, message, status_code = await _apply_rule_settings(rule_id, payload)
    return JSONResponse({"success": success, "message": message}, status_code=status_code)


async def _run_summary_now(rule_id: int):
    summary_run_status[rule_id] = {"status": "running"}
    try:
        scheduler = SummaryScheduler(await get_user_client(), await get_bot_client())
        result = await scheduler._execute_summary(rule_id, is_now=True)
        summary_run_status[rule_id] = result or {"status": "failed"}
    except Exception:
        logger.exception("WebUI immediate summary failed: rule=%s", rule_id)
        summary_run_status[rule_id] = {"status": "failed"}


@rule_api_router.post("/api/rules/{rule_id}/summary/run")
async def run_rule_summary_now(rule_id: int, user=Depends(get_current_user)):
    if not user:
        return JSONResponse({"success": False, "message": "未登录"}, status_code=status.HTTP_401_UNAUTHORIZED)

    current = summary_run_status.get(rule_id, {})
    if current.get("status") in {"queued", "running"}:
        return JSONResponse({"success": False, "message": "该规则的总结任务正在执行"}, status_code=status.HTTP_409_CONFLICT)

    db_session = get_session()
    try:
        rule = db_session.query(ForwardRule).filter(ForwardRule.id == rule_id).first()
        if not rule:
            return JSONResponse({"success": False, "message": "规则不存在"}, status_code=status.HTTP_404_NOT_FOUND)
        if not rule.summary_time:
            return JSONResponse({"success": False, "message": "请先设置总结时间"}, status_code=status.HTTP_409_CONFLICT)
    finally:
        db_session.close()

    summary_run_status[rule_id] = {"status": "queued"}
    summary_run_tasks[rule_id] = asyncio.create_task(_run_summary_now(rule_id))
    return JSONResponse({"success": True, "status": "queued"}, status_code=status.HTTP_202_ACCEPTED)


@rule_api_router.get("/api/rules/{rule_id}/summary/run-status")
async def get_rule_summary_run_status(rule_id: int, user=Depends(get_current_user)):
    if not user:
        return JSONResponse({"success": False, "message": "未登录"}, status_code=status.HTTP_401_UNAUTHORIZED)
    return JSONResponse({"success": True, **summary_run_status.get(rule_id, {"status": "idle"})})


@rule_api_router.post("/api/rules/{rule_id}/backfill")
async def start_rule_backfill(rule_id: int, request: Request, user = Depends(get_current_user)):
    if not user:
        return JSONResponse({"success": False, "message": "未登录"}, status_code=status.HTTP_401_UNAUTHORIZED)
    if get_forwarding_mode(os.getenv("FORWARDING_MODE")) is not ForwardingMode.ACTIVE:
        return JSONResponse(
            {"success": False, "message": "仅 active 模式允许启动回填"},
            status_code=status.HTTP_409_CONFLICT,
        )

    try:
        payload = await request.json()
    except Exception:
        payload = None

    if payload is None:
        payload = {}

    if not isinstance(payload, dict):
        return JSONResponse({"success": False, "message": "请求数据无效"}, status_code=status.HTTP_400_BAD_REQUEST)

    mode = str(payload.get("mode") or "last").strip().lower()
    limit_value = payload.get("limit")
    start_text = payload.get("start_time") or payload.get("start")
    end_text = payload.get("end_time") or payload.get("end")

    try:
        batch_size = int(payload.get("batch_size") or 20)
    except (TypeError, ValueError):
        batch_size = 20

    try:
        batch_delay_seconds = float(payload.get("batch_delay_seconds") or 0)
    except (TypeError, ValueError):
        batch_delay_seconds = 0.0

    try:
        message_delay_seconds = float(payload.get("message_delay_seconds") or 0)
    except (TypeError, ValueError):
        message_delay_seconds = 0.0

    timezone_name = os.getenv("DEFAULT_TIMEZONE", "Asia/Shanghai")
    timezone = pytz.timezone(timezone_name)

    try:
        adaptive_throttle = _parse_bool(payload.get("adaptive_throttle"), _get_env_bool("BACKFILL_ADAPTIVE_THROTTLE", True))
        throttle_min_delay = _get_env_float("BACKFILL_THROTTLE_MIN_DELAY", 0.2)
        throttle_max_delay = _get_env_float("BACKFILL_THROTTLE_MAX_DELAY", 6.0)
        throttle_increase_step = _get_env_float("BACKFILL_THROTTLE_INCREASE_STEP", 0.5)
        throttle_decrease_step = _get_env_float("BACKFILL_THROTTLE_DECREASE_STEP", 0.2)
        throttle_cooldown_threshold = _get_env_int("BACKFILL_THROTTLE_COOLDOWN_THRESHOLD", 10)

        throttle_kwargs = {
            "adaptive_throttle": adaptive_throttle,
            "throttle_min_delay": throttle_min_delay,
            "throttle_max_delay": throttle_max_delay,
            "throttle_increase_step": throttle_increase_step,
            "throttle_decrease_step": throttle_decrease_step,
            "throttle_cooldown_threshold": throttle_cooldown_threshold,
        }

        if mode.isdigit():
            params = BackfillParams(
                mode="last",
                limit=int(mode),
                batch_size=batch_size,
                batch_delay_seconds=batch_delay_seconds,
                message_delay_seconds=message_delay_seconds,
                **throttle_kwargs,
            )
        elif mode in ("last", "l"):
            if limit_value is None or str(limit_value).strip() == "":
                raise ValueError("last 模式需要提供 limit")
            params = BackfillParams(
                mode="last",
                limit=int(limit_value),
                batch_size=batch_size,
                batch_delay_seconds=batch_delay_seconds,
                message_delay_seconds=message_delay_seconds,
                **throttle_kwargs,
            )
        elif mode in ("range", "r"):
            if not start_text or not end_text:
                raise ValueError("range 模式需要提供 start_time/end_time")
            start_time = _parse_datetime(str(start_text), timezone)
            end_time = _parse_datetime(str(end_text), timezone)
            if end_time < start_time:
                raise ValueError("end_time 必须 >= start_time")
            params = BackfillParams(
                mode="range",
                start_time=start_time,
                end_time=end_time,
                batch_size=batch_size,
                batch_delay_seconds=batch_delay_seconds,
                message_delay_seconds=message_delay_seconds,
                **throttle_kwargs,
            )
        elif mode in ("all", "a"):
            params = BackfillParams(
                mode="all",
                batch_size=batch_size,
                batch_delay_seconds=batch_delay_seconds,
                message_delay_seconds=message_delay_seconds,
                **throttle_kwargs,
            )
        else:
            raise ValueError("未知回填模式")
    except ValueError as exc:
        return JSONResponse({"success": False, "message": str(exc)}, status_code=status.HTTP_400_BAD_REQUEST)

    try:
        bot_client = await get_bot_client()
        user_client = await get_user_client()
        notify_chat_id = await get_user_id()
    except Exception as exc:
        return JSONResponse({"success": False, "message": f"初始化客户端失败: {str(exc)}"}, status_code=status.HTTP_500_INTERNAL_SERVER_ERROR)

    ok, msg, _ = await start_backfill_task(
        bot_client=bot_client,
        user_client=user_client,
        rule_id=rule_id,
        params=params,
        notify_chat_id=notify_chat_id,
    )
    status_code = status.HTTP_200_OK if ok else status.HTTP_400_BAD_REQUEST
    return JSONResponse({"success": ok, "message": msg}, status_code=status_code)


@rule_api_router.post("/api/rules/{rule_id}/backfill/video-forward")
async def start_rule_video_forward(rule_id: int, request: Request, user = Depends(get_current_user)):
    if not user:
        return JSONResponse({"success": False, "message": "未登录"}, status_code=status.HTTP_401_UNAUTHORIZED)
    if get_forwarding_mode(os.getenv("FORWARDING_MODE")) is not ForwardingMode.ACTIVE:
        return JSONResponse(
            {"success": False, "message": "仅 active 模式允许启动视频转发"},
            status_code=status.HTTP_409_CONFLICT,
        )

    try:
        payload = await request.json()
    except Exception:
        payload = None

    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        return JSONResponse({"success": False, "message": "请求数据无效"}, status_code=status.HTTP_400_BAD_REQUEST)

    db_session = get_session()
    try:
        rule = db_session.query(ForwardRule).filter(ForwardRule.id == rule_id).first()
        if not rule:
            return JSONResponse({"success": False, "message": "规则不存在"}, status_code=status.HTTP_404_NOT_FOUND)
        use_bot = bool(rule.use_bot)
    finally:
        db_session.close()

    try:
        batch_size = int(payload.get("batch_size") or 20)
    except (TypeError, ValueError):
        batch_size = 20

    try:
        batch_delay_seconds = float(payload.get("batch_delay_seconds") or 0)
    except (TypeError, ValueError):
        batch_delay_seconds = 0.0

    try:
        message_delay_seconds = float(payload.get("message_delay_seconds") or 0)
    except (TypeError, ValueError):
        message_delay_seconds = 0.0

    adaptive_throttle = _parse_bool(payload.get("adaptive_throttle"), _get_env_bool("BACKFILL_ADAPTIVE_THROTTLE", True))
    throttle_min_delay = _get_env_float("BACKFILL_THROTTLE_MIN_DELAY", 0.2)
    throttle_max_delay = _get_env_float("BACKFILL_THROTTLE_MAX_DELAY", 6.0)
    throttle_increase_step = _get_env_float("BACKFILL_THROTTLE_INCREASE_STEP", 0.5)
    throttle_decrease_step = _get_env_float("BACKFILL_THROTTLE_DECREASE_STEP", 0.2)
    throttle_cooldown_threshold = _get_env_int("BACKFILL_THROTTLE_COOLDOWN_THRESHOLD", 10)

    params = BackfillParams(
        mode="all",
        batch_size=batch_size,
        batch_delay_seconds=batch_delay_seconds,
        message_delay_seconds=message_delay_seconds,
        adaptive_throttle=adaptive_throttle,
        throttle_min_delay=throttle_min_delay,
        throttle_max_delay=throttle_max_delay,
        throttle_increase_step=throttle_increase_step,
        throttle_decrease_step=throttle_decrease_step,
        throttle_cooldown_threshold=throttle_cooldown_threshold,
    )

    try:
        bot_client = await get_bot_client()
        user_client = await get_user_client()
        notify_chat_id = await get_user_id()
    except Exception as exc:
        return JSONResponse({"success": False, "message": f"初始化客户端失败: {str(exc)}"}, status_code=status.HTTP_500_INTERNAL_SERVER_ERROR)

    forward_client = bot_client if use_bot else user_client
    ok, msg, _ = await start_video_forward_task(
        bot_client=bot_client,
        user_client=user_client,
        forward_client=forward_client,
        rule_id=rule_id,
        params=params,
        notify_chat_id=notify_chat_id,
    )
    status_code = status.HTTP_200_OK if ok else status.HTTP_400_BAD_REQUEST
    return JSONResponse({"success": ok, "message": msg}, status_code=status_code)


@rule_api_router.get("/api/rules/{rule_id}/backfill/status")
async def get_rule_backfill_status(rule_id: int, user = Depends(get_current_user)):
    if not user:
        return JSONResponse({"success": False, "message": "未登录"}, status_code=status.HTTP_401_UNAUTHORIZED)

    db_session = get_session()
    try:
        dedup_count = db_session.query(ForwardReceipt).filter(ForwardReceipt.rule_id == rule_id).count()
    finally:
        db_session.close()

    status_payload = await get_backfill_status(rule_id=rule_id)
    task = status_payload.get("task")
    return JSONResponse({
        "success": True,
        "active": bool(status_payload.get("active")),
        "task": task,
        "dedup_count": dedup_count,
    })


@rule_api_router.post("/api/rules/{rule_id}/backfill/stop")
async def stop_rule_backfill(rule_id: int, user = Depends(get_current_user)):
    if not user:
        return JSONResponse({"success": False, "message": "未登录"}, status_code=status.HTTP_401_UNAUTHORIZED)

    ok, msg, info = await stop_backfill_task_by_rule(rule_id=rule_id)
    status_code = status.HTTP_200_OK if ok else status.HTTP_400_BAD_REQUEST
    return JSONResponse({
        "success": ok,
        "message": msg,
        "rule_id": info.rule_id if info else rule_id,
    }, status_code=status_code)


@rule_api_router.post("/api/rules/{rule_id}/backfill/reset")
async def reset_rule_backfill_dedup(rule_id: int, user = Depends(get_current_user)):
    if not user:
        return JSONResponse({"success": False, "message": "未登录"}, status_code=status.HTTP_401_UNAUTHORIZED)

    status_payload = await get_backfill_status(rule_id=rule_id)
    if status_payload.get("active"):
        return JSONResponse({
            "success": False,
            "message": "当前规则有回填任务运行中，请先停止后再重置",
        }, status_code=status.HTTP_409_CONFLICT)

    db_session = get_session()
    try:
        pending_job_count = db_session.query(ForwardJobRecord).filter(
            ForwardJobRecord.rule_id == rule_id,
            ForwardJobRecord.status.in_(("queued", "running", "retry")),
        ).count()
        if pending_job_count:
            return JSONResponse({
                "success": False,
                "message": "当前规则仍有待处理作业，请等待完成或处理死信后再重置",
            }, status_code=status.HTTP_409_CONFLICT)

        deleted_jobs = (
            db_session.query(ForwardJobRecord)
            .filter(ForwardJobRecord.rule_id == rule_id)
            .delete(synchronize_session=False)
        )
        deleted = (
            db_session.query(ForwardReceipt)
            .filter(ForwardReceipt.rule_id == rule_id)
            .delete(synchronize_session=False)
        )
        db_session.commit()
    except Exception as exc:
        db_session.rollback()
        logger.error(f"重置回填去重记录失败: rule={rule_id}, err={str(exc)}")
        return JSONResponse({"success": False, "message": "重置失败，请检查日志"}, status_code=status.HTTP_500_INTERNAL_SERVER_ERROR)
    finally:
        db_session.close()

    return JSONResponse({
        "success": True,
        "message": f"已清理回填作业 {deleted_jobs} 条、成功收据 {deleted} 条",
        "deleted": deleted,
        "deleted_jobs": deleted_jobs,
    })


@router.post("/filters/{rule_id}")
async def update_rule_filters(rule_id: int, request: Request, user = Depends(get_current_user)):
    if not user:
        return JSONResponse({"success": False, "message": "未登录"}, status_code=status.HTTP_401_UNAUTHORIZED)

    try:
        payload = await request.json()
    except Exception:
        payload = None

    if not isinstance(payload, dict):
        return JSONResponse({"success": False, "message": "请求数据无效"}, status_code=status.HTTP_400_BAD_REQUEST)

    success, message, status_code = await _apply_rule_filters(rule_id, payload)
    return JSONResponse({"success": success, "message": message}, status_code=status_code)
