from datetime import timedelta
from pathlib import Path

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update

from digest_share_lite.db import build_engine, build_session_factory, get_db, init_db
from digest_share_lite.models import CardShare, DigestCard, utc_now
from digest_share_lite.rate_limit import InMemoryFixedWindowLimiter, get_unlock_rate_limiter
from main import app


def _sample_card_payload(**overrides) -> dict:
    base = {
        "title": "《数据密集型应用系统设计》第 5 章摘录",
        "source_type": "book",
        "source_url": "https://dataintensive.net/",
        "payload": {
            "summary": "主从复制的本质是在吞吐、延迟与一致性之间做权衡。",
            "key_points": [
                "同步复制保障强一致但拖慢写入",
                "异步复制延迟低但主节点宕机可能丢数据",
            ],
            "quotes": ["复制的难点不在于正常运行时，而在于处理变更与故障。"],
            "tags": ["分布式", "数据库"],
        },
    }
    base.update(overrides)
    return base


@pytest_asyncio.fixture
async def test_session_factory(tmp_path: Path):
    db_path = tmp_path / "test_digest.db"
    test_engine = build_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    await init_db(test_engine)
    session_factory = build_session_factory(test_engine)
    try:
        yield session_factory
    finally:
        await test_engine.dispose()


@pytest_asyncio.fixture
async def client(test_session_factory):
    async def _override_get_db():
        async with test_session_factory() as session:
            try:
                yield session
            finally:
                await session.close()

    app.dependency_overrides[get_db] = _override_get_db
    # v0.1 用例专注于核心分享逻辑，给独立的宽松限流器避免多组错密用例相互触发 429
    test_limiter = InMemoryFixedWindowLimiter(max_attempts=100, window_seconds=60)
    app.dependency_overrides[get_unlock_rate_limiter] = lambda: test_limiter
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield ac
    finally:
        app.dependency_overrides.clear()


async def test_studio_home_renders(client: AsyncClient):
    res = await client.get("/")
    assert res.status_code == 200
    assert "text/html" in res.headers["content-type"]
    assert "Digest Share Lite" in res.text


async def test_create_card_and_public_share_flow(client: AsyncClient):
    card_res = await client.post("/api/v1/cards", json=_sample_card_payload())
    assert card_res.status_code == 201
    card = card_res.json()
    assert card["id"] > 0
    assert card["title"] == "《数据密集型应用系统设计》第 5 章摘录"

    share_res = await client.post(f"/api/v1/cards/{card['id']}/shares", json={})
    assert share_res.status_code == 201
    share = share_res.json()
    assert share["card_id"] == card["id"]
    assert share["has_password"] is False
    assert share["expires_at"] is None
    assert share["view_count"] == 0
    assert share["url"].endswith(f"/api/v1/s/{share['token']}")
    assert "password" not in share
    assert "password_hash" not in share

    inspect_res = await client.get(f"/api/v1/shares/{share['token']}")
    assert inspect_res.status_code == 200
    assert inspect_res.json() == {
        "available": True,
        "requires_password": False,
        "reason": None,
        "title": card["title"],
        "source_type": "book",
    }

    page1 = await client.get(f"/api/v1/s/{share['token']}")
    assert page1.status_code == 200
    assert card["title"] in page1.text
    assert "已被查看 1 次" in page1.text

    page2 = await client.get(f"/api/v1/s/{share['token']}")
    assert page2.status_code == 200
    assert "已被查看 2 次" in page2.text


async def test_password_protected_share_unlock_and_errors(client: AsyncClient):
    card = (await client.post("/api/v1/cards", json=_sample_card_payload())).json()
    share_res = await client.post(
        f"/api/v1/cards/{card['id']}/shares",
        json={"password": "secret-123", "expires_in_days": 7},
    )
    assert share_res.status_code == 201
    share = share_res.json()
    token = share["token"]
    assert share["has_password"] is True
    assert share["expires_at"] is not None
    assert "password" not in share
    assert "password_hash" not in share

    inspect = (await client.get(f"/api/v1/shares/{token}")).json()
    assert inspect["available"] is True
    assert inspect["requires_password"] is True

    # 解锁前 HTML 页只能看到标题，不能泄露正文总结
    gate_page = await client.get(f"/api/v1/s/{token}")
    assert gate_page.status_code == 200
    assert "解锁查看" in gate_page.text
    assert card["payload"]["summary"] not in gate_page.text

    # 缺密码 / 空串 / 纯空格 / 错密码 -> 统一 403
    for bad_body in ({}, {"password": ""}, {"password": "   "}, {"password": "wrong-pwd"}):
        bad_res = await client.post(f"/api/v1/shares/{token}/unlock", json=bad_body)
        assert bad_res.status_code == 403

    # 正确密码解锁 -> 200 & 计数递增
    ok1 = await client.post(f"/api/v1/shares/{token}/unlock", json={"password": "secret-123"})
    assert ok1.status_code == 200
    body1 = ok1.json()
    assert body1["view_count"] == 1
    assert body1["card"]["payload"]["summary"] == card["payload"]["summary"]

    ok2 = await client.post(f"/api/v1/shares/{token}/unlock", json={"password": "secret-123"})
    assert ok2.status_code == 200
    assert ok2.json()["view_count"] == 2


async def test_whitespace_password_normalized_and_spaces_preserved(client: AsyncClient):
    card = (await client.post("/api/v1/cards", json=_sample_card_payload())).json()

    # 纯空格视为无密码
    blank_share = (
        await client.post(f"/api/v1/cards/{card['id']}/shares", json={"password": "    "})
    ).json()
    assert blank_share["has_password"] is False

    # 非纯空白密码原样保留前后空格
    spaced_share = (
        await client.post(f"/api/v1/cards/{card['id']}/shares", json={"password": " abcd "})
    ).json()
    assert spaced_share["has_password"] is True
    token = spaced_share["token"]

    assert (await client.post(f"/api/v1/shares/{token}/unlock", json={"password": "abcd"})).status_code == 403
    assert (await client.post(f"/api/v1/shares/{token}/unlock", json={"password": " abcd "})).status_code == 200


