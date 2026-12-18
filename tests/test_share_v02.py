import asyncio
from datetime import timedelta
from pathlib import Path

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update

from digest_share_lite.db import build_engine, build_session_factory, get_db, init_db
from digest_share_lite.models import CardShare, utc_now
from digest_share_lite.rate_limit import (
    InMemoryFixedWindowLimiter,
    RedisFixedWindowLimiter,
    get_unlock_rate_limiter,
)
from digest_share_lite.security import issue_unlock_ticket, verify_unlock_ticket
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
    # 默认注入独立宽松限流器，避免 Stage 1/2 并发用例被全局限流污染；Stage 3 专测单独覆盖
    default_limiter = InMemoryFixedWindowLimiter(max_attempts=100, window_seconds=60)
    app.dependency_overrides[get_unlock_rate_limiter] = lambda: default_limiter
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

    ticket = issue_unlock_ticket(token, pwd_hash, secret, ttl_seconds=60)
    assert verify_unlock_ticket(ticket, token, pwd_hash, secret) is True

    # 过期 / 错密钥 / 跨 token / 改密码后密码哈希变化
    expired = issue_unlock_ticket(token, pwd_hash, secret, ttl_seconds=-1)
    assert verify_unlock_ticket(expired, token, pwd_hash, secret) is False
    assert verify_unlock_ticket(ticket, token, pwd_hash, "wrong-secret") is False
    assert verify_unlock_ticket(ticket, "other-token", pwd_hash, secret) is False
    assert verify_unlock_ticket(ticket, token, pwd_hash + "changed", secret) is False

    # 篡改时间戳或签名
    exp_str, sig = ticket.split(".")
    assert verify_unlock_ticket(f"{int(exp_str) + 9999}.{sig}", token, pwd_hash, secret) is False
    assert verify_unlock_ticket(f"{exp_str}.{'0' * len(sig)}", token, pwd_hash, secret) is False

    # 各类畸形输入绝不抛异常
    for bad in (None, "", "no-dot", "a.b.c", "notanumber.deadbeef", ".deadbeef"):
        assert verify_unlock_ticket(bad, token, pwd_hash, secret) is False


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


# -----------------------------------------------------------------------------
# Stage 2: 阅后即焚 / 最大查看次数 max_views 与高并发防超卖测试
# -----------------------------------------------------------------------------


async def test_max_views_burn_after_reading_public_and_encrypted(client: AsyncClient):
    card = (await client.post("/api/v1/cards", json=_sample_card_payload())).json()

    # 1. 免密阅后即焚（max_views=1）
    pub_share = (
        await client.post(
            f"/api/v1/cards/{card['id']}/shares",
            json={"max_views": 1},
        )
    ).json()
    assert pub_share["max_views"] == 1
    pub_token = pub_share["token"]

    first_open = await client.get(f"/api/v1/s/{pub_token}")
    assert first_open.status_code == 200
    assert card["payload"]["summary"] in first_open.text
    assert "已被查看 1 次" in first_open.text

    # 第二次打开、预检、解锁接口均应提示已耗尽
    second_open = await client.get(f"/api/v1/s/{pub_token}")
    assert second_open.status_code == 410
    assert "已达最大查看次数" in second_open.text
    assert card["payload"]["summary"] not in second_open.text

    inspect = (await client.get(f"/api/v1/shares/{pub_token}")).json()
    assert inspect["available"] is False
    assert inspect["reason"] == "exhausted"

    assert (await client.post(f"/api/v1/shares/{pub_token}/unlock", json={})).status_code == 410

    # 2. 加密阅后即焚（max_views=1）：解锁成功 1 次且不种免密刷新 Cookie
    enc_share = (
        await client.post(
            f"/api/v1/cards/{card['id']}/shares",
            json={"password": "burn-123", "max_views": 1},
        )
    ).json()
    enc_token = enc_share["token"]

    unlock1 = await client.post(
        f"/api/v1/shares/{enc_token}/unlock",
        json={"password": "burn-123"},
    )
    assert unlock1.status_code == 200
    assert unlock1.json()["view_count"] == 1
    assert "digest_unlock=" not in unlock1.headers.get("set-cookie", "")

    # 刷新页面和二次解锁均立刻 410
    refresh = await client.get(f"/api/v1/s/{enc_token}")
    assert refresh.status_code == 410
    assert "已达最大查看次数" in refresh.text
    assert (
        await client.post(
            f"/api/v1/shares/{enc_token}/unlock",
            json={"password": "burn-123"},
        )
    ).status_code == 410


