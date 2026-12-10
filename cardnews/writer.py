"""Claude 로 (1) 오늘 가장 화제인 뉴스를 고르고 (2) 한국어 카드 문구와 설명글을 쓴다.

config.yaml 의 llm 값에 따라 두 가지 방식으로 Claude 를 부른다.
- claude-code: Claude Code CLI (`claude -p`) + 구독 토큰 → 추가 비용 없음, 구독 사용량을 씀
- api:         Claude API + ANTHROPIC_API_KEY → 사용량만큼 과금
"""
import base64
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import checks
from .config import env

_client = None


def client():
    global _client
    if _client is None:
        import anthropic
        _client = anthropic.Anthropic(api_key=env("ANTHROPIC_API_KEY", required=True))
    return _client


def _claude_bin() -> str:
    path = shutil.which("claude")
    if not path:
        raise RuntimeError("claude CLI 가 없습니다: npm install -g @anthropic-ai/claude-code")
    # Windows 의 npm 은 .cmd 래퍼를 깔아서 줄바꿈이 든 인자가 깨진다 → 실제 실행 파일을 직접 부른다
    if path.lower().endswith(".cmd"):
        exe = Path(path).parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
        if exe.exists():
            return str(exe)
    return path


def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "object",
        "properties": props,
        "required": required if required is not None else list(props),
        "additionalProperties": False,
    }


STR = {"type": "string"}
INT = {"type": "integer"}
BOOL = {"type": "boolean"}


# 사실 확인용 웹 검색 도구 (claude-code 방식에서만 쓴다)
WEB_TOOLS = ("WebSearch", "WebFetch")


def _ask(cfg: dict, system: str, text: str, schema: dict,
         images: list[bytes] | None = None, max_tokens: int = 16000, web: bool = False) -> dict:
    """web=True 면 Claude 가 웹 검색으로 사실을 확인하면서 쓴다."""
    if cfg.get("llm", "claude-code") == "api":
        if web:
            text += "\n\n(웹 검색을 쓸 수 없습니다. 확인하지 못한 사실은 단정하지 말고 확인 필요 항목에 적으세요.)"
        return _ask_api(cfg, system, text, schema, images, max_tokens)
    return _ask_cli(cfg, system, text, schema, images, web)


def _ask_cli(cfg: dict, system: str, text: str, schema: dict, images: list[bytes] | None, web: bool = False) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        tools = ",".join(WEB_TOOLS) if web else ""
        if images:
            # CLI 에는 이미지를 직접 못 넘기므로 파일로 저장하고 Read 도구로 보게 한다
            names = []
            for i, data in enumerate(images):
                (Path(tmp) / f"{i}.jpg").write_bytes(data)
                names.append(f"./{i}.jpg")
            text += "\n\n후보 이미지 파일 (Read 도구로 모두 열어서 보고 판단하세요): " + ", ".join(names)
            tools = ",".join(filter(None, [tools, "Read"]))

        cmd = [
            _claude_bin(), "-p",
            "--output-format", "json",
            "--json-schema", json.dumps(schema, ensure_ascii=False),
            "--system-prompt", system,
            "--tools", tools,
            "--no-session-persistence",
        ]
        if tools:
            cmd += ["--allowedTools", tools]
        if cfg.get("cli_model"):
            cmd += ["--model", cfg["cli_model"]]
        if cfg.get("effort"):
            cmd += ["--effort", cfg["effort"]]

        proc = subprocess.run(cmd, input=text, capture_output=True, text=True,
                              encoding="utf-8", cwd=tmp, timeout=1500 if web else 900)

    try:
        result = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(f"claude CLI 실행 실패 (exit {proc.returncode}): {proc.stderr[-1000:] or proc.stdout[-1000:]}")
    if result.get("is_error") or "structured_output" not in result:
        raise RuntimeError(f"claude CLI 오류: {result.get('result')}")
    return result["structured_output"]


def _ask_api(cfg: dict, system: str, text: str, schema: dict,
             images: list[bytes] | None, max_tokens: int) -> dict:
    content = [{"type": "text", "text": text}]
    for data in images or []:
        content.append({
            "type": "image",
            "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(data).decode()},
        })
    response = client().beta.messages.create(
        model=cfg.get("model", "claude-opus-5-5"),
        max_tokens=max_tokens,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={
            "effort": cfg.get("effort", "medium"),
            "format": {"type": "json_schema", "schema": schema},
        },
        system=system,
        messages=[{"role": "user", "content": content}],
    )
    if response.stop_reason == "refusal":
        raise RuntimeError(f"Claude 가 요청을 거절했습니다: {response.stop_details}")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("응답이 max_tokens 에서 잘렸습니다")
    text = next(b.text for b in response.content if b.type == "text")
    return json.loads(text)


