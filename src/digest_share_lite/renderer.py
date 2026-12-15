"""零前端依赖的分享页服务端 HTML 渲染器。

提供三个页面：
- render_unavailable_page : 链接不存在 / 已撤销 / 已过期
- render_unlock_page      : 密码解锁页（POST Body 提交密码，成功后原地安全渲染卡片）
- render_card_page        : 无密码时直接渲染完整的知识卡片页
"""
from __future__ import annotations

import html
import json
from typing import Any

_SOURCE_LABELS: dict[str, tuple[str, str]] = {
    "book": ("📚", "书籍笔记"),
    "podcast": ("🎙️", "播客摘录"),
    "article": ("📰", "文章精读"),
    "note": ("📝", "灵感笔记"),
}

_BASE_STYLE = """
:root {
  --bg: #f6f3ee;
  --paper: #fffdf9;
  --ink: #1f2328;
  --muted: #656d76;
  --accent: #2f5d50;
  --accent-soft: #e7f0ec;
  --quote-bg: #faf6ee;
  --border: #e7e1d6;
  --danger: #b42318;
  --danger-bg: #fef3f2;
  --shadow: 0 18px 42px rgba(31, 35, 40, 0.08);
}
* { box-sizing: border-box; }
body {
  margin: 0;
  min-height: 100vh;
  padding: 36px 16px 56px;
  background: radial-gradient(circle at top right, #ebe5d8 0%, var(--bg) 52%);
  color: var(--ink);
  font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif;
  line-height: 1.72;
}
.shell {
  max-width: 720px;
  margin: 0 auto;
}
.card {
  background: var(--paper);
  border: 1px solid var(--border);
  border-radius: 20px;
  padding: 34px 36px;
  box-shadow: var(--shadow);
}
.badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 12px;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 13px;
  font-weight: 600;
}
h1 {
  margin: 14px 0 8px;
  font-size: clamp(22px, 3.2vw, 30px);
  line-height: 1.3;
  letter-spacing: -0.02em;
}
.source-link {
  display: inline-block;
  margin-bottom: 18px;
  color: var(--accent);
  font-size: 13px;
  text-decoration: none;
  word-break: break-all;
}
.source-link:hover { text-decoration: underline; }
.summary {
  margin: 18px 0 26px;
  padding: 16px 20px;
  border-radius: 14px;
  background: var(--accent-soft);
  border-left: 4px solid var(--accent);
  font-size: 15px;
  font-weight: 500;
}
.section { margin-top: 26px; }
.section-title {
  margin: 0 0 12px;
  font-size: 13px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--muted);
}
.points {
  margin: 0;
  padding-left: 20px;
}
.points li {
  margin-bottom: 8px;
}
.quote {
  margin: 0 0 12px;
  padding: 14px 18px;
  border-radius: 12px;
  background: var(--quote-bg);
  border-left: 3px solid #c5a876;
  color: #3a352c;
  font-style: italic;
}
.tags {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 24px;
}
.tag {
  padding: 3px 11px;
  border-radius: 999px;
  border: 1px solid var(--border);
  font-size: 12px;
  color: var(--muted);
  background: #fff;
}
.foot {
  margin-top: 28px;
  padding-top: 16px;
  border-top: 1px dashed var(--border);
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 12px;
  color: var(--muted);
}
.center-box {
  max-width: 460px;
  margin: 56px auto 0;
  text-align: center;
}
.lock-icon {
  font-size: 40px;
  margin-bottom: 8px;
}
.muted {
  color: var(--muted);
  font-size: 14px;
  margin: 8px 0 22px;
}
.unlock-form {
  display: flex;
  gap: 10px;
  margin-top: 18px;
}
.unlock-input {
  flex: 1;
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid var(--border);
  font-size: 15px;
  outline: none;
  background: #fff;
}
.unlock-input:focus {
  border-color: var(--accent);
  box-shadow: 0 0 0 3px rgba(47, 93, 80, 0.14);
}
.unlock-btn {
  padding: 12px 20px;
  border: none;
  border-radius: 10px;
  background: var(--accent);
  color: #fff;
  font-size: 15px;
  font-weight: 600;
  cursor: pointer;
}
.unlock-btn:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
.err {
  margin-top: 12px;
  padding: 10px 14px;
  border-radius: 10px;
  background: var(--danger-bg);
  color: var(--danger);
  font-size: 13px;
  text-align: left;
  display: none;
}
.err.show { display: block; }
@media (max-width: 600px) {
  .card { padding: 24px 20px; border-radius: 16px; }
  .unlock-form { flex-direction: column; }
}
"""


