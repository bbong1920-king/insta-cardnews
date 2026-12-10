"""
사용법
  python -m cardnews draft [계정]   카드 생성 → 승인 요청 (계정을 빼면 ko. 예: draft ja)
  python -m cardnews poll           텔레그램 버튼 응답 처리 + 승인된 카드 게시 (한 번 확인)
  python -m cardnews wait           버튼 응답을 기다렸다가 바로 게시 (approval_wait_minutes 동안)
  python -m cardnews page           직접 올릴 카드와 글을 모은 1분 올리기 페이지 열기
  python -m cardnews list           카드별 게시 현황
  python -m cardnews done ID [플랫폼]  직접 올린 카드를 게시 완료로 표시 (플랫폼을 빼면 전부)
  python -m cardnews check          플랫폼 연결 상태 확인 (게시하지 않음)
  python -m cardnews sample [계정]  API 키 없이 디자인 확인용 샘플 카드 만들기
  python -m cardnews chat-id        텔레그램 chat id 확인
  python -m cardnews refresh-tokens [계정]  인스타/스레드 장기 토큰 연장
  poll, wait, page, list, done, check 는 모든 계정의 카드를 함께 다룬다
"""
import os
import re
import sys
import time
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from . import article, checks, connections, guide, images, manual, publish, render, sources, state, telegram, writer
from .config import DEFAULT_ACCOUNT, OUTPUT_DIR, ROOT, entry_config, env, load_config

KST = timezone(timedelta(hours=9))
IG_CAPTION_MAX = 2200
THREADS_MAX = 500
MANUAL = "직접 올리기"


def clip_text(text: str, limit: int) -> str:
    """글자 수를 넘으면 문장 끝에서 자른다. 숫자의 소수점은 문장 끝으로 보지 않는다."""
    if len(text) <= limit:
        return text
    ends = [m.end() for m in re.finditer(r"[.?!](?=\s)|\n", text[:limit + 1])]
    return text[:ends[-1] if ends else limit].rstrip()


def build_captions(cfg: dict, card: dict, source_names: list[str], links: list[str], image: dict) -> tuple[str, str]:
    tags = " ".join("#" + t.lstrip("#").replace(" ", "") for t in card["hashtags"][:5])
    footer = [f"📰 출처: {', '.join(source_names)}"]
    if image.get("caption_credit"):
        footer.append(f"🖼 {image['caption_credit']}")
    footer_text = "\n".join(footer) + "\n\n" + tags
    body = clip_text(card["caption_body"], IG_CAPTION_MAX - len(footer_text) - 4)
    caption = f"{body}\n\n{footer_text}"

    th_footer = f"\n\n출처: {source_names[0]}" + (" 외" if len(source_names) > 1 else "")
    if links and cfg.get("threads", {}).get("include_link", False):
        th_footer += f"\n{links[0]}"
    threads_text = clip_text(card["threads_text"], THREADS_MAX - len(th_footer)) + th_footer
    return caption, threads_text


def public_url(cfg: dict, rel_path: str) -> str:
    base = cfg.get("public_base_url") or ""
    if not base:
        repo, branch = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_REF_NAME", "main")
        if not repo:
            raise RuntimeError("공개 이미지 URL 을 만들 수 없습니다 (GitHub Actions 밖에서는 public_base_url 설정 필요)")
        base = f"https://raw.githubusercontent.com/{repo}/{branch}"
    return f"{base.rstrip('/')}/{rel_path}"


def expire_pending(cfg: dict, st: dict) -> None:
    limit = cfg.get("pending_expire_hours", 24) * 3600
    for card_id, entry in list(st["pending"].items()):
        if entry["status"] in ("waiting", "manual") and time.time() - entry["created"] > limit:
            print(f"[main] {card_id} 승인 시간 초과로 폐기")
            if entry.get("tg_message_id") and telegram.enabled():
                telegram.clear_buttons(entry["tg_message_id"])
            del st["pending"][card_id]