# ── 운영자 취향: 승인한 카드와 버린 카드 ───────────────────

def _cut(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "…"


def taste_text(liked: list[dict], rejected: list[dict]) -> str:
    """승인해서 올린 카드를 문체 참고자료로, 버린 카드 제목을 피할 방향으로 프롬프트 끝에 붙인다."""
    parts = []
    if liked:
        lines = ["운영자가 승인해서 실제로 올린 최근 카드입니다. 제목 길이, 말투, 설명글 구성, 스레드 말투를 맞추는 참고로만 쓰세요.",
                 "내용과 문장을 베끼지 마세요. 예시에 나온 사실은 이번 카드에 쓰지 마세요."]
        for i, e in enumerate(liked, 1):
            card = e["card"]
            lines.append(f"[예시 {i}] 제목: {card.get('headline', '')} / 부제: {card.get('subheadline', '')}")
            if card.get("items"):
                lines.append("  항목: " + " / ".join(it.get("heading", "") for it in card["items"]))
            lines.append(f"  설명글 앞부분: {_cut(card.get('caption_body') or e.get('caption', ''), 300)}")
            lines.append(f"  스레드: {_cut(card.get('threads_text') or e.get('threads_text', ''), 200)}")
        parts.append("\n".join(lines))
    if rejected:
        parts.append("운영자가 버린 카드 제목입니다. 비슷한 제목 방향이나 각도는 피하세요:\n"
                     + "\n".join(f"- {r['headline'] or r['story']}" for r in rejected))
    return ("\n\n" + "\n\n".join(parts)) if parts else ""


def rejected_stories(rejected: list[dict]) -> str:
    """소재 고르기용: 운영자가 버린 소재 목록."""
    stories = [r["story"] for r in rejected if r.get("story")]
    if not stories:
        return ""
    return "\n\n운영자가 버린 소재 (비슷한 소재는 우선순위를 낮추세요):\n" + "\n".join(f"- {t}" for t in stories)


# ── 1단계: 뉴스 선정 ─────────────────────────────────────

SELECT_SYSTEM = """당신은 한국 인스타그램/스레드 '해외 화제 뉴스' 계정의 편집장입니다.
여러 외신의 최근 헤드라인 목록을 보고, 오늘 한 장의 카드뉴스로 만들 뉴스 1건을 고릅니다.

선정 기준 (중요한 순서):
1. 이미 '터진' 뉴스: 여러 매체가 동시에 다루고 있거나 Reddit 추천수가 높은 것
2. 한국 독자가 흥미를 느낄 만한 것 (놀랍다, 신기하다, 생활에 영향이 있다, 대화거리가 된다)
3. 한 장의 카드와 설명글로 이해할 수 있는 것
4. 최근 게시한 뉴스와 같은 사건이 아닌 것

피할 것: 한국 국내 뉴스(이미 한국어 보도가 충분함), 사실 확인이 안 된 루머,
추측성 단독 보도, 선정적이거나 잔혹한 묘사가 중심인 사건.
적당한 뉴스가 없으면 skip 을 true 로 하세요."""

SELECT_SCHEMA = _obj({
    "skip": BOOL,
    "story": {**STR, "description": "선정한 사건을 한 줄로 (한국어)"},
    "related": {"type": "array", "items": INT, "description": "이 사건을 다룬 헤드라인 번호들, 화제도 높은 순"},
    "why": {**STR, "description": "선정 이유 (한국어, 한두 문장)"},
})


def select_story(cfg: dict, items: list[dict], recent: list[str], avoid: str = "") -> dict:
    lines = []
    for it in items:
        extra = f" [▲{it['score']} 💬{it['comments']}]" if "score" in it else ""
        lines.append(f"#{it['i']} ({it['source']}){extra} {it['title']} — {it['summary']}")
    content = (
        "최근 게시한 뉴스 (중복 금지):\n"
        + ("\n".join(f"- {t}" for t in recent) or "- (없음)")
        + avoid
        + "\n\n헤드라인 목록:\n"
        + "\n".join(lines)
    )
    return _ask(cfg, SELECT_SYSTEM, content, SELECT_SCHEMA, max_tokens=4000)


# ── 2단계: 카드 문구 + 설명글 작성 ─────────────────────────

SECTION_GUIDE = "\n".join(
    f"  {kind}: " + " / ".join(f"📌 {s}" for s in sections) for kind, sections in checks.STORY_SECTIONS.items()
)

WRITE_SYSTEM = f"""당신은 한국 인스타그램/스레드 '해외 화제 뉴스' 계정의 에디터입니다.
같은 사건을 다룬 외신 기사 여러 개를 읽고, 한국 독자용 카드뉴스 1장과 설명글을 씁니다.

반드시 지킬 것:
- 원문을 번역해서 옮기지 말고, 확인된 사실을 바탕으로 당신의 문장으로 새로 정리하세요.
  원문 문장을 그대로 인용하는 것은 짧은 발언 인용(따옴표) 정도만 허용됩니다.
- 기사들 사이에 내용이 다르거나 확인되지 않은 부분은 단정하지 말고 "~로 알려졌다", "~라고 밝혔다"처럼 쓰세요.
  기사에 안 나온 내용을 "발표되지 않았다", "없다"로 단정하지 마세요. 기사에서 확인하지 못했을 뿐일 수 있습니다.
- 숫자, 이름, 날짜는 원문 그대로 정확히. 외국 인명/지명은 국립국어원 외래어 표기법을 따르세요.
  원문 숫자로 직접 계산한 값(예: 몇 년 만에)을 썼다면 fact_notes 에 적으세요.
- 자극적인 낚시 제목 금지. 흥미롭되 사실에 맞게. "충격", "경악", "발칵", "이것", "그 이유", "알고 보니", "결국"처럼
  감정을 부풀리거나 핵심을 숨기는 표현 대신 무슨 일이 있었는지를 제목에 직접 쓰세요.
- 사람들의 반응은 기사에 실제로 나온 것만 쓰세요. 없으면 쓰지 마세요. 출처 없는 "누리꾼 반응"을 지어내면 안 됩니다.
- 설명글은 존댓말이 아닌 뉴스체 (~했다, ~이다)로 쓰세요. 마지막 한 줄은 정말 대화거리가 될 때만 독자에게 묻는
  질문으로 끝내고, 억지로 넣지 마세요. 스레드 글의 말투는 threads_text 안내를 따르세요.

필드 안내:
- story_type: 사건 / 인물 / 정책 / 연구 / 기타 중 이 뉴스의 중심에 가장 가까운 것.
- headline_candidates: 제목 후보 5개. 아래 다섯 짜임으로 하나씩 쓰세요. 같은 짜임에서 단어만 바꾼 후보는 하나로 칩니다.
  질문형(독자가 궁금해할 질문. 답의 실마리가 되는 핵심 사실은 제목에 남기세요) / 숫자형(기사의 숫자를 앞에) /
  반전형(흔한 생각과 다른 사실. 기사에 근거가 있을 때만) / 비교형(전과 후, A와 B) /
  나랑 연결형(한국 독자의 일상·돈·시간과 이어지는 점. 기사에서 확인될 때만).
  사실에 맞지 않는 짜임은 억지로 쓰지 말고 다른 각도(결과, 기록, 갈등, 앞으로 등)로 바꾸세요.
  각각 headline 과 같은 글자 수 제한을 지킵니다.
- headline: 후보 중 사실에 충실하면서 가장 궁금해지는 1개. 카드 메인 제목. 띄어쓰기 포함 30자 이내. 줄바꿈이 필요하면 \\n 을 한 번만.
- subheadline: 제목 아래 한 줄 설명. 45자 이내.
- tag: 지역/분야 태그 2~6자 (예: "미국", "유럽", "우주", "기후")
- caption_body: 인스타그램 설명글 본문. 900~1400자. 첫 줄 훅(핵심 사실을 담은 한 문장) / 빈 줄 / story_type 별 소제목:
{SECTION_GUIDE}
  기타: 내용에 맞는 📌 소제목 3~4개를 직접 정하세요.
  고른 story_type 의 소제목을 글자 그대로 쓰세요. 기사에 내용이 없는 소제목은 빼고, 각 소제목 아래 2~4문장으로 쓰세요.
  '왜 중요한가', '왜 화제인가'는 기록이나 경력을 나열하지 말고 "그래서 무엇이 달라지나"에 답하세요.
  기록과 경력은 '어떤 사람인가'에 쓰세요. 한국과의 관련성은 기사에서 확인될 때만 언급하세요.
  출처와 해시태그는 넣지 마세요 (코드가 자동으로 붙입니다).
- threads_text: 스레드용 글. 3~5줄, 200자 이내. 한 줄에 한 문장씩 쓰고 줄바꿈으로 나누세요.
  설명글을 줄이지 말고 친구에게 말하듯 짧은 반말(~했대, ~래)로 새로 쓰세요. 핵심만 남기고 배경 설명은 빼세요.
  첫 줄은 훅입니다. 가장 놀라운 사실을 넣되, 사실을 부풀리지 마세요. ㅋㅋ, ㄷㄷ 같은 초성체는 쓰지 마세요.
  출처와 링크는 넣지 마세요 (코드가 자동으로 붙입니다).
- hashtags: 한국어 해시태그 5개 이하 (# 없이)
- image_queries: Wikimedia Commons 에서 찾을 영어 검색어 3개. 사건 현장 사진은 없으니
  관련 인물 이름, 장소/랜드마크, 사물처럼 자유 라이선스 사진이 있을 법한 것으로.
- ai_image_prompt: 적당한 사진이 없을 때 쓸 AI 이미지 프롬프트 (영어). 사건을 상징하는
  에디토리얼 일러스트 스타일. 실존 인물 얼굴, 글자, 로고, 실사 보도사진처럼 보이는 연출 금지.
- sensitive: 사망·재난·전쟁 피해·범죄 피해자 등 신중해야 하는 뉴스면 true
- fact_notes: 기사들끼리 엇갈리거나 불확실한 점 (없으면 빈 문자열). 승인자에게 보여줍니다."""

WRITE_SCHEMA = _obj({
    "story_type": {**STR, "enum": [*checks.STORY_SECTIONS, "기타"]},
    "headline_candidates": {"type": "array", "items": STR},
    "headline": STR,
    "subheadline": STR,
    "tag": STR,
    "caption_body": STR,
    "threads_text": STR,
    "hashtags": {"type": "array", "items": STR},
    "image_queries": {"type": "array", "items": STR},
    "ai_image_prompt": STR,
    "sensitive": BOOL,
    "fact_notes": STR,
})


def write_card(cfg: dict, story: str, articles: list[dict], taste: str = "") -> dict:
    parts = [f"사건: {story}\n"]
    for a in articles:
        body = a["text"] or f"(본문 추출 실패, 요약만) {a['summary']}"
        parts.append(f"=== {a['source']}: {a['title']}\n{body}\n")
    text = "\n".join(parts) + taste
    card = _ask(cfg, WRITE_SYSTEM, text, WRITE_SCHEMA)

    problems = checks.check_card(card)
    if problems:
        print(f"[writer] 다시 작성: {problems}")
        retry = (
            f"{text}\n\n아래 초안의 문제만 고쳐서 다시 작성하세요.\n"
            f"초안: {json.dumps(card, ensure_ascii=False)}\n\n고칠 점:\n" + "\n".join(f"- {p}" for p in problems)
        )
        try:
            card = _ask(cfg, WRITE_SYSTEM, retry, WRITE_SCHEMA)
        except RuntimeError as e:  # 사용량 한도 등으로 실패해도 첫 초안은 살리고 승인자에게 경고한다
            print(f"[writer] 다시 작성 실패, 첫 초안 사용: {e}")

    card["warnings"] = checks.check_card(card)
    numbers = checks.unverified_numbers(card, articles)
    if numbers:
        card["warnings"].append(f"원문에서 못 찾은 숫자: {', '.join(numbers)}")
    print(f"[writer] 유형: {card['story_type']}, 경고: {card['warnings'] or '없음'}")
    return card


# ── 3단계: 후보 사진 중 고르기 (이미지 보고 판단) ─────────────

PICK_SYSTEM = """뉴스 카드뉴스의 대표 이미지로 쓸 '자료사진'을 고릅니다.
후보 사진들을 보고 뉴스와 가장 관련 있고 보기 좋은 1장을 고르세요.
기준: 뉴스 주제와 직접 관련 / 사진이 선명함 / 오해를 부르지 않음
(다른 사건 현장처럼 보이거나, 무관한 인물이 크게 나오는 사진은 안 됨).
지도·도표·문서 스캔·로고는 피하세요. 마땅한 게 없으면 -1."""

PICK_SCHEMA = _obj({"index": INT, "reason": STR})


def pick_image(cfg: dict, card: dict, candidates: list[dict]) -> int:
    text = (
        f"뉴스 제목: {card['headline']}\n부제: {card['subheadline']}\n\n"
        f"후보 {len(candidates)}장 (번호는 이미지 순서와 같음):\n"
        + "\n".join(f"[{i}] {c['title']}" for i, c in enumerate(candidates))
    )
    result = _ask(cfg, PICK_SYSTEM, text, PICK_SCHEMA,
                  images=[c["preview"] for c in candidates], max_tokens=2000)
    print(f"[writer] 사진 선택: {result['index']} ({result['reason']})")
    idx = result["index"]
    return idx if 0 <= idx < len(candidates) else -1
