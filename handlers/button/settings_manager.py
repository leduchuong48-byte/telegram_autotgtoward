from forwarding.telethon_transport import should_hide_forward_source
import os
from utils.rule_setting_guide import GUIDE
from utils.settings import load_ai_models
from enums.enums import ForwardMode, MessageMode, PreviewMode, AddMode, HandleMode, CompareMode
from models.models import get_session
from telethon import Button
from utils.constants import UFB_ENABLED

AI_MODELS = load_ai_models()

def _toggle_compare_mode(current):
    if isinstance(current, CompareMode):
        return CompareMode.GREATER if current == CompareMode.LESS else CompareMode.LESS
    if str(current).lower() in ("less", "comparemode.less"):
        return CompareMode.GREATER
    return CompareMode.LESS

# 规则配置字段定义
RULE_SETTINGS = {
    'enable_rule': {
        'display_name': '是否启用规则',
        'values': {
            True: '是',
            False: '否'
        },
        'toggle_action': 'toggle_enable_rule',
        'toggle_func': lambda current: not current
    },
    'add_mode': {
        'display_name': '当前关键字添加模式',
        'values': {
            AddMode.WHITELIST: '白名单',
            AddMode.BLACKLIST: '黑名单'
        },
        'toggle_action': 'toggle_add_mode',
        'toggle_func': lambda current: AddMode.BLACKLIST if current == AddMode.WHITELIST else AddMode.WHITELIST
    },
    'is_filter_user_info': {
        'display_name': GUIDE['filter']['title'],
        'values': {
            True: '开启',
            False: '关闭'
        },
        'toggle_action': 'toggle_filter_user_info',
        'toggle_func': lambda current: not current
    },
    'forward_mode': {
        'display_name': '转发模式',
        'values': {
            ForwardMode.BLACKLIST: '仅黑名单',
            ForwardMode.WHITELIST: '仅白名单',
            ForwardMode.BLACKLIST_THEN_WHITELIST: '先黑名单后白名单', 
            ForwardMode.WHITELIST_THEN_BLACKLIST: '先白名单后黑名单'
        },
        'toggle_action': 'toggle_forward_mode',
        'toggle_func': lambda current: {
            ForwardMode.BLACKLIST: ForwardMode.WHITELIST,
            ForwardMode.WHITELIST: ForwardMode.BLACKLIST_THEN_WHITELIST,
            ForwardMode.BLACKLIST_THEN_WHITELIST: ForwardMode.WHITELIST_THEN_BLACKLIST,
            ForwardMode.WHITELIST_THEN_BLACKLIST: ForwardMode.BLACKLIST
        }[current]
    },
    'use_bot': {
        'display_name': GUIDE['account']['title'],
        'values': {
            True: '使用机器人',
            False: '使用用户账号'
        },
        'toggle_action': 'toggle_bot',
        'toggle_func': lambda current: not current
    },
    'is_replace': {
        'display_name': '替换模式',
        'values': {
            True: '开启',
            False: '关闭'
        },
        'toggle_action': 'toggle_replace',
        'toggle_func': lambda current: not current
    },
    'message_mode': {
        'display_name': '消息模式',
        'values': {
            MessageMode.MARKDOWN: 'Markdown',
            MessageMode.HTML: 'HTML'
        },
        'toggle_action': 'toggle_message_mode',
        'toggle_func': lambda current: MessageMode.HTML if current == MessageMode.MARKDOWN else MessageMode.MARKDOWN
    },
    'is_preview': {
        'display_name': '预览模式',
        'values': {
            PreviewMode.ON: '开启',
            PreviewMode.OFF: '关闭',
            PreviewMode.FOLLOW: '跟随原消息'
        },
        'toggle_action': 'toggle_preview',
        'toggle_func': lambda current: {
            PreviewMode.ON: PreviewMode.OFF,
            PreviewMode.OFF: PreviewMode.FOLLOW,
            PreviewMode.FOLLOW: PreviewMode.ON
        }[current]
    },
    'is_original_link': {
        'display_name': '原始链接',
        'values': {
            True: '附带',
            False: '不附带'
        },
        'toggle_action': 'toggle_original_link',
        'toggle_func': lambda current: not current
    },
    'is_delete_original': {
        'display_name': '删除原始消息',
        'values': {
            True: '开启',
            False: '关闭'
        },
        'toggle_action': 'toggle_delete_original',
        'toggle_func': lambda current: not current
    },
    'is_ufb': {
        'display_name': 'UFB同步',
        'values': {
            True: '开启',
            False: '关闭'
        },
        'toggle_action': 'toggle_ufb',
        'toggle_func': lambda current: not current
    },
    'hide_forward_source': {
        'display_name': GUIDE['source']['title'],
        'values': {True: '隐藏', False: '保留'},
        'toggle_action': 'toggle_hide_forward_source',
        'toggle_func': lambda current: not current
    },
    'strict_hide_sender': {
        'display_name': '隐藏转发模式',
        'values': {True: '开启', False: '关闭'},
        'toggle_action': 'toggle_strict_hide_sender',
        'toggle_func': lambda current: not current,
    },
    'is_original_sender': {
        'display_name': GUIDE['sender']['title'],
        'values': {
            True: '添加',
            False: '不添加'
        },
        'toggle_action': 'toggle_original_sender',
        'toggle_func': lambda current: not current
    },
    'is_original_time': {
        'display_name': '发送时间',
        'values': {
            True: '显示',
            False: '隐藏'
        },
        'toggle_action': 'toggle_original_time',
        'toggle_func': lambda current: not current
    },
    # 添加延迟过滤器设置
    'enable_delay': {
        'display_name': '延迟处理',
        'values': {
            True: '开启',
            False: '关闭'
        },
        'toggle_action': 'toggle_enable_delay',
        'toggle_func': lambda current: not current
    },
    'delay_seconds': {
        'values': {
            None: 5,
            '': 5
        },
        'toggle_action': 'set_delay_time',
        'toggle_func': None
    },
    'handle_mode': {
        'display_name': '处理模式',
        'values': {
            HandleMode.FORWARD: '转发模式',
            HandleMode.EDIT: '编辑模式'
        },
        'toggle_action': 'toggle_handle_mode',
        'toggle_func': lambda current: HandleMode.EDIT if current == HandleMode.FORWARD else HandleMode.FORWARD
    },
    'enable_comment_button': {
        'display_name': '查看评论区',
        'values': {
            True: '开启',
            False: '关闭'
        },
        'toggle_action': 'toggle_enable_comment_button',
        'toggle_func': lambda current: not current
    },
    'close_settings': {
        'display_name': '关闭',
        'toggle_action': 'close_settings',
        'toggle_func': None
    },
    'enable_sync': {
        'display_name': '启用同步',
        'values': {
            True: '开启',
            False: '关闭'
        },
        'toggle_action': 'toggle_enable_sync',
        'toggle_func': lambda current: not current
    }
}


