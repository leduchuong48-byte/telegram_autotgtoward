VERSION = "3.5"
APP_NAME = "telegram_chanel_autotoward"
REPO_URL = "https://github.com/leduchuong48-byte/telegram_autotgtoward"

# 版本号说明
VERSION_INFO = {
    "major": 3,        # 主版本号：重大更新，可能不兼容旧版本
    "feature": 5,      # 功能版本号：添加重要新功能
    "minor": 0,        # 次要版本号：添加小功能或优化
    "patch": 0,        # 补丁版本号：Bug修复和小改动
}


UPDATE_INFO = f"""<blockquote><b>✨ 更新日志 v{VERSION}</b>

- 持久化转发作业、自动重试、死信和手动重试
- 稳定 MTProto random_id，避免重试产生重复消息
- 实时监听与普通历史回填统一进入同一作业队列
- 允许转发的来源禁止磁盘及内存下载，改写使用服务器媒体引用
- 修复编辑模式下载和中断下载临时文件残留
- 新增独立隐藏来源选项，冲突下载任务明确拒绝
- 源码及加密运行数据使用 NAS Git 备份
- 新增 disabled / canary / active 三档运行模式

</blockquote>
"""


WELCOME_TEXT = (
    f"欢迎使用 {APP_NAME}!\n"
    f"当前版本 v{VERSION}\n"
    f"仓库地址：{REPO_URL}"
)