async def test_revoke_share_and_anti_enumeration(client: AsyncClient):
    card = (await client.post("/api/v1/cards", json=_sample_card_payload())).json()
    token = (await client.post(f"/api/v1/cards/{card['id']}/shares", json={})).json()["token"]

    del1 = await client.delete(f"/api/v1/shares/{token}")
    assert del1.status_code == 204
    del2 = await client.delete(f"/api/v1/shares/{token}")
    assert del2.status_code == 404

    fake_token = "nonexistent-token-for-anti-enum"
    revoked_inspect = await client.get(f"/api/v1/shares/{token}")
    fake_inspect = await client.get(f"/api/v1/shares/{fake_token}")
    assert revoked_inspect.status_code == 200
    assert revoked_inspect.json() == fake_inspect.json() == {
        "available": False,
        "requires_password": False,
        "reason": "unavailable",
        "title": None,
        "source_type": None,
    }

    revoked_page = await client.get(f"/api/v1/s/{token}")
    fake_page = await client.get(f"/api/v1/s/{fake_token}")
    assert revoked_page.status_code == 404
    assert fake_page.status_code == 404
    assert revoked_page.text == fake_page.text

    assert (await client.post(f"/api/v1/shares/{token}/unlock", json={})).status_code == 404
    assert (await client.post(f"/api/v1/shares/{fake_token}/unlock", json={})).status_code == 404


async def test_expired_share_returns_expired_and_410(client: AsyncClient, test_session_factory):
    card = (await client.post("/api/v1/cards", json=_sample_card_payload())).json()
    share = (
        await client.post(f"/api/v1/cards/{card['id']}/shares", json={"expires_in_days": 1})
    ).json()
    token = share["token"]

    # 直接把 expires_at 改成 5 秒前，模拟过期（同时覆盖 SQLite naive datetime 的 UTC 兜底）
    async with test_session_factory() as session:
        await session.execute(
            update(CardShare)
            .where(CardShare.token == token)
            .values(expires_at=utc_now() - timedelta(seconds=5))
        )
        await session.commit()

    inspect = await client.get(f"/api/v1/shares/{token}")
    assert inspect.status_code == 200
    assert inspect.json()["available"] is False
    assert inspect.json()["reason"] == "expired"

    unlock = await client.post(f"/api/v1/shares/{token}/unlock", json={})
    assert unlock.status_code == 410

    page = await client.get(f"/api/v1/s/{token}")
    assert page.status_code == 410
    assert "已过期" in page.text


async def test_validation_boundaries(client: AsyncClient):
    # 纯空格标题/总结 -> 422
    blank_card = _sample_card_payload(title="   ", payload={"summary": "   "})
    assert (await client.post("/api/v1/cards", json=blank_card)).status_code == 422

    # 超长标题 -> 422
    long_title_card = _sample_card_payload(title="a" * 201)
    assert (await client.post("/api/v1/cards", json=long_title_card)).status_code == 422

    # 非法 source_type / 危险 URL -> 422
    assert (await client.post("/api/v1/cards", json=_sample_card_payload(source_type="video"))).status_code == 422
    assert (
        await client.post("/api/v1/cards", json=_sample_card_payload(source_url="javascript:alert(1)"))
    ).status_code == 422

    # 给不存在的卡片建分享 -> 404
    assert (await client.post("/api/v1/cards/999999/shares", json={})).status_code == 404

    # 分享参数边界
    card_id = (await client.post("/api/v1/cards", json=_sample_card_payload())).json()["id"]
    for invalid_share in (
        {"password": "123"},
        {"password": "a" * 33},
        {"expires_in_days": 0},
        {"expires_in_days": 366},
    ):
        assert (await client.post(f"/api/v1/cards/{card_id}/shares", json=invalid_share)).status_code == 422


async def test_xss_escaped_in_public_share_html(client: AsyncClient):
    xss_card = _sample_card_payload(
        title='<script>alert("t")</script>',
        payload={
            "summary": '<img src=x onerror="alert(1)">',
            "key_points": ["<b>point</b>"],
            "quotes": ['"><script>alert(2)</script>'],
            "tags": ["<svg onload=alert(3)>"],
        },
    )
    card_id = (await client.post("/api/v1/cards", json=xss_card)).json()["id"]
    token = (await client.post(f"/api/v1/cards/{card_id}/shares", json={})).json()["token"]

    page = await client.get(f"/api/v1/s/{token}")
    assert page.status_code == 200
    assert '<script>alert("t")</script>' not in page.text
    assert '<img src=x onerror="alert(1)">' not in page.text
    assert "&lt;script&gt;alert(&quot;t&quot;)&lt;/script&gt;" in page.text
    assert "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;" in page.text


async def test_sqlite_foreign_key_cascade_deletes_shares(client: AsyncClient, test_session_factory):
    card_id = (await client.post("/api/v1/cards", json=_sample_card_payload())).json()["id"]
    token = (await client.post(f"/api/v1/cards/{card_id}/shares", json={})).json()["token"]

    async with test_session_factory() as session:
        card = await session.get(DigestCard, card_id)
        assert card is not None
        await session.delete(card)
        await session.commit()

    async with test_session_factory() as verify_session:
        orphan = (
            await verify_session.execute(select(CardShare).where(CardShare.token == token))
        ).scalar_one_or_none()
        assert orphan is None
