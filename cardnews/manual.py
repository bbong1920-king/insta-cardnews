"""1분 올리기: 자동 게시가 연결되지 않은 플랫폼에 직접 올릴 수 있는 페이지를 만든다."""
import base64
import html
import io
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageEnhance, ImageFilter

from . import checks
from .config import ROOT, TEMPLATE_DIR, entry_config
from .publish import PLATFORMS, image_paths, post_text

KST = timezone(timedelta(hours=9))
PAGE = ROOT / "1분올리기.html"
STORY_SIZE = (1080, 1920)


def remaining(cfg: dict, entry: dict) -> list[str]:
    """아직 올리지 않은 플랫폼 (카드를 만든 계정 기준)."""
    platforms = entry_config(cfg, entry)["platforms"]
    return [p for p in platforms if p not in entry.get("published", {})]


def story_image(card_path: Path) -> bytes:
    """카드(4:5)를 스토리 크기(9:16)로 바꾼다. 남는 위아래는 흐린 카드로 채운다."""
    with Image.open(card_path) as img:
        card = img.convert("RGB")
    width, height = STORY_SIZE
    scale = max(width / card.width, height / card.height)
    back = card.resize((round(card.width * scale), round(card.height * scale)))
    left, top = (back.width - width) // 2, (back.height - height) // 2
    back = back.crop((left, top, left + width, top + height)).filter(ImageFilter.GaussianBlur(40))
    back = ImageEnhance.Brightness(back).enhance(0.45)
    front = card.resize((width, round(card.height * width / card.width)))
    back.paste(front, (0, (height - front.height) // 2))
    buf = io.BytesIO()
    back.save(buf, "JPEG", quality=92)
    return buf.getvalue()


def _data_uri(data: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(data).decode()


def _post_html(entry: dict, platform: str) -> str:
    info = PLATFORMS[platform]
    text = html.escape(post_text(entry, platform))
    name = html.escape(info["name"])
    open_label = f"{name} 열기 (글 자동 입력)" if info.get("intent") else f"{name} 열기"
    return f"""
      <div class="post">
        <h3>{name}</h3>
        <textarea spellcheck="false" aria-label="{name} 글">{text}</textarea>
        <div class="row">
          <button type="button" class="copy">글 복사</button>
          <a class="btn open" target="_blank" rel="noopener" href="{html.escape(info['url'])}"
             data-intent="{html.escape(info.get('intent', ''))}">{open_label}</a>
        </div>
      </div>"""


def _card_html(cfg: dict, entry: dict) -> str:
    card, image_path = entry["card"], ROOT / entry["image_path"]
    title = html.escape(checks.plain_headline(card["headline"]))
    made = datetime.fromtimestamp(entry["created"], KST).strftime("%m월 %d일 %H:%M")
    label = f"{html.escape(entry['label'])} · " if entry.get("label") else ""
    notes = list(card.get("warnings", []))
    if card.get("sensitive"):
        notes.append("민감한 내용입니다. 표현을 한 번 더 확인하세요.")
    if card.get("fact_notes"):
        notes.append(f"확인 필요: {card['fact_notes']}")
    if card.get("ko_summary"):
        notes.append(f"한국어 요약: {card['ko_summary']}")
    notes += [f"일본어 검토: {n}" for n in card.get("review_notes", [])]
    notes_html = ""
    if notes:
        items = "".join(f"<li>{html.escape(n)}</li>" for n in notes)
        notes_html = f'<details class="notes"><summary>올리기 전에 확인할 것 {len(notes)}개</summary><ul>{items}</ul></details>'
    links = "".join(
        f'<li><a target="_blank" rel="noopener" href="{html.escape(u)}">{html.escape(u.split("/")[2])}</a></li>'
        for u in entry["links"][:3] if u.startswith(("https://", "http://"))
    )
    paths = [ROOT / p for p in image_paths(entry)]
    slides = ""
    if len(paths) > 1:
        # 슬라이드 카드: 한 장씩 저장해 순서대로 한 게시물에 올린다
        thumbs = "".join(
            f'<a download="{entry["id"]}-{n}.jpg" href="{_data_uri(path.read_bytes())}" title="{n}번 저장">'
            f'<img alt="{n}" src="{_data_uri(path.read_bytes())}" style="width:100%;border-radius:6px"></a>'
            for n, path in enumerate(paths, 1)
        )
        slides = (f'<p class="hint">슬라이드 {len(paths)}장 · 누르면 한 장씩 저장됩니다. 순서대로 골라 한 게시물로 올리세요</p>'
                  f'<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:6px">{thumbs}</div>')
    save_label = "표지 저장" if len(paths) > 1 else "카드 저장"
    return f"""
  <article>
    <header><h2>{title}</h2><p>{label}{made} 생성 · {html.escape(entry['id'])}</p></header>
    <div class="cols">
      <div class="image">
        <img alt="{title}" src="{_data_uri(image_path.read_bytes())}">
        <div class="row">
          <a class="btn" download="{entry['id']}.jpg" href="{_data_uri(image_path.read_bytes())}">{save_label}</a>
          <a class="btn" download="{entry['id']}-story.jpg" href="{_data_uri(story_image(image_path))}">스토리용 저장</a>
        </div>
        {slides}
        <p class="hint">출처</p><ul class="links">{links}</ul>
      </div>
      <div class="posts">{notes_html}{''.join(_post_html(entry, p) for p in remaining(cfg, entry))}</div>
    </div>
  </article>"""


def build_page(cfg: dict, st: dict, out: Path = PAGE) -> int:
    """올릴 카드가 담긴 페이지를 만들고 카드 수를 돌려준다."""
    entries = [e for e in st["pending"].values() if remaining(cfg, e) and (ROOT / e["image_path"]).exists()]
    entries.sort(key=lambda e: e["created"], reverse=True)
    body = "".join(_card_html(cfg, e) for e in entries)
    page = (TEMPLATE_DIR / "upload.html").read_text(encoding="utf-8")
    out.write_text(page.replace("{{cards}}", body), encoding="utf-8")
    return len(entries)