# ── draft ────────────────────────────────────────────────

def new_card_id(cfg: dict) -> str:
    stamp = datetime.now(KST).strftime("%Y%m%d-%H%M")
    return stamp if cfg["account"] == DEFAULT_ACCOUNT else f"{cfg['account']}-{stamp}"


def save_draft(cfg: dict, st: dict, entry: dict) -> None:
    """승인 요청을 보내고 대기열에 넣는다."""
    entry.update(account=cfg["account"], label=cfg["label"], created=int(time.time()), attempts=0)
    needs_approval = cfg.get("approval", True) or entry["card"]["sensitive"]
    entry["status"] = "waiting" if needs_approval else "approved"
    entry["auto"] = not needs_approval  # 운영자가 고르지 않은 카드는 글쓰기 참고자료에서 뺀다
    if telegram.enabled():
        entry["tg_message_id"] = telegram.send_preview(entry, needs_approval)
    elif needs_approval:
        print("[draft] 텔레그램이 없어 승인 요청을 보내지 못했습니다. PC 에서 카드올리기.bat 으로 직접 올릴 수 있습니다")
    st["pending"][entry["id"]] = entry
    state.save(st)


def cmd_draft(cfg: dict) -> None:
    if cfg.get("mode", "news") == "guide":
        return cmd_draft_guide(cfg)
    st = state.load()
    expire_pending(cfg, st)

    items = sources.collect(cfg, state.posted_links(st, cfg["account"]))
    if not items:
        print("[draft] 수집된 헤드라인이 없습니다")
        return state.save(st)

    liked, rejected = state.taste(st, cfg["account"], cfg.get("taste_examples", 3))
    pick = writer.select_story(cfg, items, state.recent_titles(st, cfg["account"]), writer.rejected_stories(rejected))
    if pick["skip"] or not pick["related"]:
        print(f"[draft] 오늘은 건너뜀: {pick['why']}")
        return state.save(st)
    print(f"[draft] 선정: {pick['story']} ({pick['why']})")

    related = [items[i] for i in pick["related"] if 0 <= i < len(items)][:4]
    articles = []
    for it in related:
        if it["source"].startswith("Reddit"):
            # Reddit 항목은 링크된 원문 매체에서 본문을 가져온다
            it = {**it, "source": it["link"].split("/")[2].removeprefix("www.")}
        articles.append({**it, "text": article.fetch_text(it["link"])})

    card = writer.write_card(cfg, pick["story"], articles, writer.taste_text(liked, rejected))
    print(f"[draft] 제목: {card['headline']}")

    card_id = new_card_id(cfg)
    OUTPUT_DIR.mkdir(exist_ok=True)
    image = images.get_image(cfg, card, OUTPUT_DIR / f"{card_id}-src.jpg")

    source_names = list(dict.fromkeys(a["source"] for a in articles))
    out = render.render(render.build_html(cfg, card, image, source_names), OUTPUT_DIR / f"{card_id}.jpg")
    links = [a["link"] for a in articles]
    caption, threads_text = build_captions(cfg, card, source_names, links, image)

    save_draft(cfg, st, {
        "id": card_id,
        "story": pick["story"],
        "links": links,
        "sources": source_names,
        "card": card,
        "caption": caption,
        "threads_text": threads_text,
        "image_path": out.relative_to(ROOT).as_posix(),
    })
    print(f"\n[draft] 카드: {out}\n\n{caption}\n\n--- 스레드 ---\n{threads_text}")


