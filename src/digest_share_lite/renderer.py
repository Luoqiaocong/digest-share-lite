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
    elif reason == "exhausted":
        heading = "这条分享链接已达最大查看次数"
        desc = "分享者设置了访问次数上限，当前可用查看名额已全部用完。"
        icon = "🔥"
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
    const res = await fetch('/api/v1/shares/' + encodeURIComponent(TOKEN) + '/unlock', {{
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


_STUDIO_STYLE = """
:root {
  --bg: #f3ede2;
  --paper: #fffdf8;
  --paper-2: #f9f5ec;
  --ink: #1a1e1c;
  --muted: #626b66;
  --accent: #1f4d3f;
  --accent-hover: #173b30;
  --accent-soft: #e5efe9;
  --seal: #b54d2b;
  --seal-soft: #fbeef0;
  --quote-bg: #faf5ea;
  --border: #e3dbcc;
  --border-strong: #cfc4b0;
  --shadow: 0 20px 50px rgba(26, 30, 28, 0.08);
  --font-serif: "Noto Serif SC", "Songti SC", "STSong", Georgia, serif;
  --font-sans: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif;
  --font-mono: "JetBrains Mono", "Cascadia Code", ui-monospace, SFMono-Regular, Consolas, monospace;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  min-height: 100vh;
  color: var(--ink);
  font-family: var(--font-sans);
  line-height: 1.65;
  background-color: var(--bg);
  background-image:
    radial-gradient(circle at 12% 8%, rgba(31, 77, 63, 0.08), transparent 38%),
    radial-gradient(circle at 88% 14%, rgba(181, 77, 43, 0.07), transparent 34%),
    radial-gradient(rgba(26, 30, 28, 0.06) 1px, transparent 1px);
  background-size: 100% 100%, 100% 100%, 22px 22px;
}
.page {
  max-width: 1180px;
  margin: 0 auto;
  padding: 28px 20px 64px;
}
.masthead {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  padding-bottom: 20px;
  margin-bottom: 28px;
  border-bottom: 1.5px solid var(--border-strong);
  animation: riseIn 0.45s cubic-bezier(0.2, 0.7, 0.2, 1) both;
}
.brand-kicker {
  font-family: var(--font-mono);
  font-size: 11px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--accent);
  font-weight: 700;
}
.brand-title {
  margin: 4px 0 0;
  font-family: var(--font-serif);
  font-size: clamp(24px, 3vw, 34px);
  line-height: 1.2;
  letter-spacing: -0.02em;
}
.brand-sub {
  margin: 6px 0 0;
  color: var(--muted);
  font-size: 14px;
}
.masthead-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}
.btn-ghost {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 8px 14px;
  border-radius: 10px;
  border: 1px solid var(--border-strong);
  background: var(--paper);
  color: var(--ink);
  font-size: 13px;
  font-weight: 600;
  text-decoration: none;
  cursor: pointer;
  transition: transform 0.15s, border-color 0.15s, background 0.15s;
}
.btn-ghost:hover {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
  transform: translateY(-1px);
}
.grid {
  display: grid;
  grid-template-columns: minmax(0, 1.18fr) minmax(0, 0.92fr);
  gap: 28px;
  align-items: start;
}
.panel {
  background: var(--paper);
  border: 1px solid var(--border);
  border-radius: 20px;
  padding: 28px 30px;
  box-shadow: var(--shadow);
  animation: riseIn 0.55s cubic-bezier(0.2, 0.7, 0.2, 1) both;
}
.panel--preview {
  position: sticky;
  top: 20px;
  animation-delay: 0.08s;
}
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 20px;
}
.panel-label {
  font-family: var(--font-mono);
  font-size: 11px;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: var(--muted);
  font-weight: 700;
}
.field {
  margin-bottom: 18px;
}
.field-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  margin-bottom: 6px;
}
label.lbl {
  font-size: 13px;
  font-weight: 700;
  color: var(--ink);
}
.hint {
  font-size: 12px;
  color: var(--muted);
}
.input, .textarea {
  width: 100%;
  padding: 11px 14px;
  border-radius: 12px;
  border: 1px solid var(--border-strong);
  background: #fff;
  color: var(--ink);
  font-family: inherit;
  font-size: 14px;
  line-height: 1.6;
  outline: none;
  transition: border-color 0.15s, box-shadow 0.15s;
}
.textarea {
  resize: vertical;
  min-height: 86px;
}
.input:focus, .textarea:focus {
  border-color: var(--accent);
  box-shadow: 0 0 0 3px rgba(31, 77, 63, 0.13);
}
.input:user-invalid, .textarea:user-invalid {
  border-color: var(--seal);
}
.source-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}
.pill-radio {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  padding: 9px 10px;
  border-radius: 11px;
  border: 1px solid var(--border-strong);
  background: var(--paper-2);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  user-select: none;
  transition: all 0.15s;
}
.pill-radio input {
  position: absolute;
  opacity: 0;
  pointer-events: none;
}
.pill-radio:has(input:checked) {
  background: var(--accent);
  border-color: var(--accent);
  color: #fff;
  box-shadow: 0 6px 14px rgba(31, 77, 63, 0.22);
}
.seal-box {
  margin-top: 22px;
  padding: 18px 20px;
  border-radius: 16px;
  background: var(--paper-2);
  border: 1px dashed var(--border-strong);
}
.seal-title {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 13px;
  font-weight: 700;
  color: var(--seal);
  margin-bottom: 14px;
}
.seal-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
}
.pwd-wrap {
  position: relative;
}
.pwd-wrap .input {
  padding-right: 42px;
}
.pwd-eye {
  position: absolute;
  right: 8px;
  top: 50%;
  transform: translateY(-50%);
  border: none;
  background: transparent;
  cursor: pointer;
  font-size: 15px;
  padding: 4px 6px;
  color: var(--muted);
}
.expiry-chips {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
.chip-radio {
  position: relative;
  padding: 7px 11px;
  border-radius: 9px;
  border: 1px solid var(--border-strong);
  background: #fff;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.15s;
}
.chip-radio input {
  position: absolute;
  opacity: 0;
  pointer-events: none;
}
.chip-radio:has(input:checked) {
  background: var(--seal);
  border-color: var(--seal);
  color: #fff;
}
.submit-bar {
  margin-top: 22px;
  display: flex;
  align-items: center;
  gap: 12px;
}
.btn-primary {
  flex: 1;
  padding: 14px 22px;
  border: none;
  border-radius: 13px;
  background: var(--accent);
  color: #fff;
  font-size: 15px;
  font-weight: 700;
  letter-spacing: 0.02em;
  cursor: pointer;
  box-shadow: 0 10px 24px rgba(31, 77, 63, 0.24);
  transition: background 0.15s, transform 0.15s;
}
.btn-primary:hover {
  background: var(--accent-hover);
  transform: translateY(-1px);
}
.btn-primary:disabled {
  opacity: 0.6;
  cursor: not-allowed;
  transform: none;
}
.form-err {
  margin-top: 12px;
  padding: 10px 14px;
  border-radius: 10px;
  background: #fef2f2;
  color: #b42318;
  font-size: 13px;
  display: none;
}
.form-err.show { display: block; }
.ai-box {
  margin-bottom: 22px;
  padding: 16px 18px;
  border-radius: 16px;
  background: linear-gradient(135deg, #edf5f1 0%, #f8f3e8 100%);
  border: 1px solid rgba(31, 77, 63, 0.24);
}
.ai-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}
.ai-title {
  font-size: 13px;
  font-weight: 700;
  color: var(--accent);
}
.ai-actions {
  margin-top: 10px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.ai-status {
  font-size: 12px;
  color: var(--muted);
}
.ai-status.err { color: #b42318; }
.ai-status.ok { color: var(--accent); font-weight: 600; }

/* ---- Right Column: Live Card Preview ---- */
.preview-card {
  padding: 22px 24px;
  border-radius: 16px;
  border: 1px solid var(--border);
  background: linear-gradient(180deg, #fffdf9 0%, #fcf8f0 100%);
}
.badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 11px;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 12px;
  font-weight: 700;
}
.preview-title {
  margin: 12px 0 6px;
  font-family: var(--font-serif);
  font-size: 22px;
  line-height: 1.32;
}
.preview-link {
  display: inline-block;
  margin-bottom: 12px;
  color: var(--accent);
  font-size: 12px;
  word-break: break-all;
}
.preview-summary {
  margin: 12px 0 18px;
  padding: 13px 16px;
  border-radius: 12px;
  background: var(--accent-soft);
  border-left: 3.5px solid var(--accent);
  font-size: 14px;
}
.preview-sec { margin-top: 16px; }
.preview-sec-h {
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.1em;
  color: var(--muted);
  margin: 0 0 8px;
}
.preview-ul {
  margin: 0;
  padding-left: 18px;
  font-size: 13.5px;
}
.preview-ul li { margin-bottom: 5px; }
.preview-quote {
  margin: 0 0 8px;
  padding: 10px 14px;
  border-radius: 10px;
  background: var(--quote-bg);
  border-left: 3px solid #c5a876;
  font-size: 13px;
  font-style: italic;
  color: #3a352c;
}
.preview-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 16px;
}
.tag-chip {
  padding: 2px 10px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: #fff;
  font-size: 12px;
  color: var(--muted);
}
.preview-empty {
  color: #9aa29d;
  font-style: italic;
}

/* ---- Generated Share Result ---- */
.result-box {
  margin-top: 20px;
  padding: 18px 20px;
  border-radius: 16px;
  border: 1.5px solid var(--accent);
  background: var(--accent-soft);
  display: none;
  animation: riseIn 0.35s ease both;
}
.result-box.show { display: block; }
.result-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}
.result-title {
  font-size: 14px;
  font-weight: 700;
  color: var(--accent);
}
.result-url {
  padding: 10px 12px;
  border-radius: 10px;
  background: #fff;
  border: 1px solid rgba(31, 77, 63, 0.2);
  font-family: var(--font-mono);
  font-size: 12.5px;
  word-break: break-all;
  color: var(--ink);
}
.result-meta {
  margin-top: 8px;
  font-size: 12px;
  color: var(--muted);
}
.result-actions {
  margin-top: 12px;
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.btn-sm {
  padding: 7px 12px;
  border-radius: 9px;
  border: 1px solid var(--border-strong);
  background: #fff;
  color: var(--ink);
  font-size: 12.5px;
  font-weight: 600;
  text-decoration: none;
  cursor: pointer;
}
.btn-sm--accent {
  background: var(--accent);
  border-color: var(--accent);
  color: #fff;
}
.btn-sm--danger {
  color: #b42318;
  border-color: #f3c4c0;
}
.btn-sm--danger:hover { background: #fef2f2; }

.history-box {
  margin-top: 20px;
  padding-top: 16px;
  border-top: 1px dashed var(--border-strong);
  display: none;
}
.history-box.show { display: block; }
.history-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 9px 12px;
  margin-top: 8px;
  border-radius: 10px;
  background: var(--paper-2);
  border: 1px solid var(--border);
  font-size: 12.5px;
}
.history-item a {
  color: var(--accent);
  font-weight: 600;
  text-decoration: none;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.history-item a:hover { text-decoration: underline; }
.history-item--revoked {
  opacity: 0.55;
  text-decoration: line-through;
}

@keyframes riseIn {
  from { opacity: 0; transform: translateY(10px); }
  to { opacity: 1; transform: translateY(0); }
}
@media (prefers-reduced-motion: reduce) {
  .masthead, .panel, .result-box { animation: none; }
}
@media (max-width: 960px) {
  .grid { grid-template-columns: 1fr; }
  .panel--preview { position: static; }
  .seal-grid { grid-template-columns: 1fr; }
  .source-grid { grid-template-columns: repeat(2, 1fr); }
}
"""


def render_studio_page() -> str:
    """零前端依赖的卡片起草与加密分享工作台（挂载在 GET /）。"""
    labels_js = json.dumps(_SOURCE_LABELS, ensure_ascii=False).replace("</", "<\\/")
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Digest Share Lite · 知识卡片与加密分享工作台</title>
  <style>{_STUDIO_STYLE}</style>
</head>
<body>
  <div class="page">
    <header class="masthead">
      <div>
        <div class="brand-kicker">Digest Share · Lite v0.3</div>
        <h1 class="brand-title">知识卡片起草与加密分享</h1>
        <p class="brand-sub">粘贴零散笔记让 AI 一键提炼，或手动起草，封存成带密码、有效期与次数上限的轻量分享卡片。</p>
      </div>
      <div class="masthead-actions">
        <button id="fill-demo" type="button" class="btn-ghost">✨ 填入示例笔记</button>
        <a href="/docs" target="_blank" rel="noopener" class="btn-ghost">API 文档 ↗</a>
      </div>
    </header>

    <main class="grid">
      <!-- 左侧：表单起草 -->
      <section class="panel">
        <div class="ai-box">
          <div class="ai-head">
            <span class="ai-title">✨ AI 智能提炼笔记（DeepSeek / OpenAI 兼容）</span>
            <span class="hint">自动填充下方表单，可二次修改</span>
          </div>
          <textarea id="ai-raw-text" class="textarea" rows="3" placeholder="直接粘贴凌乱的读书摘录、播客逐字稿或技术文章段落（至少 10 字）…"></textarea>
          <div class="ai-actions">
            <button id="ai-extract-btn" type="button" class="btn-sm btn-sm--accent">✨ AI 一键提炼并填表</button>
            <span id="ai-status" class="ai-status"></span>
          </div>
        </div>

        <div class="panel-head">
          <span class="panel-label">01 · 起草卡片内容</span>
          <span class="hint">实时同步至右侧预览</span>
        </div>

        <form id="studio-form">
          <div class="field">
            <div class="field-row">
              <label class="lbl">来源类型</label>
            </div>
            <div class="source-grid">
              <label class="pill-radio"><input type="radio" name="source_type" value="book" checked>📚 书籍</label>
              <label class="pill-radio"><input type="radio" name="source_type" value="podcast">🎙️ 播客</label>
              <label class="pill-radio"><input type="radio" name="source_type" value="article">📰 文章</label>
              <label class="pill-radio"><input type="radio" name="source_type" value="note">📝 笔记</label>
            </div>
          </div>

          <div class="field">
            <div class="field-row">
              <label class="lbl" for="f-title">卡片标题 *</label>
            </div>
            <input id="f-title" class="input" type="text" placeholder="例如：《数据密集型应用系统设计》第 5 章摘录" required />
          </div>

          <div class="field">
            <div class="field-row">
              <label class="lbl" for="f-url">原文 / 播客链接</label>
              <span class="hint">可选，需以 http(s):// 开头</span>
            </div>
            <input id="f-url" class="input" type="url" placeholder="https://example.com/article" />
          </div>

          <div class="field">
            <div class="field-row">
              <label class="lbl" for="f-summary">一句话核心总结 *</label>
            </div>
            <textarea id="f-summary" class="textarea" rows="2" placeholder="用一两句话概括这篇内容最值得记住的洞察…" required></textarea>
          </div>

          <div class="field">
            <div class="field-row">
              <label class="lbl" for="f-points">核心观点</label>
              <span class="hint">每行一条</span>
            </div>
            <textarea id="f-points" class="textarea" rows="4" placeholder="第一条核心观点&#10;第二条核心观点&#10;第三条核心观点"></textarea>
          </div>

          <div class="field">
            <div class="field-row">
              <label class="lbl" for="f-quotes">精彩金句</label>
              <span class="hint">可选，每行一条</span>
            </div>
            <textarea id="f-quotes" class="textarea" rows="3" placeholder="值得反复回味的原句…"></textarea>
          </div>

          <div class="field">
            <div class="field-row">
              <label class="lbl" for="f-tags">标签</label>
              <span class="hint">用逗号或顿号分隔</span>
            </div>
            <input id="f-tags" class="input" type="text" placeholder="后端架构, 分布式, 读书笔记" />
          </div>

          <div class="seal-box">
            <div class="seal-title">🔐 02 · 分享封缄设置（可留空直接公开分享）</div>
            <div class="seal-grid">
              <div>
                <div class="field-row">
                  <label class="lbl" for="f-pwd">访问密码</label>
                  <span class="hint">4–32 位，留空无密码</span>
                </div>
                <div class="pwd-wrap">
                  <input id="f-pwd" class="input" type="password" maxlength="32" placeholder="留空表示免密访问" autocomplete="new-password" />
                  <button id="toggle-pwd" class="pwd-eye" type="button" aria-label="显示或隐藏密码">👁</button>
                </div>
              </div>
              <div>
                <div class="field-row">
                  <label class="lbl">有效期</label>
                  <span class="hint">超时自动失效</span>
                </div>
                <div class="expiry-chips">
                  <label class="chip-radio"><input type="radio" name="expires_in_days" value="" checked>永不过期</label>
                  <label class="chip-radio"><input type="radio" name="expires_in_days" value="1">1 天</label>
                  <label class="chip-radio"><input type="radio" name="expires_in_days" value="7">7 天</label>
                  <label class="chip-radio"><input type="radio" name="expires_in_days" value="30">30 天</label>
                </div>
              </div>
            </div>
            <div style="margin-top: 14px;">
              <div class="field-row">
                <label class="lbl">查看次数上限</label>
                <span class="hint">默认不限次，可选阅后即焚</span>
              </div>
              <div class="expiry-chips">
                <label class="chip-radio"><input type="radio" name="max_views" value="" checked>不限次</label>
                <label class="chip-radio"><input type="radio" name="max_views" value="1">🔥 仅 1 次（阅后即焚）</label>
                <label class="chip-radio"><input type="radio" name="max_views" value="5">5 次</label>
                <label class="chip-radio"><input type="radio" name="max_views" value="20">20 次</label>
              </div>
            </div>
          </div>

          <div id="form-err" class="form-err" role="alert"></div>

          <div class="submit-bar">
            <button id="submit-btn" type="submit" class="btn-primary">封存并生成分享链接 →</button>
          </div>
        </form>
      </section>

      <!-- 右侧：实时卡片预览 + 生成结果 -->
      <aside class="panel panel--preview">
        <div class="panel-head">
          <span class="panel-label">Live Preview · 访客视角预览</span>
          <span id="preview-lock-badge" class="hint">🌐 免密公开</span>
        </div>

        <div id="preview-root" class="preview-card"></div>

        <div id="result-box" class="result-box">
          <div class="result-head">
            <span class="result-title">✅ 分享链接已生成</span>
            <span id="result-badge" class="hint"></span>
          </div>
          <div id="result-url" class="result-url"></div>
          <div id="result-meta" class="result-meta"></div>
          <div class="result-actions">
            <button id="copy-btn" type="button" class="btn-sm btn-sm--accent">复制链接</button>
            <a id="open-btn" href="#" target="_blank" rel="noopener" class="btn-sm">新标签页打开体验 ↗</a>
            <button id="revoke-btn" type="button" class="btn-sm btn-sm--danger">撤销此链接</button>
          </div>
        </div>

        <div id="history-box" class="history-box">
          <span class="panel-label">本次生成的链接</span>
          <div id="history-list"></div>
        </div>
      </aside>
    </main>
  </div>

<script>
const SOURCE_LABELS = {labels_js};
const HISTORY_KEY = 'digest_share_studio_history';

const form = document.getElementById('studio-form');
const aiRawText = document.getElementById('ai-raw-text');
const aiExtractBtn = document.getElementById('ai-extract-btn');
const aiStatus = document.getElementById('ai-status');
const fTitle = document.getElementById('f-title');
const fUrl = document.getElementById('f-url');
const fSummary = document.getElementById('f-summary');
const fPoints = document.getElementById('f-points');
const fQuotes = document.getElementById('f-quotes');
const fTags = document.getElementById('f-tags');
const fPwd = document.getElementById('f-pwd');
const togglePwd = document.getElementById('toggle-pwd');
const fillDemoBtn = document.getElementById('fill-demo');
const submitBtn = document.getElementById('submit-btn');
const formErr = document.getElementById('form-err');

const previewRoot = document.getElementById('preview-root');
const previewLockBadge = document.getElementById('preview-lock-badge');
const resultBox = document.getElementById('result-box');
const resultUrl = document.getElementById('result-url');
const resultBadge = document.getElementById('result-badge');
const resultMeta = document.getElementById('result-meta');
const copyBtn = document.getElementById('copy-btn');
const openBtn = document.getElementById('open-btn');
const revokeBtn = document.getElementById('revoke-btn');
const historyBox = document.getElementById('history-box');
const historyList = document.getElementById('history-list');

let latestShare = null;

function el(tag, className, text) {{
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}}

function splitLines(raw) {{
  return raw.split(/\\r?\\n/).map((s) => s.trim()).filter(Boolean);
}}

function splitTags(raw) {{
  return raw.split(/[,，、;；]+/).map((s) => s.trim()).filter(Boolean);
}}

function selectedSourceType() {{
  const checked = form.querySelector('input[name="source_type"]:checked');
  return checked ? checked.value : 'book';
}}

function selectedExpiresDays() {{
  const checked = form.querySelector('input[name="expires_in_days"]:checked');
  return checked && checked.value ? Number(checked.value) : null;
}}

function selectedMaxViews() {{
  const checked = form.querySelector('input[name="max_views"]:checked');
  return checked && checked.value ? Number(checked.value) : null;
}}

function showErr(msg) {{
  formErr.textContent = msg;
  formErr.classList.add('show');
}}

function clearErr() {{
  formErr.classList.remove('show');
}}

function renderPreview() {{
  const sourceType = selectedSourceType();
  const pair = SOURCE_LABELS[sourceType] || ['✨', '知识卡片'];
  const title = fTitle.value.trim();
  const url = fUrl.value.trim();
  const summary = fSummary.value.trim();
  const points = splitLines(fPoints.value);
  const quotes = splitLines(fQuotes.value);
  const tags = splitTags(fTags.value);
  const hasPwd = fPwd.value.trim().length > 0;
  const days = selectedExpiresDays();
  const maxViews = selectedMaxViews();

  previewLockBadge.textContent =
    (hasPwd ? '🔐 需密码解锁' : '🌐 免密公开') +
    (days ? ' · ' + days + ' 天有效' : ' · 永不过期') +
    (maxViews ? (maxViews === 1 ? ' · 🔥 阅后即焚' : ' · 限 ' + maxViews + ' 次') : '');

  const frag = document.createDocumentFragment();
  frag.appendChild(el('span', 'badge', pair[0] + ' ' + pair[1]));

  const h = el('h2', 'preview-title', title || '在左侧输入标题，这里实时预览…');
  if (!title) h.classList.add('preview-empty');
  frag.appendChild(h);

  if (url) {{
    frag.appendChild(el('div', 'preview-link', '↗ ' + url));
  }}

  const sum = el('div', 'preview-summary', summary || '一句话总结会高亮显示在卡片最上方，让搭子 3 秒抓住重点。');
  if (!summary) sum.classList.add('preview-empty');
  frag.appendChild(sum);

  if (points.length) {{
    const sec = el('div', 'preview-sec');
    sec.appendChild(el('h3', 'preview-sec-h', '核心观点 (' + points.length + ')'));
    const ul = el('ul', 'preview-ul');
    points.forEach((p) => ul.appendChild(el('li', '', p)));
    sec.appendChild(ul);
    frag.appendChild(sec);
  }}

  if (quotes.length) {{
    const sec = el('div', 'preview-sec');
    sec.appendChild(el('h3', 'preview-sec-h', '精彩金句 (' + quotes.length + ')'));
    quotes.forEach((q) => sec.appendChild(el('blockquote', 'preview-quote', q)));
    frag.appendChild(sec);
  }}

  if (tags.length) {{
    const box = el('div', 'preview-tags');
    tags.forEach((t) => box.appendChild(el('span', 'tag-chip', '# ' + t)));
    frag.appendChild(box);
  }}

  previewRoot.replaceChildren(frag);
}}

function loadHistory() {{
  try {{
    return JSON.parse(sessionStorage.getItem(HISTORY_KEY) || '[]');
  }} catch {{
    return [];
  }}
}}

function saveHistory(items) {{
  try {{
    sessionStorage.setItem(HISTORY_KEY, JSON.stringify(items.slice(0, 8)));
  }} catch {{}}
}}

function renderHistory() {{
  const items = loadHistory();
  if (!items.length) {{
    historyBox.classList.remove('show');
    return;
  }}
  historyBox.classList.add('show');
  const frag = document.createDocumentFragment();
  items.forEach((item) => {{
    const row = el('div', 'history-item' + (item.revoked ? ' history-item--revoked' : ''));
    const link = el('a', '', (item.has_password ? '🔐 ' : '🌐 ') + item.title);
    link.href = item.url;
    link.target = '_blank';
    link.rel = 'noopener';
    row.appendChild(link);
    row.appendChild(el('span', 'hint', item.revoked ? '已撤销' : '打开 ↗'));
    frag.appendChild(row);
  }});
  historyList.replaceChildren(frag);
}}

async function parseError(res) {{
  try {{
    const body = await res.json();
    if (typeof body.detail === 'string') return body.detail;
    if (Array.isArray(body.detail) && body.detail[0]?.msg) {{
      const loc = (body.detail[0].loc || []).slice(-1)[0] || '参数';
      return loc + ': ' + body.detail[0].msg;
    }}
  }} catch {{}}
  return '请求失败 (HTTP ' + res.status + ')';
}}

fillDemoBtn.addEventListener('click', () => {{
  clearErr();
  form.querySelector('input[name="source_type"][value="book"]').checked = true;
  fTitle.value = '《重构：改善既有代码的设计》核心笔记';
  fUrl.value = 'https://martinfowler.com/books/refactoring.html';
  fSummary.value = '重构的精髓不是推倒重写，而是靠一连串可测试的小步微调，在不改变外部行为的前提下持续改善代码可读性与扩展性。';
  fPoints.value = [
    '两顶帽子原则：添加新功能与重构绝不同时进行，每次只戴一顶帽子',
    '三次法则：第一次做某件事只管去做，第二次皱眉照做，第三次就必须重构',
    '先有可靠的自动化测试网，才敢大刀阔斧地改内部结构'
  ].join('\\n');
  fQuotes.value = [
    '任何一个傻瓜都能写出计算机可以理解的代码；唯有优秀的程序员能写出人类可以理解的代码。',
    '当你发现需要为程序添加一个特性，而代码结构让你无法方便地做到时，先重构那个程序。'
  ].join('\\n');
  fTags.value = '软件工程, 代码质量, 读书笔记';
  fPwd.value = '123456';
  form.querySelector('input[name="expires_in_days"][value="7"]').checked = true;
  form.querySelector('input[name="max_views"][value=""]').checked = true;
  renderPreview();
}});

togglePwd.addEventListener('click', () => {{
  const showing = fPwd.type === 'text';
  fPwd.type = showing ? 'password' : 'text';
  togglePwd.textContent = showing ? '👁' : '🙈';
}});

form.addEventListener('input', renderPreview);
form.addEventListener('change', renderPreview);

form.addEventListener('submit', async (e) => {{
  e.preventDefault();
  clearErr();

  const rawPwd = fPwd.value;
  const pwd = rawPwd.trim() ? rawPwd : null;
  if (pwd && (pwd.length < 4 || pwd.length > 32)) {{
    showErr('访问密码长度需要在 4 到 32 位之间（留空则不设密码）');
    return;
  }}

  submitBtn.disabled = true;
  submitBtn.textContent = '正在封存并生成链接…';

  try {{
    // 1. 创建知识卡片
    const cardBody = {{
      title: fTitle.value.trim(),
      source_type: selectedSourceType(),
      source_url: fUrl.value.trim() || null,
      payload: {{
        summary: fSummary.value.trim(),
        key_points: splitLines(fPoints.value),
        quotes: splitLines(fQuotes.value),
        tags: splitTags(fTags.value),
      }},
    }};
    const cardRes = await fetch('/api/v1/cards', {{
      method: 'POST',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify(cardBody),
    }});
    if (!cardRes.ok) {{
      showErr('创建卡片失败：' + (await parseError(cardRes)));
      return;
    }}
    const card = await cardRes.json();

    // 2. 为该卡片生成分享链接
    const shareBody = {{
      password: pwd || null,
      expires_in_days: selectedExpiresDays(),
      max_views: selectedMaxViews(),
    }};
    const shareRes = await fetch('/api/v1/cards/' + card.id + '/shares', {{
      method: 'POST',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify(shareBody),
    }});
    if (!shareRes.ok) {{
      showErr('生成分享链接失败：' + (await parseError(shareRes)));
      return;
    }}
    const share = await shareRes.json();
    latestShare = {{ ...share, title: card.title }};

    resultUrl.textContent = share.url;
    resultBadge.textContent = share.has_password ? '🔐 加密链接' : '🌐 免密链接';
    resultMeta.textContent =
      '卡片 #' + share.card_id + ' · ' +
      (share.expires_at ? '到期时间：' + new Date(share.expires_at).toLocaleString() : '永不过期') +
      (share.max_views ? ' · 限查看 ' + share.max_views + ' 次' : '');
    openBtn.href = share.url;
    revokeBtn.disabled = false;
    revokeBtn.textContent = '撤销此链接';
    resultBox.classList.add('show');

    const hist = loadHistory();
    hist.unshift({{
      token: share.token,
      url: share.url,
      title: card.title,
      has_password: share.has_password,
      revoked: false,
    }});
    saveHistory(hist);
    renderHistory();
  }} catch {{
    showErr('请求异常，请确认 FastAPI 服务已正常启动');
  }} finally {{
    submitBtn.disabled = false;
    submitBtn.textContent = '封存并生成分享链接 →';
  }}
}});

copyBtn.addEventListener('click', async () => {{
  if (!latestShare) return;
  try {{
    await navigator.clipboard.writeText(latestShare.url);
    copyBtn.textContent = '已复制 ✓';
    setTimeout(() => (copyBtn.textContent = '复制链接'), 1800);
  }} catch {{
    copyBtn.textContent = '请手动选中复制';
  }}
}});

revokeBtn.addEventListener('click', async () => {{
  if (!latestShare) return;
  revokeBtn.disabled = true;
  revokeBtn.textContent = '撤销中…';
  try {{
    const res = await fetch('/api/v1/shares/' + encodeURIComponent(latestShare.token), {{
      method: 'DELETE',
    }});
    if (!res.ok) {{
      showErr('撤销失败：' + (await parseError(res)));
      revokeBtn.disabled = false;
      revokeBtn.textContent = '撤销此链接';
      return;
    }}
    revokeBtn.textContent = '已撤销 ✓';
    resultBadge.textContent = '🚫 已失效';
    const hist = loadHistory().map((it) =>
      it.token === latestShare.token ? {{ ...it, revoked: true }} : it
    );
    saveHistory(hist);
    renderHistory();
  }} catch {{
    showErr('撤销请求失败');
    revokeBtn.disabled = false;
    revokeBtn.textContent = '撤销此链接';
  }}
}});

aiExtractBtn.addEventListener('click', async () => {{
  clearErr();
  aiStatus.className = 'ai-status';
  const raw = aiRawText.value.trim();
  if (raw.length < 10) {{
    aiStatus.textContent = '请至少粘贴 10 个字的原始笔记内容';
    aiStatus.classList.add('err');
    return;
  }}
  aiExtractBtn.disabled = true;
  aiExtractBtn.textContent = 'AI 正在提炼中…';
  aiStatus.textContent = '正在调用结构化抽取引擎…';

  try {{
    const res = await fetch('/api/v1/cards/extract', {{
      method: 'POST',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{
        raw_text: raw,
      }}),
    }});
    if (!res.ok) {{
      aiStatus.textContent = '提炼失败：' + (await parseError(res));
      aiStatus.classList.add('err');
      return;
    }}
    const data = await res.json();
    const card = data.card;
    const payload = card.payload || {{}};
    const radio = form.querySelector('input[name="source_type"][value="' + card.source_type + '"]');
    if (radio) radio.checked = true;
    fTitle.value = card.title || '';
    fUrl.value = card.source_url || '';
    fSummary.value = payload.summary || '';
    fPoints.value = (payload.key_points || []).join('\\n');
    fQuotes.value = (payload.quotes || []).join('\\n');
    fTags.value = (payload.tags || []).join(', ');
    renderPreview();

    const strategyText = data.strategy === 'tool_call' ? 'Function Calling 主路径' : 'Prompt 兜底自纠';
    const warnText = (data.warnings && data.warnings.length) ? ' · ⚠️ ' + data.warnings.join('；') : '';
    aiStatus.textContent = '✅ 已填表（' + strategyText + ' · ' + data.attempts + ' 次完成' + warnText + '）';
    aiStatus.classList.add('ok');
  }} catch {{
    aiStatus.textContent = '请求异常，请确认服务已启动';
    aiStatus.classList.add('err');
  }} finally {{
    aiExtractBtn.disabled = false;
    aiExtractBtn.textContent = '✨ AI 一键提炼并填表';
  }}
}});

renderPreview();
renderHistory();
</script>
</body>
</html>"""