def _esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def _safe_http_url(raw: object) -> str | None:
    if not raw:
        return None
    text = str(raw).strip()
    if text.startswith(("http://", "https://")):
        return text
    return None


def _source_badge(source_type: str | None) -> str:
    icon, label = _SOURCE_LABELS.get(source_type or "", ("✨", "知识卡片"))
    return f'<span class="badge">{icon} {_esc(label)}</span>'


def _wrap_html(page_title: str, body: str) -> str:
    return (
        "<!DOCTYPE html>\n"
        '<html lang="zh-CN">\n<head>\n'
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"  <title>{_esc(page_title)} · Digest Share</title>\n"
        f"  <style>{_BASE_STYLE}</style>\n"
        "</head>\n<body>\n"
        f'  <main class="shell">{body}</main>\n'
        "</body>\n</html>"
    )


def _extract_card_fields(card: Any) -> dict[str, Any]:
    """同时兼容 DigestCard ORM 对象、Pydantic 模型与 dict。"""
    if hasattr(card, "model_dump"):
        return card.model_dump(mode="json")
    if isinstance(card, dict):
        return card
    return {
        "title": getattr(card, "title", ""),
        "source_type": getattr(card, "source_type", "note"),
        "source_url": getattr(card, "source_url", None),
        "payload": getattr(card, "payload", {}) or {},
    }


def render_unavailable_page(reason: str | None = None) -> str:
    if reason == "expired":
        heading = "这条分享链接已过期"
        desc = "分享者设置了访问有效期，当前已超过可查看时间。"
        icon = "⏳"
    else:
        heading = "分享链接不存在或已撤销"
        desc = "请确认链接是否完整，或联系分享者重新生成一条链接。"
        icon = "🔒"

    body = (
        '<section class="card center-box">'
        f'  <div class="lock-icon">{icon}</div>'
        f"  <h1>{_esc(heading)}</h1>"
        f'  <p class="muted">{_esc(desc)}</p>'
        "</section>"
    )
    return _wrap_html(heading, body)


def render_card_page(card: Any, view_count: int) -> str:
    data = _extract_card_fields(card)
    title = data.get("title") or "未命名知识卡片"
    source_type = data.get("source_type")
    source_url = _safe_http_url(data.get("source_url"))
    payload = data.get("payload") or {}

    summary = payload.get("summary") or ""
    key_points = payload.get("key_points") or []
    quotes = payload.get("quotes") or []
    tags = payload.get("tags") or []

    parts: list[str] = [
        '<article class="card">',
        f"  {_source_badge(source_type)}",
        f"  <h1>{_esc(title)}</h1>",
    ]
    if source_url:
        parts.append(
            f'  <a class="source-link" href="{_esc(source_url)}" '
            f'target="_blank" rel="noopener noreferrer">↗ 原文出处：{_esc(source_url)}</a>'
        )
    if summary:
        parts.append(f'  <div class="summary">{_esc(summary)}</div>')

    if key_points:
        items = "".join(f"<li>{_esc(p)}</li>" for p in key_points)
        parts.append(
            '  <section class="section">'
            '    <h2 class="section-title">核心观点</h2>'
            f'    <ul class="points">{items}</ul>'
            "  </section>"
        )

    if quotes:
        blocks = "".join(f'<blockquote class="quote">{_esc(q)}</blockquote>' for q in quotes)
        parts.append(
            '  <section class="section">'
            '    <h2 class="section-title">精彩金句</h2>'
            f"    {blocks}"
            "  </section>"
        )

    if tags:
        chips = "".join(f'<span class="tag"># {_esc(t)}</span>' for t in tags)
        parts.append(f'  <div class="tags">{chips}</div>')

    parts.append(
        '  <footer class="foot">'
        "    <span>由 Digest Share Lite 生成</span>"
        f"    <span>已被查看 {int(view_count)} 次</span>"
        "  </footer>"
        "</article>"
    )
    return _wrap_html(title, "\n".join(parts))


