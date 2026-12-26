# Digest Share Lite

把零散的读书、播客与技术文章笔记整理成结构化知识卡片，并生成带密码、有效期与查看次数上限的轻量加密分享链接。

## 核心特性（v0.3.0）

- **AI 笔记结构化抽取（v0.3）**：内置零框架直连 OpenAI 兼容接口（默认适配 DeepSeek 官方 `deepseek-chat`）的结构化抽取引擎，采用「Function Calling 主路径 → Prompt Schema 兜底 + Pydantic 报错回灌自纠」双路径容错策略，并配备防编造 URL 护栏（自动剥离原文未出现的幻觉链接）；工作台一键提炼并自动回填预览。

- **结构化知识卡片**：支持来源类型（`book` / `podcast` / `article` / `note`）、一句话总结、核心观点、金句与标签，使用 Pydantic v2 严格校验与空白清洗。
- **高熵分享 Token**：基于 `secrets.token_urlsafe(32)`（256-bit CSPRNG）生成不可猜测的短链标识，内部主键与外部凭证彻底解耦。
- **异步 Argon2 口令保护**：密码哈希与校验通过 `anyio.to_thread.run_sync` 卸载到工作线程（`argon2-cffi` C 扩展释放 GIL），避免阻塞 FastAPI 事件循环；解锁走 `POST` JSON Body，绝不在 URL 中传递密码。
- **HMAC 短效解锁票据（v0.2）**：首次输密通过后签发 `HMAC-SHA256` 票据并种入精准作用域（`Path=/api/v1/s/{token}`、`HttpOnly`、`SameSite=Lax`）Cookie，30 分钟内刷新秒开、跳过 Argon2 重算且不注水 `view_count`；链接撤销/过期或票据失效时自动清理旧 Cookie。
- **可选查看次数上限 / 阅后即焚（v0.2）**：默认不限次，可选 `max_views`（`1` 即阅后即焚）；采用「Fast-Fail 前置快筛 + `UPDATE ... WHERE (max_views IS NULL OR view_count < max_views) RETURNING view_count` 条件原子更新」双保险，彻底消灭并发超卖。
- **解锁防爆破限流（v0.2）**：按 `unlock:{token}:{ip}` 维度实施固定窗口限流，超限直接返回 `429 Too Many Requests` + `Retry-After` 挡在 Argon2 门外；默认零依赖内存实现（`time.monotonic()` + 过期清理），配置 `REDIS_URL` 后自动切换为 6 行 **Redis Lua 原子脚本**，Redis 不可达时优雅降级回退内存版。
- **防枚举与零前端构建依赖**：不存在与已撤销链接返回一致的 `unavailable` / `404`；内置服务端 HTML 卡片起草工作台（`GET /`）、密码解锁页与防 XSS 分享展示页（`GET /api/v1/s/{token}`）。
- **容器化与一键部署**：提供两阶段 `uv` 缓存 `Dockerfile`、多容器 `docker-compose.yml`（FastAPI + Redis + SQLite 持久化命名卷 + Caddy 自动 HTTPS 反代）与公开 GHCR 镜像（`ghcr.io/luoqiaocong/digest-share-lite:0.3.0`），内置内网反代真实 IP 透传配置（`--proxy-headers`）。

## 快速启动（Windows PowerShell）

```powershell
# 1. 安装依赖
uv sync

# 2. （可选）参考模板配置环境变量（未配置 .env 也可开箱即用）
Copy-Item .env.example .env

# 3. 启动服务（默认监听 http://127.0.0.1:8070）
uv run uvicorn main:app --reload --port 8070
```

启动后访问：
- 卡片起草与分享工作台：`http://127.0.0.1:8070/`
- OpenAPI 交互文档：`http://127.0.0.1:8070/docs`

> 提示：若从 `v0.1.0` 升级到本地 `v0.2.0` 且已有旧的 `data/digest.db`，因 `card_shares` 新增了 `max_views` 列，删除旧 `data/digest.db` 后重启即可自动重建表结构。

## Docker Compose 一键部署（GHCR + Redis + Caddy 自动 HTTPS）

项目已发布公开镜像 `ghcr.io/luoqiaocong/digest-share-lite:0.3.0`（同时提供 `:latest`），可直接在任意安装了 Docker 的 Linux 服务器上拉取运行，无需现场编译依赖。

