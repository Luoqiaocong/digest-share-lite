# Digest Share Lite

把零散的读书、播客与技术文章笔记整理成结构化知识卡片，并生成支持密码保护、有效期与查看次数上限的轻量分享链接。

> 在线体验：[https://digest.heiseven.top](https://digest.heiseven.top)

## 核心功能

- **AI 一键提炼笔记**：支持对接 DeepSeek 及任意 OpenAI 兼容大模型接口，将零散摘录自动整理为标题、总结、核心观点、金句与标签，并内置格式校验与防编造原链接保护。
- **结构化知识卡片**：支持按书籍、播客、文章、随笔分类沉淀，内置零构建依赖的网页工作台，开箱即可起草、预览与分享。
- **安全可控的分享链接**：
  - 高强度随机分享标识，支持设置访问密码、过期时间与最大查看次数（设为 `1` 即「阅后即焚」）；
  - 密码采用 Argon2 安全加密存储，解锁成功后在不限次场景下自动签发短效 Cookie，刷新免重输密码；
  - 内置解锁防爆破限流（默认开箱即用的内存限流，配置 Redis 后自动切换为分布式原子限流并在故障时优雅降级）。
- **轻量容器化部署**：提供预构建公开 Docker 镜像与 `docker-compose.yml`，一键拉起应用、Redis 与 Caddy 自动 HTTPS 反向代理。

## 本地快速启动

环境要求：Python 3.12+、[uv](https://docs.astral.sh/uv/)。

```bash
# 1. 克隆仓库并安装依赖
git clone https://github.com/Luoqiaocong/digest-share-lite.git
cd digest-share-lite
uv sync

# 2. （可选）从模板生成配置文件（不配置 .env 也可直接体验卡片与分享功能）
cp .env.example .env

# 3. 启动服务（默认监听 http://127.0.0.1:8070）
uv run uvicorn main:app --reload --port 8070
```

启动后访问：
- 知识卡片工作台：`http://127.0.0.1:8070/`
- OpenAPI 接口文档：`http://127.0.0.1:8070/docs`

## Docker Compose 一键上线（含自动 HTTPS）

项目已发布预构建镜像 `ghcr.io/luoqiaocong/digest-share-lite:0.3.0`（同步提供 `:latest`），在任意已安装 Docker 与 Docker Compose 的 Linux 服务器上即可快速部署：

```bash
# 1. 获取部署编排文件
git clone https://github.com/Luoqiaocong/digest-share-lite.git
cd digest-share-lite

# 2. 创建生产环境变量文件（切勿提交到 Git）
cp .env.example .env
# 编辑 .env：设置随机长密钥 SIGNING_SECRET、公网域名 SHARE_BASE_URL，以及可选的大模型 API 配置
```

```bash
# 3. 修改域名并配置网络
# - 将 Caddyfile 与 docker-compose.yml 中的域名替换为你自己的域名
# - 在域名服务商处添加 A 记录指向服务器公网 IP
# - 在云服务器防火墙 / 安全组放行 TCP 80 和 443 端口

# 4. 拉取镜像并后台启动全部服务（后端 + Redis + Caddy 自动 HTTPS）
docker compose up -d
```

> **提示**：
> - 首次启动后等待 5~10 秒，Caddy 会自动申请并续期 Let's Encrypt HTTPS 证书，访问 `https://<你的域名>` 即可。
> - 修改 `.env` 配置后，请执行 `docker compose up -d`（而非 `docker compose restart`）重建容器以使新配置生效；数据库与证书均通过 Docker 命名卷持久化，重建容器不会丢失数据。
> - 若暂不配置公网域名，可通过 SSH 本地端口转发（`ssh -L 8070:127.0.0.1:8070 <你的服务器>`）在本机浏览器打开 `http://127.0.0.1:8070` 预览。

## 环境变量说明

完整模板见 [.env.example](.env.example)，以下为常用配置项：

| 变量名 | 是否必填 | 说明 |
| --- | --- | --- |
| `SHARE_BASE_URL` | 推荐 | 对外生成的分享链接前缀，生产环境填写 `https://<你的域名>` |
| `SIGNING_SECRET` | 生产必填 | 用于签发解锁票据的随机密钥，生产环境务必替换为 32 位以上随机字符串 |
| `DATABASE_URL` | 可选 | 数据库连接串（留空默认使用 SQLite；Docker 编排已默认指向持久化数据卷） |
| `REDIS_URL` | 可选 | Redis 连接地址（配置后自动启用 Redis 分布式限流，未配置则使用内置内存限流） |
| `LLM_API_KEY` | 可选 | 大模型 API Key（配置后启用工作台「AI 自动提炼」功能） |
| `LLM_BASE_URL` | 可选 | OpenAI 兼容接口基础地址（填到 `/v1` 为止，默认适配 DeepSeek 官方） |
| `LLM_MODEL` | 可选 | 使用的模型名称 |
| `LLM_DISABLE_THINKING` | 可选 | 对接部分思考模型遇到工具调用冲突时设为 `true` |

## API 概览

| 方法与路径 | 说明 |
| --- | --- |
| `GET /` | 知识卡片起草、AI 提炼与分享工作台 |
| `POST /api/v1/cards/extract` | AI 原始笔记结构化提炼接口 |
| `POST /api/v1/cards` | 创建知识卡片 |
| `POST /api/v1/cards/{card_id}/shares` | 为卡片生成分享链接（支持密码、有效期与查看次数上限） |
| `GET /api/v1/shares/{token}` | 查询分享链接可用状态 |
| `POST /api/v1/shares/{token}/unlock` | 校验密码并解锁分享卡片 |
| `DELETE /api/v1/shares/{token}` | 撤销分享链接 |
| `GET /api/v1/s/{token}` | 访客分享页 / 密码解锁页 / 失效提示页 |

## 运行测试

```bash
uv run pytest -v
```

包含 30 个自动化测试用例，覆盖卡片创建、加密分享、访问次数并发控制、解锁限流与离线模拟 AI 提炼流程。

## 版本演进

- [x] **v0.1.0**：知识卡片管理、密码加密分享、网页工作台与自动化测试
- [x] **v0.2.0**：解锁免重输票据、查看次数上限 / 阅后即焚、内存与 Redis 限流
- [x] **v0.3.0**：AI 原始笔记结构化抽取、容错自纠与 Docker / GHCR / Caddy 一键上线
- [ ] **v0.4.0**：Markdown / `.ics` 导出与抽取质量离线评估
