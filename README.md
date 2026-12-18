# Digest Share Lite

把零散的读书、播客与技术文章笔记整理成结构化知识卡片，并生成带密码、有效期与查看次数上限的轻量加密分享链接。

## 核心特性（v0.2.0）

- **结构化知识卡片**：支持来源类型（`book` / `podcast` / `article` / `note`）、一句话总结、核心观点、金句与标签，使用 Pydantic v2 严格校验与空白清洗。
- **高熵分享 Token**：基于 `secrets.token_urlsafe(32)`（256-bit CSPRNG）生成不可猜测的短链标识，内部主键与外部凭证彻底解耦。
- **异步 Argon2 口令保护**：密码哈希与校验通过 `anyio.to_thread.run_sync` 卸载到工作线程（`argon2-cffi` C 扩展释放 GIL），避免阻塞 FastAPI 事件循环；解锁走 `POST` JSON Body，绝不在 URL 中传递密码。
- **HMAC 短效解锁票据（v0.2）**：首次输密通过后签发 `HMAC-SHA256` 票据并种入精准作用域（`Path=/api/v1/s/{token}`、`HttpOnly`、`SameSite=Lax`）Cookie，30 分钟内刷新秒开、跳过 Argon2 重算且不注水 `view_count`；链接撤销/过期或票据失效时自动清理旧 Cookie。
- **可选查看次数上限 / 阅后即焚（v0.2）**：默认不限次，可选 `max_views`（`1` 即阅后即焚）；采用「Fast-Fail 前置快筛 + `UPDATE ... WHERE (max_views IS NULL OR view_count < max_views) RETURNING view_count` 条件原子更新」双保险，彻底消灭并发超卖。
- **解锁防爆破限流（v0.2）**：按 `unlock:{token}:{ip}` 维度实施固定窗口限流，超限直接返回 `429 Too Many Requests` + `Retry-After` 挡在 Argon2 门外；默认零依赖内存实现（`time.monotonic()` + 过期清理），配置 `REDIS_URL` 后自动切换为 6 行 **Redis Lua 原子脚本**，Redis 不可达时优雅降级回退内存版。
- **防枚举与零前端构建依赖**：不存在与已撤销链接返回一致的 `unavailable` / `404`；内置服务端 HTML 卡片起草工作台（`GET /`）、密码解锁页与防 XSS 分享展示页（`GET /api/v1/s/{token}`）。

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

## 运行测试

```powershell
uv run pytest -v
```

当前包含 **23 个异步自动化测试**（隔离 `tmp_path` SQLite 库 + Windows 句柄释放），覆盖安全鉴权、XSS、防枚举、外键级联、HMAC 票据、10 并发 `max_views` 防超卖压测，以及内存 / Redis Lua 限流与降级回退。

## API 概览

| 方法与路径 | 说明 |
|---|---|
| `GET /` | 知识卡片起草与加密分享工作台 |
| `POST /api/v1/cards` | 创建结构化知识卡片 |
| `POST /api/v1/cards/{card_id}/shares` | 为卡片生成分享链接（可选密码、有效期与 `max_views`） |
| `GET /api/v1/shares/{token}` | 预检分享链接状态（`available` / `expired` / `exhausted` / `unavailable`） |
| `POST /api/v1/shares/{token}/unlock` | 限流保护下的密码解锁接口（成功种下短效解锁 Cookie 并原子递增查看次数） |
| `DELETE /api/v1/shares/{token}` | 撤销分享链接 |
| `GET /api/v1/s/{token}` | 访客分享页 / 密码解锁页 / 失效提示页（HTML） |

## 演进路线

- [x] **v0.1.0**：SQLAlchemy 2.0 异步 SQLite + CSPRNG Token + Argon2 加密分享 + 零依赖 HTML 工作台 + `pytest` 自动化测试
- [x] **v0.2.0**：HMAC 短效解锁票据（刷新免重输）+ 阅后即焚 / `max_views` 并发原子扣减 + 内存 / Redis Lua 固定窗口限流
- [ ] **v0.3.0**：原始笔记 LLM 结构化抽取引擎 + 失败回退与防编造校验
- [ ] **v0.4.0**：零依赖 Markdown / `.ics` 导出 + 离线 Fake 模型单测与抽取评估