# 添加 AI 设置
AI_SETTINGS = {
    'is_ai': {
        'display_name': 'AI处理',
        'values': {
            True: '开启',
            False: '关闭'
        },
        'toggle_action': 'toggle_ai',
        'toggle_func': lambda current: not current
    },
    'ai_model': {
        'display_name': 'AI模型',
        'values': {
            None: '默认',
            '': '默认',
            **{model: model for model in AI_MODELS}
        },
        'toggle_action': 'change_model',
        'toggle_func': None
    },
    'ai_prompt': {
        'display_name': '设置AI处理提示词',
        'toggle_action': 'set_ai_prompt',
        'toggle_func': None
    },
    'enable_ai_upload_image': {
        'display_name': '上传图片',
        'values': {
            True: '开启',
            False: '关闭'
        },
        'toggle_action': 'toggle_ai_upload_image',
        'toggle_func': lambda current: not current
    },
    'is_keyword_after_ai': {
        'display_name': 'AI处理后再次执行关键字过滤',
        'values': {
            True: '开启',
            False: '关闭'
        },
        'toggle_action': 'toggle_keyword_after_ai',
        'toggle_func': lambda current: not current
    },
    'is_summary': {
        'display_name': 'AI总结',
        'values': {
            True: '开启',
            False: '关闭'
        },
        'toggle_action': 'toggle_summary',
        'toggle_func': lambda current: not current
    },
    'summary_time': {
        'display_name': '总结时间',
        'values': {
            None: '00:00',
            '': '00:00'
        },
        'toggle_action': 'set_summary_time',
        'toggle_func': None
    },
    'summary_prompt': {
        'display_name': '设置AI总结提示词',
        'toggle_action': 'set_summary_prompt',
        'toggle_func': None
    },
    'is_top_summary': {
        'display_name': '顶置总结消息',
        'values': {
            True: '是',
            False: '否'
        },
        'toggle_action': 'toggle_top_summary',
        'toggle_func': lambda current: not current
    },
    'summary_now': {
        'display_name': '立即执行总结',
        'toggle_action': 'summary_now',
        'toggle_func': None
    }

}

