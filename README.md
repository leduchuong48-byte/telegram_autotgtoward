<div align="center">

<img src="./web/app/static/icons/icon-192.png" width="88" alt="Telegram AutoTG Toward" />

# Telegram AutoTG Toward

**以 Telegram Bot 命令菜单（Menu）为核心、WebUI 为辅助的自托管消息转发控制平台**

![Version](https://img.shields.io/badge/Version-3.5-0a84ff?style=flat-square)
![BotFirst](https://img.shields.io/badge/Control-Telegram_Bot_Menu-26A5E4?style=flat-square&logo=telegram&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.11+-3776ab?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/Auxiliary-FastAPI_WebUI-009688?style=flat-square&logo=fastapi&logoColor=white)
![Storage](https://img.shields.io/badge/SQLite-Job_Queue-34c759?style=flat-square&logo=sqlite&logoColor=white)
![License](https://img.shields.io/badge/License-GPL--3.0-blue?style=flat-square)

简体中文 · [English](./README_en.md)

[界面预览](#界面预览) · [解决什么问题](#解决什么问题) · [功能与边界](#功能与边界) · [部署方式](#部署方式) · [配置说明](#配置说明) · [安全说明](#安全说明)

</div>

---

## 项目介绍

**Telegram AutoTG Toward（v3.5）** 是一个以 **Telegram Bot 交互式命令菜单（Menu）** 为主要操作入口的自托管消息转发服务。日常绑定频道、调整规则开关、配置关键词/替换、开启隐藏来源、搬运讨论区评论以及触发历史回填，全部可以直接在 Telegram 聊天窗口内通过 `/settings` 与 `/` 命令菜单完成；内置的 **WebUI** 则作为辅助工具，方便在需要时浏览全局规则状态、系统日志与死信重试队列。

> [!TIP]
> **Bot 优先体验**：在目标群组发送 `/bind` 绑定来源后，发送 `/settings`（或简写 `/s`）即可呼出双列紧凑交互菜单，所有开关与模式点一下即刻保存生效。详细按钮说明可查阅 [Bot Settings 菜单产品说明书](./docs/bot-settings-product-manual.zh-CN.md)。

> [!NOTE]
> **默认安全启动**：未显式配置 `FORWARDING_MODE` 时服务将以 `disabled` 模式启动（不连接 Telegram），避免首次部署或版本升级时误发历史消息。

---

## 界面预览

### 1. Telegram Bot 命令菜单（Menu）功能标注示意图

![Telegram Bot 命令菜单功能标注示意图](./docs/screenshots/bot-command-menu.png)

### 2. `/settings` 双列规则主菜单 · 五大分区标注示意图

![/settings 双列规则主菜单标注示意图](./docs/screenshots/bot-settings-menu.png)

### 3. Bot 三大核心二级子菜单（AI / 媒体 / 评论搬运）标注示意图

![Bot 三大核心二级子菜单标注示意图](./docs/screenshots/bot-submenus.png)

<details>
<summary>展开查看辅助功能：WebUI 控制台总览</summary>

<br />

WebUI 作为 Bot 菜单的辅助面板，适合查看多规则总览、运行模式状态与持久化作业队列：

![辅助 WebUI 控制台总览](./docs/screenshots/dashboard.png)

</details>

---

## 解决什么问题

- **随时在 Telegram 内完成全部配置**：无需频繁打开浏览器或手改 YAML，直接在手机/桌面 Telegram 聊天窗口通过 `/` Menu 菜单与 `/settings` 双列按钮完成绑定、开关、加词、替换和回填。
- **转发链路脆弱、重试易重复**：底层使用持久化 SQLite 作业队列与稳定 MTProto `random_id`，遭遇容器重启或 `FloodWait` 时自动幂等重试，耗尽后转入死信队列供人工处理。
- **媒体下载占用磁盘与带宽**：允许转发的来源默认走原生转发或 Telegram 服务器侧媒体引用（`InputMedia*`），禁止落盘下载，避免临时文件残留和宿主机 IO 飙升。
- **来源隐私与评论区信息割裂**：提供独立的 `🙈 隐藏转发模式`、严格视频来源校验，以及 `💬 搬运已有评论（零下载）`（支持限定仅频道主/管理员或全部评论）。

---

## 功能与边界

### 核心能力矩阵

| 模块 | 核心能力 | 实现边界说明 |
| :--- | :--- | :--- |
| **Bot 命令与双列菜单** | 内置 `/bind`、`/settings`、`/add`、`/replace`、`/backfill`、`/copy_rule` 等全套命令，双列紧凑按钮点击即保存 | `/settings` 默认按当前目标聊天查找规则，也支持 `/settings <规则ID>` 直达 |
| **持久化作业队列** | 实时监听与历史回填统一入队，状态覆盖 `queued` / `running` / `retry` / `succeeded` / `rejected` / `dead_letter` | 仅支持单实例 SQLite 持久化队列，不建议多容器共享同一可写数据库 |
| **零下载媒体策略** | 允许转发的来源禁止磁盘与内存下载；文本/按钮改写使用服务器媒体引用复制 | 若规则与“禁止下载”策略冲突（如强制外部附件下载或 AI 看图上传），任务将被明确标记为 `download_policy` 拒绝，不会静默降级 |
| **隐私与评论搬运** | 独立 `🙈 隐藏转发模式`、严格视频来源保护、关联讨论区评论零下载搬运 | 跨账号（用户/Bot）媒体引用不共用，由实际发送会话按源消息 ID 重新获取权限与引用 |
| **过滤与内容增强** | 白名单/黑名单关键词、正则替换、媒体类型/大小/时长/扩展名过滤、AI 改写与定时总结 | 默认严格筛选；替换、AI 逐条处理、正文署名、原始链接等高级加工需选用“机器人”发送账号 |
| **运行模式与辅助 WebUI** | 支持 `disabled`、`canary`、`active` 三档运行模式；WebUI 辅助查看总览、日志与死信 | `canary` 模式必须挂载隔离的数据库和 session 副本，禁止与生产目录共用可写卷 |

### 核心处理链路

```mermaid
flowchart LR
    A["Telegram Bot 命令 / 规则菜单"] --> B["SQLite 规则配置"]
    C["实时消息 / /backfill 历史回填"] --> D["单一监听器注册表 + SQLite 作业队列"]
    B --> E["严格过滤与媒体策略引擎"]
    D --> E
    E -->|"未命中 / 策略冲突"| F["rejected（记录拒绝原因）"]
    E -->|"命中规则"| G{"需要文本/AI改写?"}
    G -->|"否"| H["原生 forwardMessages（零下载）"]
    G -->|"是"| I["服务器媒体引用 sendMedia（零下载）"]
    H --> J["succeeded / 评论区零下载搬运"]
    I --> J
    H -.->|"重试耗尽"| K["dead_letter（可手动重试）"]
    I -.->|"重试耗尽"| K
```

---

## 部署方式

### 使用 Docker Compose / Portainer 部署（推荐）

直接使用 Docker Hub 预构建镜像 `leduchuong/telegram_chanel_autotoward:3.5`（或 `:latest`）：

```yaml
services:
  autotgtoward:
    image: leduchuong/telegram_chanel_autotoward:3.5
    container_name: autotgtoward
    restart: always
    ports:
      - "1008:${WEB_PORT:-8000}"
    env_file:
      - .env
    environment:
      - INVITE_CODE=${INVITE_CODE}
      - JWT_SECRET_KEY=${JWT_SECRET_KEY}
      - TZ=${TZ:-Asia/Shanghai}
      - WEB_HOST=0.0.0.0
      - WEB_PORT=${WEB_PORT:-8000}
      - FORWARDING_MODE=${FORWARDING_MODE:-disabled}
      - FORWARD_TEMP_DIR=/app/runtime/temp
    volumes:
      - ./db:/app/db
      - ./logs:/app/logs
      - ./sessions:/app/sessions
      - ./runtime/temp:/app/runtime/temp
      - ./ufb/config:/app/ufb/config
      - ./config:/app/config
```

初始化并启动容器：

```bash
cp .env.example .env
# 编辑 .env，填写 API_ID、API_HASH、BOT_TOKEN、USER_ID、INVITE_CODE、JWT_SECRET_KEY 等必要配置
docker compose pull && docker compose up -d
```

如需从源码本地构建镜像：

```bash
docker compose -f docker-compose.yml up -d --build
```

---

## 配置说明

以下为 `.env` 中最核心的环境变量（部署前请替换为你的实际配置）：

| 变量名 | 示例占位值 | 说明 |
| :--- | :--- | :--- |
| `API_ID` | `12345678` | Telegram 开发者应用 ID |
| `API_HASH` | `your-api-key` | Telegram 开发者应用 Hash |
| `BOT_TOKEN` | `your-token` | Telegram Bot Token（由 BotFather 获取） |
| `USER_ID` | `100000000` | 管理员 Telegram 数字 ID |
| `INVITE_CODE` | `change-me` | 辅助 WebUI 首次注册管理员账号所需的邀请码 |
| `JWT_SECRET_KEY` | `change-me` | 辅助 WebUI 登录态 JWT 签名密钥 |
| `FORWARDING_MODE` | `disabled` | 运行模式：`disabled`（仅 WebUI）、`canary`（影子验证）、`active`（生产转发） |
| `WEB_PORT` | `8000` | 容器内辅助 WebUI 端口（默认映射到宿主机 `1008`） |
| `TZ` | `Asia/Shanghai` | 容器时区 |

---

## 使用方式

1. **在 Telegram 中使用 Bot 菜单（核心操作）**：将 `.env` 中的 `FORWARDING_MODE` 设为 `active` 并完成会话授权后，在目标群组中发送 `/bind` 绑定源频道，随后发送 `/settings` 打开双列菜单配置过滤、隐私隐藏与子菜单选项，再用 `/add` 添加关键词即可运行。
2. **使用辅助 WebUI（可选）**：访问 `http://localhost:1008`，用 `INVITE_CODE` 注册管理员账号后即可辅助查看规则总览、日志与死信重试。
3. **验证代码完整性**（开发者可选）：

```bash
python -m pytest -q
python -m compileall -q ai enums filters forwarding handlers managers models scheduler storage ufb utils web main.py message_listener.py
```

---

## 安全说明

> [!IMPORTANT]
> 首次部署前务必修改默认的 `INVITE_CODE` 与 `JWT_SECRET_KEY`。

> [!WARNING]
> 若需将辅助 WebUI 暴露至公网，请务必通过反向代理启用 HTTPS 与额外访问控制。

---

## 开源协议

本项目基于 **GPL-3.0** 协议开源，详见 [LICENSE](./LICENSE)。使用前请阅读 [免责声明](./DISCLAIMER.md)。