async def test_max_views_validation_boundaries(client: AsyncClient):
    card_id = (await client.post("/api/v1/cards", json=_sample_card_payload())).json()["id"]
    assert (await client.post(f"/api/v1/cards/{card_id}/shares", json={"max_views": 0})).status_code == 422
    assert (await client.post(f"/api/v1/cards/{card_id}/shares", json={"max_views": 1001})).status_code == 422
    ok = await client.post(f"/api/v1/cards/{card_id}/shares", json={"max_views": 1000})
    assert ok.status_code == 201
    assert ok.json()["max_views"] == 1000


async def test_concurrent_max_views_burn_after_reading_no_oversell(
    client: AsyncClient,
    test_session_factory,
):
    card_id = (await client.post("/api/v1/cards", json=_sample_card_payload())).json()["id"]
    token = (
        await client.post(
            f"/api/v1/cards/{card_id}/shares",
            json={"max_views": 1},
        )
    ).json()["token"]

    # 10 个协程同时抢 1 个名额：只能恰好 1 个成功，其余 9 个优雅返回 410 HTML 页面
    responses = await asyncio.gather(
        *[client.get(f"/api/v1/s/{token}") for _ in range(10)]
    )
    statuses = [r.status_code for r in responses]
    assert statuses.count(200) == 1
    assert statuses.count(410) == 9
    for r in responses:
        if r.status_code == 410:
            assert "text/html" in r.headers["content-type"]
            assert "已达最大查看次数" in r.text

    async with test_session_factory() as session:
        share = (
            await session.execute(select(CardShare).where(CardShare.token == token))
        ).scalar_one()
        assert share.view_count == 1


async def test_concurrent_max_views_quota_three_on_encrypted_unlock(
    client: AsyncClient,
    test_session_factory,
):
    card_id = (await client.post("/api/v1/cards", json=_sample_card_payload())).json()["id"]
    token = (
        await client.post(
            f"/api/v1/cards/{card_id}/shares",
            json={"password": "race-123", "max_views": 3},
        )
    ).json()["token"]

    # 10 个并发同时带着正确密码抢 3 个名额（同时检验 Argon2 线程池并发 + 条件原子 SQL）
    responses = await asyncio.gather(
        *[
            client.post(f"/api/v1/shares/{token}/unlock", json={"password": "race-123"})
            for _ in range(10)
        ]
    )
    ok_res = [r for r in responses if r.status_code == 200]
    gone_res = [r for r in responses if r.status_code == 410]
    assert len(ok_res) == 3
    assert len(gone_res) == 7
    assert sorted(r.json()["view_count"] for r in ok_res) == [1, 2, 3]

    async with test_session_factory() as session:
        share = (
            await session.execute(select(CardShare).where(CardShare.token == token))
        ).scalar_one()
        assert share.view_count == 3


# -----------------------------------------------------------------------------
# Stage 3: 解锁防爆破固定窗口限流（内存版 + Redis Lua 原子版 + 降级回退）
# -----------------------------------------------------------------------------


async def test_rate_limit_memory_unit_window_reset_and_cleanup():
    fake_now = [100.0]
    limiter = InMemoryFixedWindowLimiter(
        max_attempts=3,
        window_seconds=60,
        clock=lambda: fake_now[0],
    )

    for _ in range(3):
        res = await limiter.check("unlock:tok1:1.2.3.4")
        assert res.allowed is True

    # 第 4 次被拦，且 retry_after 精确反映剩余秒数
    fake_now[0] = 112.2
    blocked = await limiter.check("unlock:tok1:1.2.3.4")
    assert blocked.allowed is False
    assert blocked.retry_after == 48  # ceil(160 - 112.2) = 48

    # 拨快时钟超过 60 秒后窗口重置，重新放行
    fake_now[0] = 160.0
    recovered = await limiter.check("unlock:tok1:1.2.3.4")
    assert recovered.allowed is True

    # 写入 >1024 条过期 key，确认 _cleanup_expired 安全清理且不抛 RuntimeError
    for i in range(1030):
        await limiter.check(f"unlock:spam-{i}:1.2.3.4")
    fake_now[0] += 61.0
    assert (await limiter.check("unlock:fresh:1.2.3.4")).allowed is True
    assert len(limiter._windows) == 1