MEDIA_SETTINGS = {
    'enable_media_type_filter': {
        'display_name': '媒体类型过滤',
        'values': {
            True: '开启',
            False: '关闭'
        },
        'toggle_action': 'toggle_enable_media_type_filter',
        'toggle_func': lambda current: not current
    },
    'media_type_filter_mode': {
        'display_name': '媒体类型过滤模式',
        'values': {
            AddMode.BLACKLIST: '黑名单',
            AddMode.WHITELIST: '白名单'
        },
        'toggle_action': 'toggle_media_type_filter_mode',
        'toggle_func': lambda current: AddMode.WHITELIST if current == AddMode.BLACKLIST else AddMode.BLACKLIST
    },
    'selected_media_types': {
        'display_name': '选择的媒体类型',
        'toggle_action': 'set_media_types',
        'toggle_func': None
    },
    'enable_media_size_filter': {
        'display_name': '媒体大小过滤',
        'values': {
            True: '开启',
            False: '关闭'
        },
        'toggle_action': 'toggle_enable_media_size_filter',
        'toggle_func': lambda current: not current
    },
    'media_size_filter_mode': {
        'display_name': '媒体大小筛选模式',
        'values': {
            CompareMode.LESS: '小于',
            CompareMode.GREATER: '大于',
            'LESS': '小于',
            'GREATER': '大于',
            'less': '小于',
            'greater': '大于'
        },
        'toggle_action': 'toggle_media_size_filter_mode',
        'toggle_func': _toggle_compare_mode
    },
    'max_media_size': {
        'display_name': '媒体大小阈值',
        'values': {
            None: '5MB',
            '': '5MB'
        },
        'toggle_action': 'set_max_media_size',
        'toggle_func': None
    },
    'is_send_over_media_size_message': {
        'display_name': '媒体大小超限时发送提醒',
        'values': {
            True: '开启',
            False: '关闭'
        },
        'toggle_action': 'toggle_send_over_media_size_message',
        'toggle_func': lambda current: not current
    },
    'enable_media_duration_filter': {
        'display_name': '媒体时长过滤',
        'values': {
            True: '开启',
            False: '关闭'
        },
        'toggle_action': 'toggle_enable_media_duration_filter',
        'toggle_func': lambda current: not current
    },
    'media_duration_filter_mode': {
        'display_name': '媒体时长筛选模式',
        'values': {
            CompareMode.LESS: '小于',
            CompareMode.GREATER: '大于',
            'LESS': '小于',
            'GREATER': '大于',
            'less': '小于',
            'greater': '大于'
        },
        'toggle_action': 'toggle_media_duration_filter_mode',
        'toggle_func': _toggle_compare_mode
    },
    'media_duration_minutes': {
        'display_name': '媒体时长阈值',
        'values': {
            None: '10分钟',
            '': '10分钟'
        },
        'toggle_action': 'set_media_duration',
        'toggle_func': None
    },
    'enable_extension_filter': {
        'display_name': '媒体扩展名过滤',
        'values': {
            True: '开启',
            False: '关闭'
        },
        'toggle_action': 'toggle_enable_media_extension_filter',
        'toggle_func': lambda current: not current
    },
    'extension_filter_mode': {
        'display_name': '媒体扩展名过滤模式',
        'values': {
            AddMode.BLACKLIST: '黑名单',
            AddMode.WHITELIST: '白名单'
        },
        'toggle_action': 'toggle_media_extension_filter_mode',
        'toggle_func': lambda current: AddMode.WHITELIST if current == AddMode.BLACKLIST else AddMode.BLACKLIST
    },
    'media_extensions': {
        'display_name': '设置媒体扩展名',
        'toggle_action': 'set_media_extensions',
        'toggle_func': None,
        'values': {}
    },
    'media_allow_text': {
        'display_name': '放行文本',
        'values': {
            True: '开启',
            False: '关闭'
        },
        'toggle_action': 'toggle_media_allow_text',
        'toggle_func': lambda current: not current
    }
}


