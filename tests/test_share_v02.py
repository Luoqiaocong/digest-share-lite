from datetime import timedelta
from pathlib import Path

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import update

from digest_share_lite.db import build_engine, build_session_factory, get_db, init_db
from digest_share_lite.models import CardShare, utc_now
from digest_share_lite.security import issue_ticket, verify_ticket
from main import app


def _sample_card_payload(**overrides) -> dict:
    base = {
        "title": "《Designing Data-Intensive Applications》笔记",
        "source_type": "book",
        "source_url": "https://dataintensive.net/",
        "payload": {
            "summary": "这是加密卡片的核心私密总结内容。",
            "key_points": ["短效票据避免重复跑 Argon2"],
            "quotes": ["好架构是在约束中做清晰取舍。"],
            "tags": ["安全", "架构"],
        },
    }
    base.update(overrides)
    return base


@pytest_asyncio.fixture
async def test_session_factory(tmp_path: Path):
    db_path = tmp_path / "test_digest_v02.db"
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
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield ac
    finally:
        app.dependency_overrides.clear()


def test_ticket_unit_issue_verify_and_malformed():
    token = "tok_abc123"
    pwd_hash = "$argon2id$v=19$m=65536,t=3,p=4$fakehashvalue"
    secret = "unit-test-secret"

    ticket = issue_ticket(token, pwd_hash, secret, ttl_seconds=60)
    assert verify_ticket(ticket, token, pwd_hash, secret) is True

    # 过期 / 错密钥 / 跨 token / 改密码后密码哈希变化
    expired = issue_ticket(token, pwd_hash, secret, ttl_seconds=-1)
    assert verify_ticket(expired, token, pwd_hash, secret) is False
    assert verify_ticket(ticket, token, pwd_hash, "wrong-secret") is False
    assert verify_ticket(ticket, "other-token", pwd_hash, secret) is False
    assert verify_ticket(ticket, token, pwd_hash + "changed", secret) is False

    # 篡改时间戳或签名
    exp_str, sig = ticket.split(".")
    assert verify_ticket(f"{int(exp_str) + 9999}.{sig}", token, pwd_hash, secret) is False
    assert verify_ticket(f"{exp_str}.{'0' * len(sig)}", token, pwd_hash, secret) is False

    # 各类畸形输入绝不抛异常
    for bad in (None, "", "no-dot", "a.b.c", "notanumber.deadbeef", ".deadbeef"):
        assert verify_ticket(bad, token, pwd_hash, secret) is False


async def test_unlock_sets_cookie_and_refresh_skips_password_without_bumping_views(
    client: AsyncClient,
):
    card = (await client.post("/api/v1/cards", json=_sample_card_payload())).json()
    token = (
        await client.post(
            f"/api/v1/cards/{card['id']}/shares",
            json={"password": "secret-123"},
        )
    ).json()["token"]

    # 解锁前：展示解锁门禁，不泄密
    before = await client.get(f"/api/v1/s/{token}")
    assert before.status_code == 200
    assert "解锁查看" in before.text
    assert card["payload"]["summary"] not in before.text

    # 输对密码解锁：种下作用域精准的 HttpOnly Cookie，view_count = 1
    unlock_res = await client.post(
        f"/api/v1/shares/{token}/unlock",
        json={"password": "secret-123"},
    )
    assert unlock_res.status_code == 200
    assert unlock_res.json()["view_count"] == 1

    set_cookie = unlock_res.headers.get("set-cookie", "")
    assert "digest_unlock=" in set_cookie
    assert "httponly" in set_cookie.lower()
    assert "samesite=lax" in set_cookie.lower()
    assert f"Path=/api/v1/s/{token}" in set_cookie

    # 连续刷新两次：直接出卡片，不弹密码框，且 view_count 保持 1 次不注水
    for _ in range(2):
        refreshed = await client.get(f"/api/v1/s/{token}")
        assert refreshed.status_code == 200
        assert card["payload"]["summary"] in refreshed.text
        assert "解锁查看" not in refreshed.text
        assert "已被查看 1 次" in refreshed.text


async def test_public_share_does_not_set_unlock_cookie(client: AsyncClient):
    card = (await client.post("/api/v1/cards", json=_sample_card_payload())).json()
    token = (await client.post(f"/api/v1/cards/{card['id']}/shares", json={})).json()["token"]

    res = await client.post(f"/api/v1/shares/{token}/unlock", json={})
    assert res.status_code == 200
    assert "digest_unlock=" not in res.headers.get("set-cookie", "")