def build_guide_captions(cfg: dict, card: dict, image: dict, as_of: str) -> tuple[str, str]:
    tags = " ".join("#" + t.lstrip("#").replace(" ", "") for t in card["hashtags"][:3])
    footer = [f"📅 {as_of}の情報です"]
    if card["sources"]:
        footer.append("📚 出典: " + " / ".join(s["name"] for s in card["sources"][:4]))
    if image.get("caption_credit"):
        footer.append(f"📷 {image['caption_credit']}")
    footer_text = "\n".join(footer) + "\n\n" + tags
    caption = clip_text(card["caption_body"], IG_CAPTION_MAX - len(footer_text) - 4) + "\n\n" + footer_text

    threads_cfg = cfg.get("threads", {})
    affiliate = threads_cfg.get("affiliate_line", "")
    # 제휴 링크를 붙이면 광고 표시를 본문 맨 앞에 둔다 (일본 ステマ規制, 한국 공정위 지침)
    th_header = f"{threads_cfg.get('affiliate_disclosure') or '#PR'}\n" if affiliate else ""
    th_footer = f"\n\n{affiliate}" if affiliate else ""
    body = clip_text(card["threads_text"], THREADS_MAX - len(th_header) - len(th_footer))
    return caption, th_header + body + th_footer


def cmd_draft_guide(cfg: dict) -> None:
    """일본인 대상 한국 여행·생활 정보 슬라이드 카드."""
    st = state.load()
    expire_pending(cfg, st)

    liked, rejected = state.taste(st, cfg["account"], cfg.get("taste_examples", 3))
    topic = guide.pick_topic(cfg, state.recent_titles(st, cfg["account"]), writer.rejected_stories(rejected))
    print(f"[draft] 소재: {topic['topic_ko']} ({topic['why']})")
    card = guide.write_guide(cfg, topic, writer.taste_text(liked, rejected))
    print(f"[draft] 제목: {card['title']}")

    card_id = new_card_id(cfg)
    OUTPUT_DIR.mkdir(exist_ok=True)
    image = images.get_image(cfg, card, OUTPUT_DIR / f"{card_id}-src.jpg")
    as_of = guide.as_of()
    page, count = render.build_slides_html(cfg, card, image, as_of)
    outs = render.render_slides(page, count, OUTPUT_DIR / card_id)
    caption, threads_text = build_guide_captions(cfg, card, image, as_of)

    paths = [o.relative_to(ROOT).as_posix() for o in outs]
    save_draft(cfg, st, {
        "id": card_id,
        "story": topic["topic_ko"],
        "links": [s["url"] for s in card["sources"]],
        "sources": [s["name"] for s in card["sources"]],
        "card": card,
        "caption": caption,
        "threads_text": threads_text,
        "image_path": paths[0],
        "image_paths": paths,
    })
    print(f"\n[draft] 슬라이드 {len(outs)}장: {outs[0].parent}\n\n{caption}\n\n--- 스레드 ---\n{threads_text}")


# ── poll ─────────────────────────────────────────────────

def handle_telegram(st: dict, wait: int = 0) -> None:
    chat_id = str(env("TELEGRAM_CHAT_ID"))
    for upd in telegram.get_updates(st.get("tg_offset", 0), wait):
        st["tg_offset"] = upd["update_id"] + 1
        cq = upd.get("callback_query")
        if not cq or str(cq["message"]["chat"]["id"]) != chat_id:
            continue
        action, _, card_id = cq.get("data", "").partition(":")
        entry = st["pending"].get(card_id)
        if not entry or entry["status"] != "waiting":
            telegram.answer(cq["id"], "이미 처리됐거나 만료된 카드입니다")
            continue
        if action == "approve":
            entry["status"] = "approved"
            telegram.answer(cq["id"], "승인! 곧 게시합니다")
        elif action == "reject":
            state.mark_rejected(st, card_id)
            telegram.answer(cq["id"], "버렸습니다")
        telegram.clear_buttons(cq["message"]["message_id"])


def publish_to(cfg: dict, entry: dict, platform: str) -> str:
    urls = [public_url(cfg, p) for p in publish.image_paths(entry)]
    text = publish.post_text(entry, platform)
    if platform == "instagram":
        return publish.instagram(cfg, urls, text)
    if platform == "facebook":
        return publish.facebook(cfg, urls[0], text)  # 페이스북은 표지만 올린다
    with_image = cfg.get("threads", {}).get("with_image", True)
    return publish.threads(urls if with_image else [], text)