def render_unlock_page(
    token: str,
    title: str | None = None,
    source_type: str | None = None,
) -> str:
    preview_title = title or "加密知识卡片"
    # 用 json.dumps 嵌入 JS 字面量，并转义 '</' 防止闭合 script 标签
    token_js = json.dumps(token).replace("</", "<\\/")
    labels_js = json.dumps(_SOURCE_LABELS, ensure_ascii=False).replace("</", "<\\/")

    body = f"""
<section id="unlock-view" class="card center-box">
  <div class="lock-icon">🔐</div>
  {_source_badge(source_type)}
  <h1>{_esc(preview_title)}</h1>
  <p class="muted">这是一张加密分享的知识卡片，请输入访问密码解锁查看。</p>
  <form id="unlock-form" class="unlock-form">
    <input
      id="pwd-input"
      class="unlock-input"
      type="password"
      placeholder="请输入访问密码"
      autocomplete="off"
      required
    />
    <button id="unlock-btn" class="unlock-btn" type="submit">解锁查看</button>
  </form>
  <div id="err-box" class="err" role="alert"></div>
</section>
<div id="card-root"></div>
<script>
const TOKEN = {token_js};
const SOURCE_LABELS = {labels_js};
const form = document.getElementById('unlock-form');
const input = document.getElementById('pwd-input');
const btn = document.getElementById('unlock-btn');
const errBox = document.getElementById('err-box');
const unlockView = document.getElementById('unlock-view');
const cardRoot = document.getElementById('card-root');

function showError(msg) {{
  errBox.textContent = msg;
  errBox.classList.add('show');
}}

function el(tag, className, text) {{
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}}

function renderUnlocked(data) {{
  const card = data.card || data;
  const payload = card.payload || {{}};
  const pair = SOURCE_LABELS[card.source_type] || ['✨', '知识卡片'];

  const article = el('article', 'card');
  article.appendChild(el('span', 'badge', pair[0] + ' ' + pair[1]));
  article.appendChild(el('h1', '', card.title || '未命名知识卡片'));

  if (typeof card.source_url === 'string' && /^https?:\\/\\//.test(card.source_url)) {{
    const link = el('a', 'source-link', '↗ 原文出处：' + card.source_url);
    link.href = card.source_url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    article.appendChild(link);
  }}

  if (payload.summary) {{
    article.appendChild(el('div', 'summary', payload.summary));
  }}

  const points = Array.isArray(payload.key_points) ? payload.key_points : [];
  if (points.length) {{
    const sec = el('section', 'section');
    sec.appendChild(el('h2', 'section-title', '核心观点'));
    const ul = el('ul', 'points');
    points.forEach((p) => ul.appendChild(el('li', '', p)));
    sec.appendChild(ul);
    article.appendChild(sec);
  }}

  const quotes = Array.isArray(payload.quotes) ? payload.quotes : [];
  if (quotes.length) {{
    const sec = el('section', 'section');
    sec.appendChild(el('h2', 'section-title', '精彩金句'));
    quotes.forEach((q) => sec.appendChild(el('blockquote', 'quote', q)));
    article.appendChild(sec);
  }}

  const tags = Array.isArray(payload.tags) ? payload.tags : [];
  if (tags.length) {{
    const box = el('div', 'tags');
    tags.forEach((t) => box.appendChild(el('span', 'tag', '# ' + t)));
    article.appendChild(box);
  }}

  const foot = el('footer', 'foot');
  foot.appendChild(el('span', '', '由 Digest Share Lite 生成'));
  foot.appendChild(el('span', '', '已被查看 ' + (data.view_count ?? 1) + ' 次'));
  article.appendChild(foot);

  unlockView.remove();
  cardRoot.replaceChildren(article);
}}

form.addEventListener('submit', async (e) => {{
  e.preventDefault();
  errBox.classList.remove('show');
  btn.disabled = true;
  btn.textContent = '解锁中…';
  try {{
    const res = await fetch('/api/share/' + encodeURIComponent(TOKEN) + '/unlock', {{
      method: 'POST',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{ password: input.value }})
    }});
    const data = await res.json().catch(() => ({{}}));
    if (!res.ok) {{
      showError(data.detail || '密码错误或链接已失效');
      input.select();
      return;
    }}
    renderUnlocked(data);
  }} catch {{
    showError('网络异常，请稍后重试');
  }} finally {{
    btn.disabled = false;
    btn.textContent = '解锁查看';
  }}
}});
</script>
"""
    return _wrap_html(preview_title, body)
