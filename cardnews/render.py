"""HTML 템플릿을 1080x1350 JPEG 카드로 렌더링 (인스타그램 API 는 JPEG 만 받는다)."""
import base64
import html
import mimetypes
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

from .config import TEMPLATE_DIR


def _fill(template: str, values: dict) -> str:
    for key, value in values.items():
        template = template.replace("{{" + key + "}}", value)
    return template


def build_html(cfg: dict, card: dict, image: dict, sources: list[str]) -> str:
    brand = cfg["brand"]
    if image.get("path"):
        path = Path(image["path"])
        mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
        data = base64.b64encode(path.read_bytes()).decode()
        photo_bg = f'url("data:{mime};base64,{data}")'
        body_class = ""
        # 세로 사진은 인물 얼굴이 위쪽에 있으므로 위에 맞춰 자른다
        with Image.open(path) as img:
            portrait = img.height > img.width
        photo_pos = "center 4%" if portrait else "center 30%"
    else:
        photo_bg = "radial-gradient(120% 90% at 80% 10%, #2b3a67 0%, #141826 55%, #0c0d10 100%)"
        body_class = "no-photo"
        photo_pos = "center"

    template = (TEMPLATE_DIR / "card.html").read_text(encoding="utf-8")
    return _fill(template, {
        "accent": brand.get("accent", "#FF4D4F"),
        "photo_bg": photo_bg,
        "photo_pos": photo_pos,
        "body_class": body_class,
        "brand": html.escape(brand["name"]),
        "tag": html.escape(card["tag"]),
        "credit": html.escape(image.get("credit", "")),
        "headline": html.escape(card["headline"].replace("\\n", "\n")),
        "subheadline": html.escape(card["subheadline"]),
        "sources": html.escape(" · ".join(sources[:3])),
    })


def render(page_html: str, out_path: Path) -> Path:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1080, "height": 1350}, device_scale_factor=1)
        page.set_content(page_html, wait_until="networkidle")
        page.evaluate("document.fonts.ready")
        page.evaluate("window.fitHeadline()")
        page.screenshot(path=str(out_path), type="jpeg", quality=92,
                        clip={"x": 0, "y": 0, "width": 1080, "height": 1350})
        browser.close()
    return out_path


# ── 일본어 슬라이드 카드 ─────────────────────────────────

def _photo_bg(image: dict) -> str:
    path = Path(image["path"])
    mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
    return f'url("data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}")'


def build_slides_html(cfg: dict, card: dict, image: dict, as_of: str) -> tuple[str, int]:
    """표지 + 항목 + 정리 슬라이드를 한 페이지에 세로로 늘어놓은 HTML 과 장 수."""
    brand, esc = cfg["brand"], html.escape
    items = card["items"]
    total = len(items) + 2
    foot = lambda page: (f'<div class="foot"><div class="brand">{esc(brand["name"])}</div>'
                         f'<div>{page} / {total}</div></div>')

    has_photo = bool(image.get("path"))
    slides = [f"""
<section class="slide cover{'' if has_photo else ' no-photo'}">
  <div class="photo"></div>
  <div class="top"><div class="badge">{esc(cfg.get('cover_badge', '保存版'))}</div><div class="tag">{esc(card['tag'])}</div></div>
  <div class="credit">{esc(image.get('credit', ''))}</div>
  <div class="text">
    <div class="title">{esc(card['title'].replace(chr(92) + 'n', chr(10)))}</div>
    <div class="cover-sub">{esc(card['cover_sub'])}</div>
  </div>
  <div class="foot"><div class="brand">{esc(brand['name'])}</div><div class="swipe">スワイプ →</div></div>
</section>"""]

    for n, item in enumerate(items, 1):
        sign = ""
        if item["korean_text"]:
            sign = (f'<div class="sign"><div class="ko" lang="ko">{esc(item["korean_text"])}</div>'
                    f'<div class="reading">{esc(item["reading"])}</div></div>')
        slides.append(f"""
<section class="slide item">
  <div class="num">{n:02d}</div>
  <div class="heading">{esc(item['heading'])}</div>
  <div class="content">{sign}<div class="body">{esc(item['body'])}</div></div>
  {foot(n + 1)}
</section>""")

    rows = "".join(f"<li><b>{n:02d}</b>{esc(item['heading'])}</li>" for n, item in enumerate(items, 1))
    sources = " / ".join(s["name"] for s in card["sources"][:3])
    slides.append(f"""
<section class="slide summary">
  <div class="head"><span>まとめ</span></div>
  <ol>{rows}</ol>
  <div class="tip">💡 {esc(card['summary_tip'])}</div>
  <div class="meta">
    <div class="cta">{esc(cfg.get('save_cta', '旅行中に見返せるよう保存してください'))}</div>
    <div>{esc(as_of)}の情報です{('・出典: ' + esc(sources)) if sources else ''}</div>
    <div>{esc(brand.get('tagline', ''))}</div>
  </div>
  {foot(total)}
</section>""")

    template = (TEMPLATE_DIR / "slides.html").read_text(encoding="utf-8")
    page = _fill(template, {
        "accent": brand.get("accent", "#E8505B"),
        "photo_bg": _photo_bg(image) if has_photo else "none",
        "slides": "".join(slides),
    })
    return page, total


def render_slides(page_html: str, count: int, out_prefix: Path) -> list[Path]:
    """슬라이드를 한 장씩 1080x1350 JPEG 으로 저장한다 (파일 이름 끝에 -1, -2 ...)."""
    outs = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1080, "height": 1350}, device_scale_factor=1)
        page.set_content(page_html, wait_until="networkidle")
        page.evaluate("document.fonts.ready")
        page.evaluate("window.fitAll()")
        slides = page.locator(".slide")
        for i in range(count):
            out = out_prefix.with_name(f"{out_prefix.name}-{i + 1}.jpg")
            slides.nth(i).screenshot(path=str(out), type="jpeg", quality=92)
            outs.append(out)
        browser.close()
    return outs
