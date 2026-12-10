"""게시 이력, 승인 대기 목록, 텔레그램 offset 을 data/state.json 에 저장한다.
GitHub Actions 에서는 매 실행 후 이 파일을 커밋해서 다음 실행으로 넘긴다."""
import json
import time

from .config import DATA_DIR, DEFAULT_ACCOUNT

STATE_FILE = DATA_DIR / "state.json"
REJECTED_KEEP = 30


def load() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"tg_offset": 0, "pending": {}, "posted": [], "rejected": []}


def save(state: dict) -> None:
    DATA_DIR.mkdir(exist_ok=True)
    state["posted"] = state["posted"][-300:]
    state["rejected"] = state.get("rejected", [])[-REJECTED_KEEP:]
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def _of(entries: list[dict], account: str) -> list[dict]:
    return [e for e in entries if e.get("account", DEFAULT_ACCOUNT) == account]


def posted_links(state: dict, account: str = DEFAULT_ACCOUNT) -> set[str]:
    links = set()
    for p in _of(state["posted"] + list(state["pending"].values()), account):
        links.update(p.get("links", []))
    return links


def recent_titles(state: dict, account: str = DEFAULT_ACCOUNT, n: int = 40) -> list[str]:
    entries = _of(state["posted"], account)[-n:] + _of(list(state["pending"].values()), account)
    return [p["story"] for p in entries if p.get("story")]


def mark_posted(state: dict, card_id: str, result: dict) -> None:
    card = state["pending"].pop(card_id)
    card.update(result, posted_at=int(time.time()))
    state["posted"].append(card)


def mark_rejected(state: dict, card_id: str) -> None:
    """버린 카드는 제목만 남겨 다음 글쓰기에서 피할 방향으로 쓴다."""
    card = state["pending"].pop(card_id)
    state.setdefault("rejected", []).append({
        "account": card.get("account", DEFAULT_ACCOUNT),
        "story": card.get("story", ""),
        "headline": card["card"].get("headline", ""),
        "at": int(time.time()),
    })


def taste(state: dict, account: str = DEFAULT_ACCOUNT, n: int = 3) -> tuple[list[dict], list[dict]]:
    """운영자가 승인해서 올린 최근 카드 n 개와 버린 카드들.
    승인 없이 자동 게시된 카드(auto)는 운영자가 고른 것이 아니라서 뺀다."""
    if n <= 0:
        return [], []
    liked = [e for e in _of(state["posted"], account) if e.get("card") and not e.get("auto")][-n:]
    rejected = _of(state.get("rejected", []), account)[-10:]
    return liked, rejected
