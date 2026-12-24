import json
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from digest_share_lite.config import settings
from digest_share_lite.extractor import (
    DigestCardExtractor,
    get_card_extractor,
    parse_json_object,
)
from main import app


class FakeLLMClient:
    """零外网、零 Token 成本的离线假模型，支持精准编排主通道与回退自纠行为。"""

    def __init__(
        self,
        *,
        tool_result: dict[str, Any] | Exception | None = None,
        text_responses: list[str | Exception] | None = None,
    ) -> None:
        self._tool_result = tool_result
        self._text_responses = list(text_responses or [])
        self.tool_calls: list[dict[str, Any]] = []
        self.text_calls: list[list[dict[str, str]]] = []

    async def complete_with_tool(
        self,
        messages: list[dict[str, str]],
        tool_name: str,
        tool_description: str,
        parameters_schema: dict[str, Any],
    ) -> dict[str, Any]:
        self.tool_calls.append(
            {
                "messages": list(messages),
                "tool_name": tool_name,
                "parameters_schema": parameters_schema,
            }
        )
        if isinstance(self._tool_result, Exception):
            raise self._tool_result
        if self._tool_result is None:
            raise RuntimeError("tool_call not configured")
        return self._tool_result

    async def complete_text(self, messages: list[dict[str, str]]) -> str:
        # 深拷贝一份当前对话上下文，方便测试断言报错回灌消息是否确实拼进去了
        self.text_calls.append([dict(m) for m in messages])
        if not self._text_responses:
            raise RuntimeError("no more fake text responses")
        item = self._text_responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield ac
    finally:
        app.dependency_overrides.clear()


def test_parse_json_object_handles_fences_and_surrounding_text():
    assert parse_json_object('{"title": "A"}') == {"title": "A"}
    assert parse_json_object('```json\n{"title": "B"}\n```') == {"title": "B"}
    assert parse_json_object('好的，结果如下：{"title": "C"} 以上供参考') == {"title": "C"}

    with pytest.raises(ValueError):
        parse_json_object("这里根本没有 JSON")
    with pytest.raises(ValueError):
        parse_json_object("[1, 2, 3]")