def publish_approved(cfg: dict, st: dict) -> None:
    """연결된 플랫폼에는 게시하고, 연결되지 않은 플랫폼은 직접 올리기로 넘긴다."""
    for card_id, entry in list(st["pending"].items()):
        if entry["status"] != "approved":
            continue
        cfg = entry_config(cfg, entry)  # 카드를 만든 계정의 설정과 토큰으로 올린다
        done = entry.setdefault("published", {})
        try:
            left = manual.remaining(cfg, entry)
            by_hand = [p for p in left if not publish.connected(p)]
            for platform in left:
                if platform not in by_hand:
                    done[platform] = publish_to(cfg, entry, platform)
            if by_hand and not telegram.enabled():
                entry["status"] = "manual"
                print(f"[poll] {card_id} 는 카드올리기.bat 으로 직접 올려 주세요: {', '.join(by_hand)}")
                continue
            if by_hand:
                telegram.send_manual(entry, by_hand)
                done.update(dict.fromkeys(by_hand, MANUAL))
        except Exception as e:  # noqa: BLE001 - 어떤 실패든 텔레그램으로 알리고 다음 실행에서 재시도
            entry["attempts"] += 1
            msg = f"❌ {card_id} 게시 실패 ({entry['attempts']}/3): {e}"
            print(msg)
            if entry["attempts"] >= 3:
                entry["status"] = "failed"
                msg += "\n3번 실패해서 중단합니다."
            if telegram.enabled():
                telegram.send_text(msg[:4000])
            continue
        state.mark_posted(st, card_id, {})
        links = "\n".join(f"{k}: {v}" for k, v in done.items())
        print(f"[poll] 처리 완료 {card_id}\n{links}")
        if telegram.enabled() and any(v != MANUAL for v in done.values()):
            telegram.send_text(f"✅ 게시 완료 · [{entry.get('label', '')}] {entry['story']}\n{links}")


def cmd_poll(cfg: dict) -> None:
    st = state.load()
    if telegram.enabled():
        handle_telegram(st)
    publish_approved(cfg, st)
    expire_pending(cfg, st)
    state.save(st)


def _cards_with_status(st: dict, status: str) -> list[dict]:
    return [e for e in st["pending"].values() if e["status"] == status]


def _waiting_on_buttons(st: dict) -> list[dict]:
    # 텔레그램 없이 만든 카드에는 누를 버튼이 없으므로 기다리지 않는다
    return [e for e in _cards_with_status(st, "waiting") if e.get("tg_message_id")]


def cmd_wait(cfg: dict) -> None:
    """카드를 만든 작업 안에서 버튼 응답을 기다렸다가 바로 게시한다.

    GitHub 예약 실행은 몇 시간씩 늦을 수 있어 poll 예약만으로는 승인 후 게시가 늦어진다.
    """
    minutes = cfg.get("approval_wait_minutes", 40)
    deadline = time.time() + minutes * 60
    st = state.load()
    use_telegram = telegram.enabled()
    while True:
        if use_telegram:
            wait = int(min(30, max(0, deadline - time.time()))) if _waiting_on_buttons(st) else 0
            try:
                handle_telegram(st, wait)
            except (RuntimeError, requests.RequestException, ValueError) as e:
                print(f"[wait] 텔레그램 확인 실패, 다시 시도: {e}")
                time.sleep(5)
        publish_approved(cfg, st)
        state.save(st)

        if not use_telegram or not (_waiting_on_buttons(st) or _cards_with_status(st, "approved")):
            break
        if time.time() >= deadline:
            if _waiting_on_buttons(st):
                telegram.send_text(
                    f"⏰ {minutes}분 동안 응답이 없어 대기를 끝냈습니다. "
                    "지금 누르면 게시까지 몇 시간 걸릴 수 있고, 만든 지 "
                    f"{cfg.get('pending_expire_hours', 24)}시간이 지나면 카드는 폐기됩니다."
                )
            break
        if not _waiting_on_buttons(st):
            time.sleep(30)  # 게시 실패를 재시도하기 전에 잠시 기다린다

    expire_pending(cfg, st)
    state.save(st)


