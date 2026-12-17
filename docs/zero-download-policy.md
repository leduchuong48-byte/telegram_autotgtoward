# 媒体零下载策略与 Git 备份

## 行为

允许 Telegram 转发的来源禁止下载媒体到磁盘或内存。未能确认来源保护状态时也禁止下载。

- 无文本或按钮改写：原生 `forwardMessages`，由规则 `hide_forward_source` 控制来源显示。
- 文本替换、AI 文本处理、发送者/时间/链接、按钮：`InputMediaPhoto/InputMediaDocument` 等现有媒体引用，通过 `sendMedia/sendMultiMedia` 在 Telegram 服务器复制，不下载或上传媒体。
- 编辑原消息：只调用 `editMessage`，不下载媒体。成功编辑或无需改动都作为任务成功处理，并停止后续发送；记录开始/完成检查点，部分编辑或结果不明确时停止自动重试。
- AI 看图或外部推送附件与禁止下载策略冲突：记录明确 `download_policy` 拒绝原因，不降级成纯文本，也不绕过限制。
- 用户与机器人会话的媒体 access_hash/file_reference 不共用；由实际发送账号按源消息 ID 重新读取自身引用。机器人不能读取来源时，在任何投递前使用用户客户端并保留完整规则链；私聊/普通群消息 ID 不跨账号使用。
- 媒体引用过期：重新读取源消息，刷新引用，最多再发送一次，复用持久化随机 ID；原媒体已改变则明确停止，避免绕过已完成的筛选；禁止回退到下载。
- 消息链接提取也走服务器媒体引用，禁止下载。
- 已明确标记为禁止转发的来源保留原有下载路径；所有文件落在独立 `job-*` 目录，下载前登记目录，成功、异常或取消后统一清理。启动前清理遗留 `job-*` 目录。
- 关键词文件导入属于管理操作，独立显式下载许可；许可使用 ContextVar，不会串到其他转发任务。

投递已开始但未确认完成的旧任务继续标记为状态不明确，禁止自动重发，防止升级后把旧的非幂等投递误当成安全重试。新媒体引用请求使用持久随机 ID；引用刷新在同一次投递内部复用 ID。

实现保留 Telethon 1.38.1，未因该修复升级依赖。相册的按钮在媒体发送后添加；错误和权限限制不会触发下载补救。

## 技术依据

- Telegram 原生转发与隐藏作者：https://core.telegram.org/method/messages.forwardMessages
- 服务器媒体引用：https://core.telegram.org/constructor/inputMediaDocument
- 服务器发送媒体及随机 ID：https://core.telegram.org/method/messages.sendMedia
- 文件引用过期处理：https://core.telegram.org/api/file_reference
- Telethon 现有媒体发送：https://docs.telethon.dev/en/stable/modules/client.html
- telemirror 的 copy 模式及相册媒体引用：https://github.com/khoben/telemirror/blob/master/telemirror/mirroring.py
- tgcf 的隐藏来源复制发送：https://github.com/aahnik/tgcf/blob/main/tgcf/utils.py

## 备份及恢复

源码 remote：`<git-backup-remote>/autotgtoward.git`。

数据 remote：`<git-backup-remote>/autotgtoward-data.git`，所有数据库、配置和会话先经 GPG AES256 加密；SHA256 和解密完整性验证通过后推送，并独立克隆复验。

解密口令分别保存在 宿主机受限密钥目录与独立备份存储受限目录（通过环境变量配置），权限限制为当前用户，绝不提交 Git。

手动提交源码后运行 `scripts/backup.sh`，未提交源码会被拒绝。`scripts/backup.sh --verify-only` 独立克隆并校验加密数据。未创建自动任务。

旧备份通过 `--import-legacy` 迁入数据仓库；只有独立克隆、解密及哈希验证都通过后，`--cleanup-legacy` 才删除与记录完全一致的原备份。

恢复源码使用 Git 指定 commit/tag 重新构建镜像；恢复数据先停止服务，按数据仓库 manifest 的 `original` 路径解密并校验 SHA256。缓存及日志不进入源码仓库，不使用散落的 `.bak`、tar 或备用镜像作为长期备份。
