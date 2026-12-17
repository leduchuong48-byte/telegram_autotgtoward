from sqlalchemy import create_engine, Column, Integer, String, Boolean, ForeignKey, Enum, UniqueConstraint, DateTime, Text, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship, sessionmaker
from enums.enums import ForwardMode, PreviewMode, MessageMode, AddMode, HandleMode, CompareMode
import logging
import os
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()
Base = declarative_base()


def _enum_values(enum_cls):
    return [member.value for member in enum_cls]


def get_database_url():
    return os.getenv('DATABASE_URL', 'sqlite:///./db/forward.db')


def ensure_sqlite_dir(db_url: str):
    try:
        url = make_url(db_url)
    except Exception:
        return

    if url.get_backend_name() != 'sqlite':
        return

    database = url.database
    if not database or database == ':memory:':
        return

    db_path = database
    if not os.path.isabs(db_path):
        db_path = os.path.join(os.getcwd(), db_path)

    db_dir = os.path.dirname(db_path)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)

class Chat(Base):
    __tablename__ = 'chats'

    id = Column(Integer, primary_key=True)
    telegram_chat_id = Column(String, unique=True, nullable=False)
    name = Column(String, nullable=True)
    current_add_id = Column(String, nullable=True)

    # 关系
    source_rules = relationship('ForwardRule', foreign_keys='ForwardRule.source_chat_id', back_populates='source_chat')
    target_rules = relationship('ForwardRule', foreign_keys='ForwardRule.target_chat_id', back_populates='target_chat')