async def test_extract_tool_call_primary_path_succeeds(client: AsyncClient):
    fake_llm = FakeLLMClient(
        tool_result={
            "title": "《代码整洁之道》核心提炼",
            "source_type": "book",
            "source_url": None,
            "payload": {
                "summary": "清晰命名与短小函数是降低长期维护成本的第一杠杆。",
                "key_points": ["函数只做一件事", "命名应直接表达业务意图"],
                "quotes": ["代码是写给人看的，只是顺便能在机器上运行。"],
                "tags": ["代码质量", "重构"],
            },
        }
    )
    app.dependency_overrides[get_card_extractor] = lambda: DigestCardExtractor(fake_llm)

    res = await client.post(
        "/api/v1/cards/extract",
        json={"raw_text": "今天重读了代码整洁之道，核心感受是函数要短小、命名要直白。"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["strategy"] == "tool_call"
    assert body["attempts"] == 1
    assert body["warnings"] == []
    assert body["card"]["title"] == "《代码整洁之道》核心提炼"
    assert body["card"]["source_type"] == "book"
    assert len(fake_llm.tool_calls) == 1
    assert len(fake_llm.text_calls) == 0


async def test_extract_falls_back_to_prompt_when_tool_call_unsupported(client: AsyncClient):
    fenced_json = (
        "以下是提炼结果：\n"
        "```json\n"
        + json.dumps(
            {
                "title": "异步并发避坑笔记",
                "source_type": "article",
                "source_url": None,
                "payload": {
                    "summary": "耗时同步函数必须卸载到线程池，避免阻塞事件循环。",
                    "key_points": ["C 扩展如 argon2-cffi 会释放 GIL"],
                    "quotes": [],
                    "tags": ["Python", "FastAPI"],
                },
            },
            ensure_ascii=False,
        )
        + "\n```"
    )
    fake_llm = FakeLLMClient(
        tool_result=RuntimeError("400 Thinking mode does not support tool_choice"),
        text_responses=[fenced_json],
    )
    app.dependency_overrides[get_card_extractor] = lambda: DigestCardExtractor(fake_llm)

    res = await client.post(
        "/api/v1/cards/extract",
        json={"raw_text": "在 FastAPI 里同步调用 Argon2 会卡死事件循环，要用 anyio.to_thread。"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["strategy"] == "prompt_fallback"
    assert body["attempts"] == 1
    assert body["card"]["title"] == "异步并发避坑笔记"
    assert len(fake_llm.tool_calls) == 1
    assert len(fake_llm.text_calls) == 1


async def test_extract_prompt_fallback_self_corrects_with_pydantic_feedback(client: AsyncClient):
    # 第 1 次回退输出故意犯 2 个错：非法 source_type="video" + 缺 summary
    bad_first_output = json.dumps(
        {
            "title": "Redis 限流笔记",
            "source_type": "video",
            "payload": {"key_points": ["用 Lua 保证原子性"]},
        },
        ensure_ascii=False,
    )
    # 第 2 次收到 Pydantic 报错回灌后自纠成功
    fixed_second_output = json.dumps(
        {
            "title": "Redis 限流笔记",
            "source_type": "note",
            "source_url": None,
            "payload": {
                "summary": "用 Redis Lua 将 INCR 与首次 EXPIRE 合并为原子操作。",
                "key_points": ["用 Lua 保证原子性", "无备胎时 fail-open"],
                "quotes": [],
                "tags": ["Redis", "限流"],
            },
        },
        ensure_ascii=False,
    )
    fake_llm = FakeLLMClient(
        tool_result=RuntimeError("tool_call unsupported"),
        text_responses=[bad_first_output, fixed_second_output],
    )
    app.dependency_overrides[get_card_extractor] = lambda: DigestCardExtractor(
        fake_llm,
        max_retries=2,
    )

    res = await client.post(
        "/api/v1/cards/extract",
        json={"raw_text": "Redis 限流不能分两次发 INCR 和 EXPIRE，必须用 Lua 脚本保证原子性。"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["strategy"] == "prompt_fallback"
    assert body["attempts"] == 2
    assert body["card"]["source_type"] == "note"

    # 验证第 2 次调用确实把第 1 次的错输出和 Pydantic 校验报错回灌给了模型
    assert len(fake_llm.text_calls) == 2
    second_call_messages = fake_llm.text_calls[1]
    assert second_call_messages[-2]["role"] == "assistant"
    assert second_call_messages[-1]["role"] == "user"
    assert "Schema 校验" in second_call_messages[-1]["content"]


async def test_extract_anti_fabrication_guard_for_urls(client: AsyncClient):
    # 1. 模型凭空捏造了一个原文里根本没出现的链接 -> 必须自动剥离并记录 warning
    fake_hallucinating_llm = FakeLLMClient(
        tool_result={
            "title": "防编造测试",
            "source_type": "article",
            "source_url": "https://hallucinated.example.com/fake-post",
            "payload": {
                "summary": "测试防编造护栏能否拦截模型幻觉链接。",
                "key_points": ["原文里没有任何 URL"],
                "quotes": [],
                "tags": ["AI安全"],
            },
        }
    )
    app.dependency_overrides[get_card_extractor] = lambda: DigestCardExtractor(
        fake_hallucinating_llm
    )

    res1 = await client.post(
        "/api/v1/cards/extract",
        json={"raw_text": "这是一段纯读书感想，里面根本没有贴任何网页链接。"},
    )
    assert res1.status_code == 200
    data1 = res1.json()
    assert data1["card"]["source_url"] is None
    assert len(data1["warnings"]) == 1
    assert "source_url" in data1["warnings"][0]

    # 2. 原文里真实出现了该链接 -> 完整保留且无 warning
    fake_grounded_llm = FakeLLMClient(
        tool_result={
            "title": "DDIA 官网笔记",
            "source_type": "book",
            "source_url": "https://dataintensive.net/",
            "payload": {
                "summary": "分布式系统核心在于权衡一致性与可用性。",
                "key_points": ["复制与分区"],
                "quotes": [],
                "tags": ["分布式"],
            },
        }
    )
    app.dependency_overrides[get_card_extractor] = lambda: DigestCardExtractor(fake_grounded_llm)

    res2 = await client.post(
        "/api/v1/cards/extract",
        json={"raw_text": "今天看了 https://dataintensive.net/ 上的分布式章节，收获很大。"},
    )
    assert res2.status_code == 200
    data2 = res2.json()
    assert data2["card"]["source_url"] == "https://dataintensive.net/"
    assert data2["warnings"] == []


async def test_extract_endpoint_returns_502_after_all_retries_fail(client: AsyncClient):
    fake_broken_llm = FakeLLMClient(
        tool_result=RuntimeError("tool call failed"),
        text_responses=["完全不是JSON", "还是不是JSON"],
    )
    app.dependency_overrides[get_card_extractor] = lambda: DigestCardExtractor(
        fake_broken_llm,
        max_retries=2,
    )

    res = await client.post(
        "/api/v1/cards/extract",
        json={"raw_text": "这是一段足够长的测试原始笔记，用来验证全部重试失败时返回 502。"},
    )
    assert res.status_code == 502
    assert "抽取失败" in res.json()["detail"]


async def test_extract_endpoint_returns_503_without_api_key_and_422_on_short_text(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(settings, "LLM_API_KEY", None)

    # 短文本 / 纯空格 -> 422（先触发参数校验）
    assert (await client.post("/api/v1/cards/extract", json={"raw_text": "太短了"})).status_code == 422
    assert (await client.post("/api/v1/cards/extract", json={"raw_text": "             "})).status_code == 422

    # 合法文本但未配 API Key -> 503 友好提示
    res = await client.post(
        "/api/v1/cards/extract",
        json={"raw_text": "这是一段超过十个字的合法读书笔记，但本地还没填 DeepSeek Key。"},
    )
    assert res.status_code == 503
    assert "LLM_API_KEY" in res.json()["detail"]