OTHER_SETTINGS = {
    'enable_comment_forward': {
        'display_name': '搬运已有评论（零下载）',
        'values': {
            True: '开启',
            False: '关闭'
        },
        'toggle_action': 'toggle_enable_comment_forward',
        'toggle_func': lambda current: not bool(current)
    },
    'comment_forward_scope': {
        'display_name': '评论过滤范围',
        'values': {
            'owner_only': '仅频道主/管理员',
            'all': '全部评论'
        },
        'toggle_action': 'toggle_comment_forward_scope',
        'toggle_func': lambda current: 'all' if str(current or 'owner_only').strip().lower() == 'owner_only' else 'owner_only'
    },
    'copy_rule': {
        'display_name': '复制规则',
        'toggle_action': 'copy_rule',
        'toggle_func': None
    },
    'copy_keyword': {
        'display_name': '复制关键字',
        'toggle_action': 'copy_keyword',
        'toggle_func': None
    },
    'copy_replace': {
        'display_name': '复制替换',
        'toggle_action': 'copy_replace',
        'toggle_func': None
    },
    'clear_keyword': {
        'display_name': '清空所有关键字',
        'toggle_action': 'clear_keyword',
        'toggle_func': None
    },
    'clear_replace': {
        'display_name': '清空所有替换规则',
        'toggle_action': 'clear_replace',
        'toggle_func': None
    },
    'delete_rule': {
        'display_name': '删除规则',
        'toggle_action': 'delete_rule',
        'toggle_func': None
    },
    'null': {
        'display_name': '-----------',
        'toggle_action': 'null',
        'toggle_func': None
    },
    'set_userinfo_template': {
        'display_name': '设置用户信息模板',
        'toggle_action': 'set_userinfo_template',
        'toggle_func': None
    },
    'set_time_template': {
        'display_name': '设置时间模板',
        'toggle_action': 'set_time_template',
        'toggle_func': None
    },
    'set_original_link_template': {
        'display_name': '设置原始链接模板',
        'toggle_action': 'set_original_link_template',
        'toggle_func': None
    },
    'reverse_blacklist': {
        'display_name': '反转黑名单',
        'toggle_action': 'toggle_reverse_blacklist',
        'toggle_func': None
    },
    'reverse_whitelist': {
        'display_name': '反转白名单',
        'toggle_action': 'toggle_reverse_whitelist',
        'toggle_func': None
    }
}

PUSH_SETTINGS = {
    'enable_push_channel': {
        'display_name': '启用推送',
        'toggle_action': 'toggle_enable_push',
        'toggle_func': None
    },
    'add_push_channel': {
        'display_name': '➕ 添加推送配置',
        'toggle_action': 'add_push_channel',
        'toggle_func': None
    },
    'enable_only_push': {
        'display_name': '只转发到推送配置',
        'toggle_action': 'toggle_enable_only_push',
        'toggle_func': None
    }
}

async def create_settings_text(rule):
    """创建设置信息文本"""
    text = (
        "📋 管理转发规则\n\n"
        f"规则ID: `{rule.id}`\n" 
        f"{rule.source_chat.name} --> {rule.target_chat.name}"
    )
    if not rule.use_bot:
        text += ("\n\n当前使用用户账号：AI、改写、正文署名等高级设置仍可查看和保存；"
                 "切换机器人模式后生效。")
    if should_hide_forward_source(rule):
        text += ("\n\n🙈 隐藏转发模式已开启：强制隐藏转发标记和发送者署名；"
                 "关闭后按原生转发保留来源；正文署名偏好会恢复生效。")
    return text