class ForwardRule(Base):
    __tablename__ = 'forward_rules'

    id = Column(Integer, primary_key=True)
    source_chat_id = Column(Integer, ForeignKey('chats.id'), nullable=False)
    target_chat_id = Column(Integer, ForeignKey('chats.id'), nullable=False)
    forward_mode = Column(Enum(ForwardMode), nullable=False, default=ForwardMode.BLACKLIST)
    use_bot = Column(Boolean, default=True)
    message_mode = Column(Enum(MessageMode), nullable=False, default=MessageMode.MARKDOWN)
    is_replace = Column(Boolean, default=False)
    is_preview = Column(Enum(PreviewMode), nullable=False, default=PreviewMode.FOLLOW)  # 三个值，开，关，按照原消息
    is_original_link = Column(Boolean, default=False)   # 是否附带原消息链接
    is_ufb = Column(Boolean, default=False)
    ufb_domain = Column(String, nullable=True)
    ufb_item = Column(String, nullable=True,default='main')
    is_delete_original = Column(Boolean, default=False)  # 是否删除原始消息
    strict_hide_sender = Column(Boolean, nullable=False, default=True, server_default="1")  # 隐藏转发标记和自动署名
    hide_forward_source = Column(Boolean, nullable=False, default=True, server_default="1")  # 隐藏 Telegram 转发来源
    is_original_sender = Column(Boolean, default=False)  # 是否附带原始消息发送人名称
    userinfo_template = Column(String, default='**{name}**', nullable=True)  # 用户信息模板
    time_template = Column(String, default='{time}', nullable=True)  # 时间模板
    original_link_template = Column(String, default='原始连接：{original_link}', nullable=True)  # 原始链接模板
    is_original_time = Column(Boolean, default=False)  # 是否附带原始消息发送时间
    add_mode = Column(Enum(AddMode), nullable=False, default=AddMode.BLACKLIST) # 添加模式,默认黑名单
    enable_rule = Column(Boolean, default=True)  # 是否启用规则
    is_filter_user_info = Column(Boolean, default=False)  # 是否过滤用户信息
    handle_mode = Column(Enum(HandleMode), nullable=False, default=HandleMode.FORWARD) # 处理模式,编辑模式和转发模式，默认转发
    enable_comment_button = Column(Boolean, default=False)  # 是否添加对应消息的评论区直达按钮
    enable_comment_forward = Column(Boolean, nullable=False, default=False, server_default="0")  # 是否搬运主帖下的已有评论（严格零下载）
    comment_forward_scope = Column(String(24), nullable=False, default="owner_only", server_default="owner_only")  # 评论搬运过滤范围: owner_only / all
    comment_forward_max_count = Column(Integer, nullable=False, default=30, server_default="30")  # 单帖最多搬运评论数（0为不限）
    enable_media_type_filter = Column(Boolean, default=False)  # 是否启用媒体类型过滤
    media_type_filter_mode = Column(Enum(AddMode), nullable=False, default=AddMode.BLACKLIST)  # 媒体类型过滤模式
    enable_media_size_filter = Column(Boolean, default=False)  # 是否启用媒体大小过滤
    max_media_size = Column(Integer, default=os.getenv('DEFAULT_MAX_MEDIA_SIZE', 10))  # 媒体大小限制，单位MB
    media_size_filter_mode = Column(
        Enum(CompareMode, values_callable=_enum_values, native_enum=False),
        nullable=False,
        default=CompareMode.LESS,
    )  # 媒体大小过滤模式
    is_send_over_media_size_message = Column(Boolean, default=True)  # 超过限制的媒体是否发送提示消息
    enable_media_duration_filter = Column(Boolean, default=False)  # 是否启用媒体时长过滤
    media_duration_minutes = Column(Integer, default=10)  # 媒体时长阈值，单位分钟
    media_duration_filter_mode = Column(
        Enum(CompareMode, values_callable=_enum_values, native_enum=False),
        nullable=False,
        default=CompareMode.LESS,
    )  # 媒体时长过滤模式
    enable_extension_filter = Column(Boolean, default=False)  # 是否启用媒体扩展名过滤
    extension_filter_mode = Column(Enum(AddMode), nullable=False, default=AddMode.BLACKLIST)  # 媒体扩展名过滤模式，默认黑名单
    enable_reverse_blacklist = Column(Boolean, default=False)  # 是否反转黑名单
    enable_reverse_whitelist = Column(Boolean, default=False)  # 是否反转白名单
    media_allow_text = Column(Boolean, default=False)  # 是否放行文本
    # 推送相关字段
    enable_push = Column(Boolean, default=False)  # 是否启用推送
    enable_only_push = Column(Boolean, default=False)  # 是否只转发到推送配置

    # AI相关字段
    is_ai = Column(Boolean, default=False)  # 是否启用AI处理
    ai_model = Column(String, nullable=True)  # 使用的AI模型
    ai_prompt = Column(String, nullable=True)  # AI处理的prompt
    enable_ai_upload_image = Column(Boolean, default=False)  # 是否启用AI图片上传功能
    is_summary = Column(Boolean, default=False)  # 是否启用AI总结
    summary_time = Column(String(5), default=os.getenv('DEFAULT_SUMMARY_TIME', '07:00'))
    summary_prompt = Column(String, nullable=True)  # AI总结的prompt
    is_keyword_after_ai = Column(Boolean, default=False) # AI处理后是否再次执行关键字过滤
    is_top_summary = Column(Boolean, default=True) # 是否顶置总结消息
    enable_delay = Column(Boolean, default=False)  # 是否启用延迟处理
    delay_seconds = Column(Integer, default=5)  # 延迟处理秒数
    # 同步功能相关
    enable_sync = Column(Boolean, default=False)  # 是否启用规则同步功能

    # 添加唯一约束
    __table_args__ = (
        UniqueConstraint('source_chat_id', 'target_chat_id', name='unique_source_target'),
    )

    # 关系
    source_chat = relationship('Chat', foreign_keys=[source_chat_id], back_populates='source_rules')
    target_chat = relationship('Chat', foreign_keys=[target_chat_id], back_populates='target_rules')
    keywords = relationship('Keyword', back_populates='rule')
    replace_rules = relationship('ReplaceRule', back_populates='rule', cascade="all, delete-orphan")
    media_types = relationship('MediaTypes', uselist=False, back_populates='rule', cascade="all, delete-orphan")
    media_extensions = relationship('MediaExtensions', back_populates='rule', cascade="all, delete-orphan")
    rule_syncs = relationship('RuleSync', back_populates='rule', cascade="all, delete-orphan")
    push_config = relationship('PushConfig', uselist=False, back_populates='rule', cascade="all, delete-orphan")