# ── 보조 명령 ─────────────────────────────────────────────

def cmd_page(cfg: dict) -> None:
    count = manual.build_page(cfg, state.load())
    print(f"올릴 카드 {count}장: {manual.PAGE}" if count else "지금 올릴 카드가 없습니다.")
    if count:
        webbrowser.open(manual.PAGE.as_uri())


def cmd_list(cfg: dict) -> None:
    labels = {"waiting": "승인 대기", "approved": "게시 중", "manual": "직접 올리기", "failed": "게시 실패"}
    st = state.load()
    rows = [(e, labels.get(e["status"], e["status"])) for e in st["pending"].values()]
    rows += [(e, "완료") for e in st["posted"][-10:]]
    if not rows:
        print("카드가 없습니다.")
    for entry, label in rows:
        done = ", ".join(f"{publish.PLATFORMS[p]['name']}: {v}" for p, v in entry.get("published", {}).items())
        title = checks.plain_headline(entry["card"]["headline"])
        account = f"{entry['label']} · " if entry.get("label") else ""
        print(f"{entry['id']}  [{account}{label}]  {title}" + (f"  ({done})" if done else ""))


def cmd_done(cfg: dict, args: list[str]) -> None:
    st = state.load()
    entry = st["pending"].get(args[0]) if args else None
    if entry:
        cfg = entry_config(cfg, entry)
    unknown = [p for p in args[1:] if p not in cfg["platforms"]]
    if not entry or unknown:
        print(f"플랫폼 이름을 확인하세요: {', '.join(unknown)}" if unknown else "카드 ID 를 확인하세요.")
        cmd_list(cfg)
        sys.exit(1)
    done = entry.setdefault("published", {})
    for platform in args[1:] or cfg["platforms"]:
        done.setdefault(platform, MANUAL)
    if manual.remaining(cfg, entry):
        entry["status"] = "manual"
    else:
        state.mark_posted(st, entry["id"], {})
    state.save(st)
    print(f"{entry['id']} 완료로 표시했습니다: {', '.join(publish.PLATFORMS[p]['name'] for p in done)}")


SAMPLE_GUIDE = {
    "title": "韓国の食堂で\\n困らない6選",
    "cover_sub": "初めての韓国旅行の前にチェック",
    "tag": "グルメ",
    "items": [
        {"heading": "店員さんの呼び方", "korean_text": "저기요", "reading": "チョギヨ",
         "body": "「すみません」の意味で、手を軽く挙げて呼びます。テーブルの呼び出しベルがあるお店も多いです。"},
        {"heading": "おひとりさまOKの目印", "korean_text": "1인 가능", "reading": "イリン カヌン",
         "body": "「1人でも注文できます」という意味です。入口やメニューに書かれていたら気軽に入れます。"},
        {"heading": "水やおかずはセルフも", "korean_text": "셀프", "reading": "セルプ",
         "body": "「セルフ」と書かれた場所から自分で取ります。おかずのおかわりは無料のお店が多いです。"},
        {"heading": "2人前から注文の店", "korean_text": "2인분부터", "reading": "イインブンブト",
         "body": "焼肉や鍋は2人前からの注文が多いです。1人のときは入る前に確認すると安心です。"},
        {"heading": "会計はレジで", "korean_text": "계산", "reading": "ケサン",
         "body": "食べ終わったら伝票を持ってレジへ。テーブルで払うお店は多くありません。"},
        {"heading": "持ち帰りもできる", "korean_text": "포장", "reading": "ポジャン",
         "body": "残った料理は「ポジャン ヘ ジュセヨ」で包んでもらえることがあります。"},
    ],
    "summary_tip": "迷ったら「チョギヨ」と声をかければ大丈夫です",
    "sources": [{"name": "韓国観光公社", "url": "https://japanese.visitkorea.or.kr/"}],
}


