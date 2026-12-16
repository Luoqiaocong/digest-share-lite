# Digest Share Lite

把零散的读书、播客与技术文章笔记整理成结构化知识卡片，并生成带密码与有效期的轻量加密分享链接。

## 核心特性（v0.1.0）

- **结构化知识卡片**：支持来源类型（`book` / `podcast` / `article` / `note`）、一句话总结、核心观点、金句与标签，使用 Pydantic v2 严格校验与空白清洗。
- **高熵分享 Token**：基于 `secrets.token_urlsafe(32)`（256-bit CSPRNG）生成不可猜测的短链标识，内部主键与外部凭证彻底解耦。
- **异步 Argon2 口令保护**：密码哈希与校验通过 `anyio.to_thread.run_sync` 卸载到工作线程，避免阻塞 FastAPI 事件循环；解锁走 `POST` JSON Body，绝不在 URL 中传递密码。
- **防枚举与语义状态码**：不存在与已撤销链接返回一致的 `unavailable` 响应与 `404`；过期链接返回 `expired` 与 `410`；浏览计数使用 `UPDATE ... RETURNING` 原子自增。
- **零前端构建依赖**：内置服务端 HTML 卡片起草工作台（`GET /`）、密码解锁页与防 XSS 分享展示页（`GET /api/v1/s/{token}`）。

## 快速启动（Windows PowerShell）

```powershell
# 1. 安装依赖
uv sync

# 2. 启动服务（默认监听 http://127.0.0.1:8070）
uv run uvicorn main:app --reload --port 8070
```

启动后访问：
- 卡片起草与分享工作台：`http://127.0.0.1:8070/`
- OpenAPI 交互文档：`http://127.0.0.1:8070/docs`

## 运行测试

```powershell
uv run pytest -v
```

## API 概览

| 方法与路径 | 说明 |
|---|---|
| `GET /` | 知识卡片起草与加密分享工作台 |
| `POST /api/v1/cards` | 创建结构化知识卡片 |
| `POST /api/v1/cards/{card_id}/shares` | 为卡片生成分享链接（可选密码与有效期） |
| `GET /api/v1/shares/{token}` | 预检分享链接状态（可用/加密/过期/不可用） |
| `POST /api/v1/shares/{token}/unlock` | 通过 Body 提交密码解锁并原子递增浏览次数 |
| `DELETE /api/v1/shares/{token}` | 撤销分享链接 |
| `GET /api/v1/s/{token}` | 访客分享页 / 密码解锁页（HTML） |

## 演进路线

- [x] **v0.1.0**：SQLAlchemy 2.0 异步 SQLite + CSPRNG Token + Argon2 加密分享 + 零依赖 HTML 工作台 + `pytest` 自动化测试
- [ ] **v0.2.0**：HMAC 短效解锁票据（刷新免重输）+ 阅后即焚 / `max_views` 并发原子扣减 + 限流防爆破
- [ ] **v0.3.0**：原始笔记 LLM 结构化抽取引擎 + 失败回退与防编造校验
- [ ] **v0.4.0**：零依赖 Markdown / `.ics` 导出 + 离线 Fake 模型单测与抽取评估
