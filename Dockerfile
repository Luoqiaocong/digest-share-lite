FROM python:3.12-slim

# 1. 拷入 uv 二进制
COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

WORKDIR /app

# 2. 先拷依赖清单并只装第三方依赖（改业务代码时命中缓存）
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# 3. 再拷项目源码，把 digest-share-lite 本身装进 .venv
COPY README.md main.py ./
COPY src/ ./src/
RUN uv sync --frozen --no-dev --no-editable

# 4. 把 .venv/bin 加进 PATH，并显式固定容器内 SQLite 数据卷路径（避免 --no-editable 落入 site-packages）
RUN mkdir -p /app/data
ENV PATH="/app/.venv/bin:$PATH" \
    DATABASE_URL="sqlite+aiosqlite:////app/data/digest.db"

EXPOSE 8070
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8070"]