async def create_buttons(rule, page=1):
    """创建双列规则菜单；page 保留兼容已发送的分页按钮。"""
    strict = should_hide_forward_source(rule)
    is_current = rule.target_chat.current_add_id == rule.source_chat.telegram_chat_id
    filter_mode = RULE_SETTINGS['forward_mode']['values'][rule.forward_mode]
    filter_mode = (filter_mode.replace('先黑名单后白名单', '黑→白')
                   .replace('先白名单后黑名单', '白→黑')
                   .replace('仅黑名单', '黑名单').replace('仅白名单', '白名单'))
    buttons = [
        [
            Button.inline(f"{'✅ ' if is_current else ''}应用当前规则", f"toggle_current:{rule.id}"),
            Button.inline(f"规则启用: {RULE_SETTINGS['enable_rule']['values'][rule.enable_rule]}", f"toggle_enable_rule:{rule.id}"),
        ],
        [
            Button.inline(f"关键词添加: {RULE_SETTINGS['add_mode']['values'][rule.add_mode]}", f"toggle_add_mode:{rule.id}"),
            Button.inline(f"🔎 关键词含发送者: {'开' if rule.is_filter_user_info else '关'}", f"toggle_filter_user_info:{rule.id}"),
        ],
        [
            Button.inline(f"⚙️ 处理模式: {RULE_SETTINGS['handle_mode']['values'][rule.handle_mode]}", f"toggle_handle_mode:{rule.id}"),
            Button.inline(f"📥 过滤: {filter_mode}", f"toggle_forward_mode:{rule.id}"),
        ],
        [Button.inline(f"🤖 发送账号: {'机器人' if rule.use_bot else '用户账号'}", f"toggle_bot:{rule.id}")],
        [
            Button.inline(f"🔄 替换模式: {'开启' if rule.is_replace else '关闭'}", f"toggle_replace:{rule.id}"),
            Button.inline(f"📝 消息格式: {'Markdown' if rule.message_mode == MessageMode.MARKDOWN else 'HTML'}", f"toggle_message_mode:{rule.id}"),
        ],
        [
            Button.inline(f"👁 预览模式: {RULE_SETTINGS['is_preview']['values'][rule.is_preview].replace('跟随原消息', '跟随')}", f"toggle_preview:{rule.id}"),
            Button.inline(f"🔗 原始链接: {'附带' if rule.is_original_link else '不附带'}", f"toggle_original_link:{rule.id}"),
        ],
        [
            Button.inline(f"👤 正文发送者: {'强制隐藏' if strict else ('添加' if rule.is_original_sender else '不添加')}", f"toggle_original_sender:{rule.id}"),
            Button.inline(f"⏰ 发送时间: {'显示' if rule.is_original_time else '隐藏'}", f"toggle_original_time:{rule.id}"),
        ],
        [
            Button.inline(f"🗑 删除原消息: {'开启' if rule.is_delete_original else '关闭'}", f"toggle_delete_original:{rule.id}"),
            Button.inline(f"💬 评论区按钮: {'开启' if rule.enable_comment_button else '关闭'}", f"toggle_enable_comment_button:{rule.id}"),
        ],
        [
            Button.inline(f"⏱ 延迟处理: {'开启' if rule.enable_delay else '关闭'}", f"toggle_enable_delay:{rule.id}"),
            Button.inline(f"🙈 隐藏转发模式: {'开启' if strict else '关闭'}", f"toggle_strict_hide_sender:{rule.id}"),
        ],
        [
            Button.inline(f"🔄 同步规则: {'开启' if rule.enable_sync else '关闭'}", f"toggle_enable_sync:{rule.id}"),
            Button.inline("📡 同步设置", f"set_sync_rule:{rule.id}"),
        ],
        [
            Button.inline("🤖 AI设置", f"ai_settings:{rule.id}"),
            Button.inline("🎬 媒体设置", f"media_settings:{rule.id}"),
        ],
        [
            Button.inline("➕ 其他设置", f"other_settings:{rule.id}"),
            Button.inline("🔔 推送设置", f"push_settings:{rule.id}"),
        ],
        [Button.inline("📽 转发视频（严格筛选）", f"forward_all_videos:{rule.id}")],
        [
            Button.inline("🗑 删除规则", f"perform_delete_rule:{rule.id}"),
            Button.inline("📖 四项设置说明", f"rule_setting_guide:{rule.id}"),
        ],
        [
            Button.inline("👈 返回", "settings"),
            Button.inline("❌ 关闭", "close_settings"),
        ],
    ]
    if UFB_ENABLED == 'true':
        buttons[3].append(Button.inline(f"☁️ UFB: {'开' if rule.is_ufb else '关'}", f"toggle_ufb:{rule.id}"))
    return buttons