def cmd_sample(cfg: dict) -> None:
    """API 키 없이 카드 디자인만 확인한다 (Commons 사진 검색은 실제로 함)."""
    if cfg.get("mode", "news") == "guide":
        return cmd_sample_guide(cfg)
    card = {
        "headline": "아이슬란드 화산 또 폭발\n1년새 열 번째",
        "subheadline": "인근 마을 주민 대피… 블루라군도 임시 휴업",
        "tag": "유럽",
    }
    OUTPUT_DIR.mkdir(exist_ok=True)
    cands = images.search_commons("Sundhnúkur eruption Iceland", cfg["image"].get("min_width", 900))
    image = {"path": None, "credit": ""}
    if cands:
        c = cands[0]
        data = images._download(c["thumb_url"])
        if data:
            path = OUTPUT_DIR / "sample-src.jpg"
            path.write_bytes(data)
            image = {"path": path, "credit": f"자료사진 · {c['author']} / Wikimedia Commons ({c['license']})"}
    out = render.render(render.build_html(cfg, card, image, ["BBC", "Guardian", "Reuters"]),
                        OUTPUT_DIR / "sample.jpg")
    out2 = render.render(render.build_html(cfg, card, {"path": None, "credit": ""}, ["BBC"]),
                         OUTPUT_DIR / "sample-nophoto.jpg")
    print(f"샘플 카드: {out}\n사진 없는 버전: {out2}")


def cmd_sample_guide(cfg: dict) -> None:
    OUTPUT_DIR.mkdir(exist_ok=True)
    image = {"path": None, "credit": ""}
    cands = images.search_commons("Myeongdong street food Seoul", cfg["image"].get("min_width", 900))
    data = images._download(cands[0]["thumb_url"]) if cands else None
    if data:
        path = OUTPUT_DIR / f"sample-{cfg['account']}-src.jpg"
        path.write_bytes(data)
        image = {"path": path, "credit": f"写真 · {cands[0]['author']} / Wikimedia Commons ({cands[0]['license']})"}
    page, count = render.build_slides_html(cfg, SAMPLE_GUIDE, image, guide.as_of())
    outs = render.render_slides(page, count, OUTPUT_DIR / f"sample-{cfg['account']}")
    print("샘플 슬라이드:\n" + "\n".join(str(o) for o in outs))


def cmd_chat_id() -> None:
    updates = telegram._call("getUpdates")
    if not updates:
        print("먼저 텔레그램에서 내 봇에게 아무 메시지나 보낸 뒤 다시 실행하세요.")
    for u in updates:
        chat = (u.get("message") or {}).get("chat")
        if chat:
            print(f"chat id: {chat['id']}  ({chat.get('first_name') or chat.get('title')})")


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    # 계정을 받는 명령은 두 번째 값이 계정 이름이다. 나머지 명령은 모든 계정을 함께 다룬다
    account = sys.argv[2] if cmd in ("draft", "sample", "refresh-tokens") and len(sys.argv) > 2 else ""
    cfg = load_config(account)
    commands = {
        "draft": lambda: cmd_draft(cfg),
        "poll": lambda: cmd_poll(cfg),
        "wait": lambda: cmd_wait(cfg),
        "page": lambda: cmd_page(cfg),
        "list": lambda: cmd_list(cfg),
        "done": lambda: cmd_done(cfg, sys.argv[2:]),
        "check": lambda: connections.report(cfg),
        "sample": lambda: cmd_sample(cfg),
        "chat-id": cmd_chat_id,
        "refresh-tokens": lambda: publish.refresh_tokens(cfg),
    }
    if cmd not in commands:
        print(__doc__)
        sys.exit(1)
    commands[cmd]()


if __name__ == "__main__":
    main()