async def test_rate_limit_redis_lua_unit_and_fallback():
    class FakeRedis:
        def __init__(self, *, fail: bool = False, fixed_ttl: int | None = None):
            self.fail = fail
            self.fixed_ttl = fixed_ttl
            self.counts: dict[str, int] = {}
            self.last_call: tuple | None = None

        async def eval(self, script: str, numkeys: int, key: str, window: int):
            if self.fail:
                raise ConnectionError("Redis unreachable")
            assert numkeys == 1
            assert "INCR" in script and "EXPIRE" in script and "TTL" in script
            self.last_call = (numkeys, key, window)
            self.counts[key] = self.counts.get(key, 0) + 1
            ttl = self.fixed_ttl if self.fixed_ttl is not None else 42
            return [self.counts[key], ttl]

    # 1. 正常 Redis Lua 限流：前 2 次放行，第 3 次拦截并返回剩余 TTL
    fake_redis = FakeRedis()
    limiter = RedisFixedWindowLimiter(fake_redis, max_attempts=2, window_seconds=60)
    assert (await limiter.check("unlock:t1:ip1")).allowed is True
    assert (await limiter.check("unlock:t1:ip1")).allowed is True
    blocked = await limiter.check("unlock:t1:ip1")
    assert blocked.allowed is False
    assert blocked.retry_after == 42

    # 2. Redis TTL 返回非正数（-1 / -2 / 0）时安全兜底为 window_seconds
    weird_ttl_limiter = RedisFixedWindowLimiter(
        FakeRedis(fixed_ttl=-1),
        max_attempts=0,
        window_seconds=60,
    )
    res_weird = await weird_ttl_limiter.check("unlock:t2:ip1")
    assert res_weird.allowed is False
    assert res_weird.retry_after == 60

    # 3. Redis 故障时优雅降级到内存备胎（fallback）
    fallback_mem = InMemoryFixedWindowLimiter(max_attempts=1, window_seconds=60)
    degraded_limiter = RedisFixedWindowLimiter(
        FakeRedis(fail=True),
        max_attempts=1,
        window_seconds=60,
        fallback=fallback_mem,
    )
    assert (await degraded_limiter.check("unlock:t3:ip1")).allowed is True
    assert (await degraded_limiter.check("unlock:t3:ip1")).allowed is False

    # 4. Redis 故障且无备胎时 fail-open 放行，绝不拖垮主接口
    fail_open_limiter = RedisFixedWindowLimiter(
        FakeRedis(fail=True),
        max_attempts=1,
        window_seconds=60,
        fallback=None,
    )
    assert (await fail_open_limiter.check("unlock:t4:ip1")).allowed is True


async def test_unlock_endpoint_rate_limited_429_with_retry_after_and_window_reset(
    client: AsyncClient,
):
    fake_now = [200.0]
    strict_limiter = InMemoryFixedWindowLimiter(
        max_attempts=3,
        window_seconds=60,
        clock=lambda: fake_now[0],
    )
    app.dependency_overrides[get_unlock_rate_limiter] = lambda: strict_limiter

    card_id = (await client.post("/api/v1/cards", json=_sample_card_payload())).json()["id"]
    token = (
        await client.post(
            f"/api/v1/cards/{card_id}/shares",
            json={"password": "right-pwd"},
        )
    ).json()["token"]

    # 连续输错 3 次 -> 403
    for _ in range(3):
        res = await client.post(
            f"/api/v1/shares/{token}/unlock",
            json={"password": "wrong-pwd"},
        )
        assert res.status_code == 403

    # 第 4 次即使输对真密码，也直接被限流挡在 Argon2 门外 -> 429 + Retry-After
    fake_now[0] = 215.0
    limited = await client.post(
        f"/api/v1/shares/{token}/unlock",
        json={"password": "right-pwd"},
    )
    assert limited.status_code == 429
    assert limited.headers.get("retry-after") == "45"

    # 窗口过期后恢复正常，真密码解锁成功 200
    fake_now[0] = 261.0
    ok = await client.post(
        f"/api/v1/shares/{token}/unlock",
        json={"password": "right-pwd"},
    )
    assert ok.status_code == 200
    assert ok.json()["view_count"] == 1


async def test_unlock_rate_limit_isolated_per_token(client: AsyncClient):
    strict_limiter = InMemoryFixedWindowLimiter(max_attempts=2, window_seconds=60)
    app.dependency_overrides[get_unlock_rate_limiter] = lambda: strict_limiter

    card_id = (await client.post("/api/v1/cards", json=_sample_card_payload())).json()["id"]
    token_a = (
        await client.post(
            f"/api/v1/cards/{card_id}/shares",
            json={"password": "pwd-aaaa"},
        )
    ).json()["token"]
    token_b = (
        await client.post(
            f"/api/v1/cards/{card_id}/shares",
            json={"password": "pwd-bbbb"},
        )
    ).json()["token"]

    # 把 token_a 打到触发 429
    for _ in range(2):
        assert (
            await client.post(f"/api/v1/shares/{token_a}/unlock", json={"password": "bad"})
        ).status_code == 403
    assert (
        await client.post(f"/api/v1/shares/{token_a}/unlock", json={"password": "pwd-aaaa"})
    ).status_code == 429

    # 同一 IP 访问另一条 token_b 丝毫不受影响！
    res_b = await client.post(
        f"/api/v1/shares/{token_b}/unlock",
        json={"password": "pwd-bbbb"},
    )
    assert res_b.status_code == 200