class Keyword(Base):
    __tablename__ = 'keywords'

    id = Column(Integer, primary_key=True)
    rule_id = Column(Integer, ForeignKey('forward_rules.id'), nullable=False)
    keyword = Column(String, nullable=True)
    is_regex = Column(Boolean, default=False)
    is_blacklist = Column(Boolean, default=True)

    # 关系
    rule = relationship('ForwardRule', back_populates='keywords')

    # 添加唯一约束
    __table_args__ = (
        UniqueConstraint('rule_id', 'keyword','is_regex','is_blacklist', name='unique_rule_keyword_is_regex_is_blacklist'),
    )

class ReplaceRule(Base):
    __tablename__ = 'replace_rules'

    id = Column(Integer, primary_key=True)
    rule_id = Column(Integer, ForeignKey('forward_rules.id'), nullable=False)
    pattern = Column(String, nullable=False)  # 替换模式
    content = Column(String, nullable=True)   # 替换内容

    # 关系
    rule = relationship('ForwardRule', back_populates='replace_rules')

    # 添加唯一约束
    __table_args__ = (
        UniqueConstraint('rule_id', 'pattern', 'content', name='unique_rule_pattern_content'),
    )

class ForwardReceipt(Base):
    __tablename__ = 'forward_receipts'

    id = Column(Integer, primary_key=True)
    rule_id = Column(Integer, ForeignKey('forward_rules.id'), nullable=False)
    dedup_key = Column(String, nullable=False)
    completed_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    outcome = Column(String, nullable=False, default='succeeded')
    legacy_assumed_success = Column(Boolean, nullable=False, default=False)

    __table_args__ = (
        UniqueConstraint('rule_id', 'dedup_key', name='unique_forward_receipt'),
    )


class ForwardJobRecord(Base):
    __tablename__ = 'forward_jobs'

    id = Column(Integer, primary_key=True)
    rule_id = Column(Integer, ForeignKey('forward_rules.id'), nullable=False)
    source_peer = Column(String, nullable=False)
    target_peer = Column(String, nullable=False)
    dedup_key = Column(String, nullable=False)
    message_ids = Column(Text, nullable=False)
    use_bot = Column(Boolean, nullable=False)
    primary_delivery_started = Column(Boolean, nullable=False, default=False)
    primary_delivered = Column(Boolean, nullable=False, default=False)
    push_delivery_started = Column(Boolean, nullable=False, default=False)
    push_delivered = Column(Boolean, nullable=False, default=False)
    status = Column(String, nullable=False, default='queued')
    attempt_count = Column(Integer, nullable=False, default=0)
    random_ids = Column(Text, nullable=False)
    next_attempt_at = Column(String, nullable=True)
    last_error = Column(Text, nullable=True)
    created_at = Column(String, nullable=False)
    updated_at = Column(String, nullable=False)

    __table_args__ = (
        UniqueConstraint('rule_id', 'dedup_key', name='unique_forward_job'),
    )


class SchemaMigration(Base):
    __tablename__ = 'schema_migrations'

    version = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    applied_at = Column(String, nullable=False)

class MediaTypes(Base):
    __tablename__ = 'media_types'

    id = Column(Integer, primary_key=True)
    rule_id = Column(Integer, ForeignKey('forward_rules.id'), nullable=False, unique=True)
    photo = Column(Boolean, default=False)
    document = Column(Boolean, default=False)
    video = Column(Boolean, default=False)
    audio = Column(Boolean, default=False)
    voice = Column(Boolean, default=False)
    text = Column(Boolean, default=False)

    # 关系
    rule = relationship('ForwardRule', back_populates='media_types')


class MediaExtensions(Base):
    __tablename__ = 'media_extensions'

    id = Column(Integer, primary_key=True)
    rule_id = Column(Integer, ForeignKey('forward_rules.id'), nullable=False)
    extension = Column(String, nullable=False)  # 存储不带点的扩展名，如 "jpg", "pdf"

    # 关系
    rule = relationship('ForwardRule', back_populates='media_extensions')

    # 添加唯一约束
    __table_args__ = (
        UniqueConstraint('rule_id', 'extension', name='unique_rule_extension'),
    )