```bash
# 1. 克隆仓库并准备环境变量（.env 仅存服务器本地，不会提交到 Git）
git clone https://github.com/Luoqiaocong/digest-share-lite.git
cd digest-share-lite
cp .env.example .env
# 编辑 .env：务必替换 SIGNING_SECRET，按需填写 SHARE_BASE_URL 与 OpenAI 兼容 LLM_API_KEY / LLM_BASE_URL / LLM_MODEL

# 2. 将 Caddyfile 与 docker-compose.yml 中的域名替换为你的域名，
#    并确保 DNS A 记录指向服务器公网 IP、防火墙放行 TCP 80 / 443 端口

# 3. 拉取镜像并后台启动（app + redis + caddy）
docker compose up -d
```

生产编排内置的工程细节：
- **数据与证书双持久化**：通过命名卷 `digest-data:/app/data` 持久化 SQLite 数据库（显式固定 `DATABASE_URL=sqlite+aiosqlite:////app/data/digest.db`，避免 `uv sync --no-editable` 后默认相对路径漂移进 `.venv/site-packages`），通过 `caddy-data:/data` 持久化 Let's Encrypt HTTPS 证书。
- **跨容器 Redis Lua 限流与真实 IP 透传**：`app` 在 `redis` 通过健康检查（`service_healthy`）后再启动，仅通过 Docker 内网 `digest-net` 暴露给 Caddy，并启用 `--proxy-headers --forwarded-allow-ips "172.16.0.0/12"` 解析真实访客 IP，防止反代场景下全网共用内网 IP 误触发 `429`。
- **配置热更新提示**：修改 `.env` 后需执行 `docker compose up -d`（而非 `docker compose restart`）重建容器以加载新环境变量。
- **纯本地/无域名预览**：若暂不配公网域名，可在本地通过 SSH 隧道 `ssh -L 8070:127.0.0.1:8070 <your-server>` 转发后访问 `http://127.0.0.1:8070`。

## 运行测试

```powershell
uv run pytest -v
```

当前包含 **30 个异步自动化测试**（隔离 `tmp_path` SQLite 库 + Windows 句柄释放），覆盖安全鉴权、XSS、防枚举、外键级联、HMAC 票据、10 并发 `max_views` 防超卖压测、内存 / Redis Lua 限流与降级回退，以及基于离线 `FakeLLMClient` 的双路径 AI 抽取、报错自纠与防编造护栏验证。

## API 概览

| 方法与路径 | 说明 |
|---|---|
| `GET /` | 知识卡片起草、AI 一键提炼与加密分享工作台 |
| `POST /api/v1/cards/extract` | AI 原始笔记结构化提炼接口（Function Calling 主路径 + Prompt 自纠兜底） |
| `POST /api/v1/cards` | 创建结构化知识卡片 |
| `POST /api/v1/cards/{card_id}/shares` | 为卡片生成分享链接（可选密码、有效期与 `max_views`） |
| `GET /api/v1/shares/{token}` | 预检分享链接状态（`available` / `expired` / `exhausted` / `unavailable`） |
| `POST /api/v1/shares/{token}/unlock` | 限流保护下的密码解锁接口（成功种下短效解锁 Cookie 并原子递增查看次数） |
| `DELETE /api/v1/shares/{token}` | 撤销分享链接 |
| `GET /api/v1/s/{token}` | 访客分享页 / 密码解锁页 / 失效提示页（HTML） |

## 演进路线

- [x] **v0.1.0**：SQLAlchemy 2.0 异步 SQLite + CSPRNG Token + Argon2 加密分享 + 零依赖 HTML 工作台 + `pytest` 自动化测试
- [x] **v0.2.0**：HMAC 短效解锁票据（刷新免重输）+ 阅后即焚 / `max_views` 并发原子扣减 + 内存 / Redis Lua 固定窗口限流
- [x] **v0.3.0**：原始笔记 LLM 结构化抽取引擎（DeepSeek / OpenAI 兼容）+ 失败自纠回退 + 防编造护栏 + 离线 `FakeLLMClient` 单测 + Docker / GHCR / Caddy 自动 HTTPS 一键部署
- [ ] **v0.4.0**：零依赖 Markdown / `.ics` 导出与抽取效果离线评估
