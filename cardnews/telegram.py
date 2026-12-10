"""텔레그램 봇으로 미리보기를 보내고 승인 버튼 응답을 받는다."""
import json
from pathlib import Path

import requests

from . import checks
from .config import ROOT, env
from .publish import PLATFORMS, image_paths, post_text

COPY_BUTTON_MAX = 256  # 텔레그램 복사 버튼에 담을 수 있는 글자 수


def enabled() -> bool:
    return bool(env("TELEGRAM_BOT_TOKEN") and env("TELEGRAM_CHAT_ID"))


def _call(method: str, files=None, **params):
    url = f"https://api.telegram.org/bot{env('TELEGRAM_BOT_TOKEN', required=True)}/{method}"
    resp = requests.post(url, data=params, files=files, timeout=60)
    body = resp.json()
    if not body.get("ok"):
        raise RuntimeError(f"Telegram {method} 실패: {body}")
    return body["result"]


def send_text(text: str, buttons: list[list[dict]] | None = None) -> dict:
    params = {"chat_id": env("TELEGRAM_CHAT_ID"), "text": text[:4096], "disable_web_page_preview": "true"}
    if buttons:
        params["reply_markup"] = json.dumps({"inline_keyboard": buttons})
    return _call("sendMessage", **params)


def send_photo(path: Path, caption: str) -> dict:
    with open(path, "rb") as f:
        return _call("sendPhoto", files={"photo": f}, chat_id=env("TELEGRAM_CHAT_ID"), caption=caption[:1024])


def send_album(paths: list[Path], caption: str, as_files: bool = False) -> None:
    """여러 장을 한 묶음으로 보낸다 (텔레그램은 한 묶음에 10장까지)."""
    kind = "document" if as_files else "photo"
    for start in range(0, len(paths), 10):
        chunk = paths[start:start + 10]
        files = {f"f{i}": open(path, "rb") for i, path in enumerate(chunk)}
        try:
            media = [{"type": kind, "media": f"attach://f{i}"} for i in range(len(chunk))]
            if start == 0:
                # 파일 묶음은 마지막 파일 아래에, 사진 묶음은 첫 사진에 설명이 붙는다
                media[-1 if as_files else 0]["caption"] = caption[:1024]
            _call("sendMediaGroup", files=files, chat_id=env("TELEGRAM_CHAT_ID"), media=json.dumps(media))
        finally:
            for f in files.values():
                f.close()


def send_cards(entry: dict, caption: str, as_files: bool = False) -> None:
    paths = [ROOT / p for p in image_paths(entry)]
    if len(paths) > 1:
        send_album(paths, caption, as_files)
    elif as_files:
        with open(paths[0], "rb") as f:
            _call("sendDocument", files={"document": f}, chat_id=env("TELEGRAM_CHAT_ID"), caption=caption[:1024])
    else:
        send_photo(paths[0], caption)


def send_preview(entry: dict, needs_approval: bool) -> int:
    card = entry["card"]
    head = "🆕 승인 대기" if needs_approval else "🤖 자동 게시 예정"
    label = f"[{entry['label']}] " if entry.get("label") else ""
    notes = []
    if card["sensitive"]:
        notes.append("⚠️ 민감한 내용으로 분류됨")
    if card["fact_notes"]:
        notes.append(f"🔎 확인 필요: {card['fact_notes']}")
    send_cards(entry, f"{head} · {label}{entry['id']}\n{entry['story']}\n\n" + "\n".join(notes))

    buttons = None
    if needs_approval:
        buttons = [[
            {"text": "✅ 게시", "callback_data": f"approve:{entry['id']}"},
            {"text": "❌ 버리기", "callback_data": f"reject:{entry['id']}"},
        ]]
    links = "\n".join(entry["links"][:3])
    # 메시지가 길면 뒤부터 잘리므로 승인 판단에 필요한 점검 결과를 맨 앞에 둔다
    warnings = "".join(f"⚠️ {w}\n" for w in card["warnings"])
    if warnings:
        warnings += "\n"
    headline = checks.plain_headline(card["headline"])
    others = [c for c in map(checks.plain_headline, card["headline_candidates"]) if c != headline]
    candidates = "\n\n[다른 제목 후보]\n" + "\n".join(f"- {c}" for c in others) if others else ""
    # 일본어 카드는 승인자가 판단할 수 있게 한국어 요약과 검토 메모를 앞에 둔다
    if card.get("ko_summary"):
        warnings += f"[한국어 요약]\n{card['ko_summary']}\n\n"
    if card.get("review_notes"):
        warnings += "[일본어 검토 메모]\n" + "\n".join(f"- {n}" for n in card["review_notes"]) + "\n\n"
    msg = send_text(
        f"{warnings}[인스타 설명글]\n{entry['caption']}\n\n[스레드]\n{entry['threads_text']}"
        f"{candidates}\n\n[원문]\n{links}",
        buttons,
    )
    return msg["message_id"]


def send_manual(entry: dict, platforms: list[str]) -> None:
    """자동 게시가 연결되지 않은 플랫폼에 휴대폰으로 바로 올릴 수 있게 카드와 글을 보낸다."""
    names = ", ".join(PLATFORMS[p]["name"] for p in platforms)
    label = f"[{entry['label']}] " if entry.get("label") else ""
    count = len(image_paths(entry))
    order = f"\n{count}장을 순서대로 골라 한 게시물로 올리세요." if count > 1 else ""
    # 사진으로 보내면 화질이 떨어지므로 파일로 보낸다
    send_cards(entry, f"📋 {label}직접 올리기: {names}\n카드를 저장하고, 아래 글을 복사해 올리세요.{order}",
               as_files=True)
    for platform in platforms:
        text, info = post_text(entry, platform), PLATFORMS[platform]
        row = [{"text": f"{info['name']} 열기", "url": info["url"]}]
        if len(text) <= COPY_BUTTON_MAX:
            row.insert(0, {"text": "글 복사", "copy_text": {"text": text}})
        # 길게 눌러 그대로 복사할 수 있도록 메시지에는 글만 담는다
        send_text(text, [row])


def get_updates(offset: int, wait: int = 0) -> list[dict]:
    """wait 초 동안 새 응답을 기다린다 (요청 제한 시간 60초보다 짧아야 한다)."""
    return _call("getUpdates", offset=offset, timeout=wait,
                 allowed_updates=json.dumps(["callback_query", "message"]))


def answer(callback_id: str, text: str) -> None:
    # 오래된 버튼 응답은 텔레그램이 거절하지만, 승인 처리는 계속해야 한다
    try:
        _call("answerCallbackQuery", callback_query_id=callback_id, text=text)
    except RuntimeError as e:
        print(f"[telegram] 버튼 응답 표시 실패: {e}")


def clear_buttons(message_id: int) -> None:
    try:
        _call("editMessageReplyMarkup", chat_id=env("TELEGRAM_CHAT_ID"), message_id=message_id,
              reply_markup=json.dumps({"inline_keyboard": []}))
    except RuntimeError:
        pass