async def test_malformed_or_tampered_cookie_falls_back_and_deletes_cookie(
    client: AsyncClient,
):
    card = (await client.post("/api/v1/cards", json=_sample_card_payload())).json()
    token = (
        await client.post(
            f"/api/v1/cards/{card['id']}/shares",
            json={"password": "secret-123"},
        )
    ).json()["token"]

    for bad_cookie in ("not-a-ticket", "a.b.c", "abc.def", "9999999999.deadbeef"):
        res = await client.get(
            f"/api/v1/s/{token}",
            headers={"Cookie": f"digest_unlock={bad_cookie}"},
        )
        assert res.status_code == 200
        assert "解锁查看" in res.text
        assert card["payload"]["summary"] not in res.text
        set_cookie = res.headers.get("set-cookie", "")
        assert "digest_unlock=" in set_cookie
        assert "max-age=0" in set_cookie.lower()
        assert f"Path=/api/v1/s/{token}" in set_cookie


async def test_ticket_cannot_cross_tokens(client: AsyncClient):
    card = (await client.post("/api/v1/cards", json=_sample_card_payload())).json()
    token_a = (
        await client.post(
            f"/api/v1/cards/{card['id']}/shares",
            json={"password": "same-password"},
        )
    ).json()["token"]
    token_b = (
        await client.post(
            f"/api/v1/cards/{card['id']}/shares",
            json={"password": "same-password"},
        )
    ).json()["token"]

    unlock_a = await client.post(
        f"/api/v1/shares/{token_a}/unlock",
        json={"password": "same-password"},
    )
    assert unlock_a.status_code == 200
    ticket_a = unlock_a.cookies.get("digest_unlock")
    assert ticket_a

    # 把 A 的票硬塞给同密码的 B -> 必须拦截！
    res_b = await client.get(
        f"/api/v1/s/{token_b}",
        headers={"Cookie": f"digest_unlock={ticket_a}"},
    )
    assert res_b.status_code == 200
    assert "解锁查看" in res_b.text
    assert card["payload"]["summary"] not in res_b.text


async def test_revoked_or_expired_share_blocks_even_with_valid_ticket(
    client: AsyncClient,
    test_session_factory,
):
    card = (await client.post("/api/v1/cards", json=_sample_card_payload())).json()

    # 1. 撤销后，手里有合法票据也必须立刻 404
    token_revoked = (
        await client.post(
            f"/api/v1/cards/{card['id']}/shares",
            json={"password": "secret-123"},
        )
    ).json()["token"]
    assert (
        await client.post(
            f"/api/v1/shares/{token_revoked}/unlock",
            json={"password": "secret-123"},
        )
    ).status_code == 200
    assert card["payload"]["summary"] in (await client.get(f"/api/v1/s/{token_revoked}")).text

    assert (await client.delete(f"/api/v1/shares/{token_revoked}")).status_code == 204
    after_revoke = await client.get(f"/api/v1/s/{token_revoked}")
    assert after_revoke.status_code == 404
    assert card["payload"]["summary"] not in after_revoke.text
    assert "max-age=0" in after_revoke.headers.get("set-cookie", "").lower()

    # 2. 过期后，手里有合法票据也必须立刻 410
    token_expired = (
        await client.post(
            f"/api/v1/cards/{card['id']}/shares",
            json={"password": "secret-123", "expires_in_days": 1},
        )
    ).json()["token"]
    assert (
        await client.post(
            f"/api/v1/shares/{token_expired}/unlock",
            json={"password": "secret-123"},
        )
    ).status_code == 200
    assert card["payload"]["summary"] in (await client.get(f"/api/v1/s/{token_expired}")).text

    async with test_session_factory() as session:
        await session.execute(
            update(CardShare)
            .where(CardShare.token == token_expired)
            .values(expires_at=utc_now() - timedelta(seconds=5))
        )
        await session.commit()

    after_expire = await client.get(f"/api/v1/s/{token_expired}")
    assert after_expire.status_code == 410
    assert "已过期" in after_expire.text
    assert card["payload"]["summary"] not in after_expire.text
    assert "max-age=0" in after_expire.headers.get("set-cookie", "").lower()