class RuleSync(Base):
    __tablename__ = 'rule_syncs'

    id = Column(Integer, primary_key=True)
    rule_id = Column(Integer, ForeignKey('forward_rules.id'), nullable=False)
    sync_rule_id = Column(Integer, nullable=False)

    # 关系
    rule = relationship('ForwardRule', back_populates='rule_syncs')

class PushConfig(Base):
    __tablename__ = 'push_configs'

    id = Column(Integer, primary_key=True)
    rule_id = Column(Integer, ForeignKey('forward_rules.id'), nullable=False)
    enable_push_channel = Column(Boolean, default=False)
    push_channel = Column(String, nullable=False)
    #媒体发送方式，一次一张Single还是多张Multiple
    media_send_mode = Column(String, nullable=False, default='Single')

    # 关系
    rule = relationship('ForwardRule', back_populates='push_config')

class User(Base):
    __tablename__ = 'users'

    id = Column(Integer, primary_key=True)
    username = Column(String, nullable=False)  
    password = Column(String, nullable=False)  

def migrate_db(engine):
    """数据库迁移函数，确保新字段的添加"""
    inspector = inspect(engine)
    
    # 获取当前数据库中所有表
    existing_tables = inspector.get_table_names()
    
    try:
        with engine.begin() as connection:

            # 如果rule_syncs表不存在，创建表
            if 'rule_syncs' not in existing_tables:
                logging.info("创建rule_syncs表...")
                RuleSync.__table__.create(engine)


            # 如果users表不存在，创建表
            if 'users' not in existing_tables:
                logging.info("创建users表...")
                User.__table__.create(engine)

            # 如果push_configs表不存在，创建表
            if 'push_configs' not in existing_tables:
                logging.info("创建push_configs表...")
                PushConfig.__table__.create(engine)
   
                
            # 检查forward_rules表的现有列
            forward_rules_columns = {column['name'] for column in inspector.get_columns('forward_rules')} if 'forward_rules' in existing_tables else set()

            # 如果media_types表不存在，创建表
            if 'media_types' not in existing_tables:
                logging.info("创建media_types表...")
                MediaTypes.__table__.create(engine)
                
                # 如果forward_rules表中有selected_media_types列，迁移数据到新表
                if 'selected_media_types' in forward_rules_columns:
                    logging.info("迁移媒体类型数据到新表...")
                    # 查询所有规则
                    rules = connection.execute(text("SELECT id, selected_media_types FROM forward_rules WHERE selected_media_types IS NOT NULL"))
                    
                    for rule in rules:
                        rule_id = rule[0]
                        selected_types = rule[1]
                        if selected_types:
                            # 创建媒体类型记录
                            media_types_data = {
                                'photo': 'photo' in selected_types,
                                'document': 'document' in selected_types,
                                'video': 'video' in selected_types,
                                'audio': 'audio' in selected_types,
                                'voice': 'voice' in selected_types,
                                'text': 'text' in selected_types
                            }
                            
                            # 插入数据
                            connection.execute(
                                text("""
                                INSERT INTO media_types (rule_id, photo, document, video, audio, voice, text)
                                VALUES (:rule_id, :photo, :document, :video, :audio, :voice, :text)
                                """),
                                {
                                    'rule_id': rule_id,
                                    'photo': media_types_data['photo'],
                                    'document': media_types_data['document'],
                                    'video': media_types_data['video'],
                                    'audio': media_types_data['audio'],
                                    'voice': media_types_data['voice'],
                                    'text': media_types_data['text']
                                }
                            )
            if 'media_extensions' not in existing_tables:
                logging.info("创建media_extensions表...")
                MediaExtensions.__table__.create(engine)
                
    except Exception as e:
        logging.error(f'迁移媒体类型数据时出错: {str(e)}')
    
            


    # 检查forward_rules表的现有列
    forward_rules_columns = {column['name'] for column in inspector.get_columns('forward_rules')} if 'forward_rules' in existing_tables else set()

    # 检查media_types表的现有列
    if 'media_types' in existing_tables:
        media_types_columns = {column['name'] for column in inspector.get_columns('media_types')}
    else:
        media_types_columns = set()

    # 检查Keyword表的现有列
    keyword_columns = {column['name'] for column in inspector.get_columns('keywords')}

    # 需要添加的新列及其默认值
    forward_rules_new_columns = {
        'strict_hide_sender': 'ALTER TABLE forward_rules ADD COLUMN strict_hide_sender BOOLEAN NOT NULL DEFAULT FALSE',
        'hide_forward_source': 'ALTER TABLE forward_rules ADD COLUMN hide_forward_source BOOLEAN NOT NULL DEFAULT TRUE',
        'is_ai': 'ALTER TABLE forward_rules ADD COLUMN is_ai BOOLEAN DEFAULT FALSE',
        'ai_model': 'ALTER TABLE forward_rules ADD COLUMN ai_model VARCHAR DEFAULT NULL',
        'ai_prompt': 'ALTER TABLE forward_rules ADD COLUMN ai_prompt VARCHAR DEFAULT NULL',
        'is_summary': 'ALTER TABLE forward_rules ADD COLUMN is_summary BOOLEAN DEFAULT FALSE',
        'summary_time': 'ALTER TABLE forward_rules ADD COLUMN summary_time VARCHAR DEFAULT "07:00"',
        'summary_prompt': 'ALTER TABLE forward_rules ADD COLUMN summary_prompt VARCHAR DEFAULT NULL',
        'is_delete_original': 'ALTER TABLE forward_rules ADD COLUMN is_delete_original BOOLEAN DEFAULT FALSE',
        'is_original_sender': 'ALTER TABLE forward_rules ADD COLUMN is_original_sender BOOLEAN DEFAULT FALSE',
        'is_original_time': 'ALTER TABLE forward_rules ADD COLUMN is_original_time BOOLEAN DEFAULT FALSE',
        'is_keyword_after_ai': 'ALTER TABLE forward_rules ADD COLUMN is_keyword_after_ai BOOLEAN DEFAULT FALSE',
        'add_mode': 'ALTER TABLE forward_rules ADD COLUMN add_mode VARCHAR DEFAULT "BLACKLIST"',
        'enable_rule': 'ALTER TABLE forward_rules ADD COLUMN enable_rule BOOLEAN DEFAULT TRUE',
        'is_top_summary': 'ALTER TABLE forward_rules ADD COLUMN is_top_summary BOOLEAN DEFAULT TRUE',
        'is_filter_user_info': 'ALTER TABLE forward_rules ADD COLUMN is_filter_user_info BOOLEAN DEFAULT FALSE',
        'enable_delay': 'ALTER TABLE forward_rules ADD COLUMN enable_delay BOOLEAN DEFAULT FALSE',
        'delay_seconds': 'ALTER TABLE forward_rules ADD COLUMN delay_seconds INTEGER DEFAULT 5',
        'handle_mode': 'ALTER TABLE forward_rules ADD COLUMN handle_mode VARCHAR DEFAULT "FORWARD"',
        'enable_comment_button': 'ALTER TABLE forward_rules ADD COLUMN enable_comment_button BOOLEAN DEFAULT FALSE',
        'enable_comment_forward': 'ALTER TABLE forward_rules ADD COLUMN enable_comment_forward BOOLEAN NOT NULL DEFAULT 0',
        'comment_forward_scope': "ALTER TABLE forward_rules ADD COLUMN comment_forward_scope VARCHAR(24) NOT NULL DEFAULT 'owner_only'",
        'comment_forward_max_count': 'ALTER TABLE forward_rules ADD COLUMN comment_forward_max_count INTEGER NOT NULL DEFAULT 30',
        'enable_media_type_filter': 'ALTER TABLE forward_rules ADD COLUMN enable_media_type_filter BOOLEAN DEFAULT FALSE',
        'media_type_filter_mode': 'ALTER TABLE forward_rules ADD COLUMN media_type_filter_mode VARCHAR DEFAULT "BLACKLIST"',
        'enable_media_size_filter': 'ALTER TABLE forward_rules ADD COLUMN enable_media_size_filter BOOLEAN DEFAULT FALSE',
        'max_media_size': f'ALTER TABLE forward_rules ADD COLUMN max_media_size INTEGER DEFAULT {os.getenv("DEFAULT_MAX_MEDIA_SIZE", 10)}',
        'media_size_filter_mode': 'ALTER TABLE forward_rules ADD COLUMN media_size_filter_mode VARCHAR DEFAULT "less"',
        'is_send_over_media_size_message': 'ALTER TABLE forward_rules ADD COLUMN is_send_over_media_size_message BOOLEAN DEFAULT TRUE',
        'enable_media_duration_filter': 'ALTER TABLE forward_rules ADD COLUMN enable_media_duration_filter BOOLEAN DEFAULT FALSE',
        'media_duration_minutes': 'ALTER TABLE forward_rules ADD COLUMN media_duration_minutes INTEGER DEFAULT 10',
        'media_duration_filter_mode': 'ALTER TABLE forward_rules ADD COLUMN media_duration_filter_mode VARCHAR DEFAULT "less"',
        'enable_extension_filter': 'ALTER TABLE forward_rules ADD COLUMN enable_extension_filter BOOLEAN DEFAULT FALSE',
        'extension_filter_mode': 'ALTER TABLE forward_rules ADD COLUMN extension_filter_mode VARCHAR DEFAULT "BLACKLIST"',
        'enable_reverse_blacklist': 'ALTER TABLE forward_rules ADD COLUMN enable_reverse_blacklist BOOLEAN DEFAULT FALSE',
        'enable_reverse_whitelist': 'ALTER TABLE forward_rules ADD COLUMN enable_reverse_whitelist BOOLEAN DEFAULT FALSE',
        'enable_sync': 'ALTER TABLE forward_rules ADD COLUMN enable_sync BOOLEAN DEFAULT FALSE',
        'userinfo_template': 'ALTER TABLE forward_rules ADD COLUMN userinfo_template VARCHAR DEFAULT "**{name}**"',
        'time_template': 'ALTER TABLE forward_rules ADD COLUMN time_template VARCHAR DEFAULT "{time}"',
        'original_link_template': 'ALTER TABLE forward_rules ADD COLUMN original_link_template VARCHAR DEFAULT "原始连接：{original_link}"',
        'enable_push': 'ALTER TABLE forward_rules ADD COLUMN enable_push BOOLEAN DEFAULT FALSE',
        'enable_only_push': 'ALTER TABLE forward_rules ADD COLUMN enable_only_push BOOLEAN DEFAULT FALSE',
        'media_allow_text': 'ALTER TABLE forward_rules ADD COLUMN media_allow_text BOOLEAN DEFAULT FALSE',
        'enable_ai_upload_image': 'ALTER TABLE forward_rules ADD COLUMN enable_ai_upload_image BOOLEAN DEFAULT FALSE',
    }

    keywords_new_columns = {
        'is_blacklist': 'ALTER TABLE keywords ADD COLUMN is_blacklist BOOLEAN DEFAULT TRUE',
    }

    # 添加缺失的列
    with engine.begin() as connection:
        connection.execute(text("PRAGMA busy_timeout = 5000"))
        if 'media_types' in existing_tables and 'text' not in media_types_columns:
            try:
                connection.execute(text('ALTER TABLE media_types ADD COLUMN text BOOLEAN DEFAULT FALSE'))
                logging.info('已添加列: media_types.text')
            except Exception as e:
                logging.error(f'添加列 media_types.text 时出错: {str(e)}')

        # 添加forward_rules表的列
        for column, sql in forward_rules_new_columns.items():
            if column not in forward_rules_columns:
                try:
                    connection.execute(text(sql))
                    logging.info(f'已添加列: {column}')
                except Exception as e:
                    logging.error(f'添加列 {column} 时出错: {str(e)}')

        # 启动自检：修正 CompareMode 历史脏值，防止 ORM 枚举解析失败
        if 'media_size_filter_mode' in forward_rules_columns:
            try:
                normalized = connection.execute(
                    text(
                        "UPDATE forward_rules SET media_size_filter_mode = lower(trim(media_size_filter_mode)) "
                        "WHERE media_size_filter_mode IS NOT NULL"
                    )
                )
                sanitized = connection.execute(
                    text(
                        "UPDATE forward_rules SET media_size_filter_mode = 'less' "
                        "WHERE media_size_filter_mode IS NULL "
                        "OR media_size_filter_mode NOT IN ('less', 'greater')"
                    )
                )
                if (normalized.rowcount and normalized.rowcount > 0) or (sanitized.rowcount and sanitized.rowcount > 0):
                    logging.warning(
                        f"CompareMode自检(media_size_filter_mode): 标准化 {normalized.rowcount or 0} 条, 兜底修复 {sanitized.rowcount or 0} 条"
                    )
            except Exception as e:
                logging.error(f'修正 media_size_filter_mode 旧值时出错: {str(e)}')

        if 'media_duration_filter_mode' in forward_rules_columns:
            try:
                normalized = connection.execute(
                    text(
                        "UPDATE forward_rules SET media_duration_filter_mode = lower(trim(media_duration_filter_mode)) "
                        "WHERE media_duration_filter_mode IS NOT NULL"
                    )
                )
                sanitized = connection.execute(
                    text(
                        "UPDATE forward_rules SET media_duration_filter_mode = 'less' "
                        "WHERE media_duration_filter_mode IS NULL "
                        "OR media_duration_filter_mode NOT IN ('less', 'greater')"
                    )
                )
                if (normalized.rowcount and normalized.rowcount > 0) or (sanitized.rowcount and sanitized.rowcount > 0):
                    logging.warning(
                        f"CompareMode自检(media_duration_filter_mode): 标准化 {normalized.rowcount or 0} 条, 兜底修复 {sanitized.rowcount or 0} 条"
                    )
            except Exception as e:
                logging.error(f'修正 media_duration_filter_mode 旧值时出错: {str(e)}')
                    

        # 添加keywords表的列
        for column, sql in keywords_new_columns.items():
            if column not in keyword_columns:
                try:
                    connection.execute(text(sql))
                    logging.info(f'已添加列: {column}')
                except Exception as e:
                    logging.error(f'添加列 {column} 时出错: {str(e)}')

        #先检查forward_rules表的列的forward_mode是否存在
        if 'forward_mode' not in forward_rules_columns:
            # 修改forward_rules表的列mode为forward_mode
            connection.execute(text("ALTER TABLE forward_rules RENAME COLUMN mode TO forward_mode"))
            logging.info('修改forward_rules表的列mode为forward_mode成功')

        # 统一 chats 表中的频道ID格式，避免 373... 与 -100373... 双记录导致规则不命中
        try:
            merged_count = 0
            normalized_count = 0

            legacy_rows = connection.execute(text("""
                SELECT id, telegram_chat_id, name, current_add_id
                FROM chats
                WHERE telegram_chat_id LIKE '-100%'
            """)).fetchall()

            for row in legacy_rows:
                chat_id = row[0]
                legacy_id = row[1] or ''
                legacy_name = row[2]
                legacy_current_add_id = row[3]
                canonical_id = legacy_id[4:] if legacy_id.startswith('-100') else legacy_id

                if not canonical_id or not canonical_id.isdigit():
                    continue

                existing = connection.execute(
                    text("SELECT id, name, current_add_id FROM chats WHERE telegram_chat_id = :cid LIMIT 1"),
                    {"cid": canonical_id},
                ).fetchone()

                if existing and existing[0] != chat_id:
                    primary_id = existing[0]
                    primary_name = existing[1]
                    primary_current_add_id = existing[2]

                    connection.execute(
                        text("UPDATE forward_rules SET source_chat_id = :to_id WHERE source_chat_id = :from_id"),
                        {"to_id": primary_id, "from_id": chat_id},
                    )
                    connection.execute(
                        text("UPDATE forward_rules SET target_chat_id = :to_id WHERE target_chat_id = :from_id"),
                        {"to_id": primary_id, "from_id": chat_id},
                    )

                    if (not primary_name) and legacy_name:
                        connection.execute(
                            text("UPDATE chats SET name = :name WHERE id = :id"),
                            {"name": legacy_name, "id": primary_id},
                        )

                    if (not primary_current_add_id) and legacy_current_add_id:
                        normalized_current = (
                            legacy_current_add_id[4:]
                            if isinstance(legacy_current_add_id, str) and legacy_current_add_id.startswith('-100')
                            else legacy_current_add_id
                        )
                        connection.execute(
                            text("UPDATE chats SET current_add_id = :current_add_id WHERE id = :id"),
                            {"current_add_id": normalized_current, "id": primary_id},
                        )

                    connection.execute(text("DELETE FROM chats WHERE id = :id"), {"id": chat_id})
                    merged_count += 1
                    continue

                connection.execute(
                    text("UPDATE chats SET telegram_chat_id = :cid WHERE id = :id"),
                    {"cid": canonical_id, "id": chat_id},
                )
                normalized_count += 1

            # 同步 current_add_id 到统一格式
            connection.execute(
                text("UPDATE chats SET current_add_id = substr(current_add_id, 5) WHERE current_add_id LIKE '-100%'")
            )

            if merged_count or normalized_count:
                logging.info(
                    f'chats 频道ID标准化完成: 合并 {merged_count} 条，规范化 {normalized_count} 条'
                )
        except Exception as e:
            logging.error(f'标准化 chats 频道ID时出错: {str(e)}')

        # 修改keywords表的唯一约束
        try:
            result = connection.execute(text("""
                SELECT name FROM sqlite_master
                WHERE type='index' AND name='unique_rule_keyword_is_regex_is_blacklist'
            """))
            index_exists = result.fetchone() is not None
            if not index_exists:
                logging.info('开始更新 keywords 表的唯一约束...')

                # 统一空值，保证唯一索引语义稳定
                connection.execute(text("UPDATE keywords SET is_regex = 0 WHERE is_regex IS NULL"))
                connection.execute(text("UPDATE keywords SET is_blacklist = 1 WHERE is_blacklist IS NULL"))

                # 清理重复数据，保留最早的 id，避免创建唯一索引失败
                dedup_result = connection.execute(text("""
                    DELETE FROM keywords
                    WHERE id NOT IN (
                        SELECT MIN(id)
                        FROM keywords
                        GROUP BY rule_id, keyword, is_regex, is_blacklist
                    )
                """))
                if dedup_result.rowcount and dedup_result.rowcount > 0:
                    logging.info(f'去重 keywords 重复记录: {dedup_result.rowcount} 条')

                connection.execute(text("""
                    CREATE UNIQUE INDEX IF NOT EXISTS unique_rule_keyword_is_regex_is_blacklist
                    ON keywords (rule_id, keyword, is_regex, is_blacklist)
                """))
                logging.info('添加唯一约束 unique_rule_keyword_is_regex_is_blacklist 成功')
            else:
                logging.info('唯一约束已存在，跳过创建')

        except Exception as e:
            logging.error(f'更新唯一约束时出错: {str(e)}')


    from storage.privacy_migration import migrate_privacy_mode
    migrate_privacy_mode(engine)


def init_db():
    """初始化数据库"""
    db_url = get_database_url()
    ensure_sqlite_dir(db_url)
    engine = create_engine(db_url)

    # 首先创建所有表
    Base.metadata.create_all(engine)

    # 然后进行必要的迁移
    migrate_db(engine)

    return engine

def get_session():
    """创建会话工厂"""
    db_url = get_database_url()
    ensure_sqlite_dir(db_url)
    engine = create_engine(db_url)
    Session = sessionmaker(bind=engine)
    return Session()

if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    engine = init_db()
    session = get_session()
    logging.info("数据库初始化和迁移完成。")
