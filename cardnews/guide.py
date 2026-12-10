"""일본인에게 '한국 여행·생활 정보'를 알려 주는 일본어 슬라이드 카드를 만든다.

뉴스 계정과 달리 소재는 RSS 가 아니라 config.yaml 의 topic_pool 에서 고르고,
요금·규칙 같은 사실은 Claude 가 웹 검색으로 공식 정보를 확인하면서 쓴다.
흐름: 소재 고르기 → 초안 쓰기 (점검 후 한 번 고쳐 쓰기) → 일본 매체 편집자 관점으로 검토·수정
"""
import json
from datetime import datetime, timedelta, timezone

from . import checks
from .writer import BOOL, STR, _ask, _obj

KST = timezone(timedelta(hours=9))

# ── 1단계: 소재 고르기 ──────────────────────────────────

TOPIC_SYSTEM = """당신은 일본인 대상 인스타그램 '한국 여행·생활 정보' 계정의 편집장입니다.
운영자는 한국인이고, 일본인이 한국 여행·생활에서 실제로 헷갈리는 것을 한국인의 시선으로 정확히 알려 줍니다.
오늘 슬라이드 카드 1개로 만들 소재를 고릅니다.

아래 5가지를 모두 통과하는 소재만 고르세요.
1. 일본인이 실제로 검색하거나 궁금해하는 것인가 (일본어 검색어로 떠올려 보세요)
2. 4~6개 항목의 슬라이드로 정리할 수 있는가
3. 한국인이 정확하게 설명할 수 있는가
4. 공식 자료(정부·지자체·교통공사·한국관광공사·공식 앱 안내 등)로 확인할 수 있는가
5. 다음 게시물로 이어질 수 있는가

좋은 소재: 한국에만 있는 것, 한국 간판·메뉴·앱 화면의 한글을 그대로 보여 주며 읽는 법과 뜻을 알려 줄 수 있는 것.
피할 소재:
- 일본과 똑같은 것 (팁 문화가 없다, 쓰레기통이 적다 등)
- 한국인을 일반화하는 고정관념 (빨리빨리, 나이를 묻는다 등)
- 예전엔 맞았지만 지금은 아닌 것 (예: 화장실 휴지를 휴지통에 버린다 → 2018년부터 변기에 버림)
- 최근 게시한 소재와 겹치는 것
계절(이번 달)과 연말연시·연휴 같은 시기도 고려하세요."""

TOPIC_SCHEMA = _obj({
    "topic_ko": {**STR, "description": "소재를 한국어 한 줄로 (승인자가 봄)"},
    "topic_ja": {**STR, "description": "소재를 일본어 한 줄로"},
    "search_queries_ja": {"type": "array", "items": STR, "description": "일본인이 이 소재로 검색할 일본어 검색어 2~3개"},
    "korean_angle": {**STR, "description": "한국인만 보여 줄 수 있는 점 (한국어, 예: 간판 글자, 앱 화면 문구)"},
    "why": {**STR, "description": "고른 이유 (한국어, 한두 문장)"},
})


def pick_topic(cfg: dict, recent: list[str], avoid: str = "") -> dict:
    month = datetime.now(KST).strftime("%Y년 %m월")
    pool = "\n".join(f"- {t}" for t in cfg.get("topic_pool", []))
    text = (
        f"오늘: {month}\n\n"
        "소재 후보 (여기서 고르거나, 같은 결의 더 좋은 소재를 제안해도 됩니다):\n"
        f"{pool or '- (없음)'}\n\n"
        "최근 게시한 소재 (겹치지 않게):\n" + ("\n".join(f"- {t}" for t in recent) or "- (없음)")
        + avoid
    )
    return _ask(cfg, TOPIC_SYSTEM, text, TOPIC_SCHEMA, max_tokens=4000)


# ── 2단계: 일본어 슬라이드 카드 쓰기 ──────────────────────

STYLE = """일본어 작성 규칙:
- 모든 글은 자연스러운 일본어로 씁니다. 한국어를 번역한 말투가 아니라 일본 여행 매체가 쓰는 표현으로.
  일본인이 실제로 검색하는 단어를 쓰세요 (예: 交通カード, 食堂, コンビニ, 両替).
- 여행·교통·요금 정보는 です・ます체. 단정하기 어려운 내용은 「〜の場合があります」「〜こともあります」
  「お店によって違います」처럼 씁니다. 근거 없이 「みんな」「必ず」「〜が多いです」로 일반화하지 마세요.
- 한국 간판·메뉴·앱·안내문의 한글은 번역하지 말고 korean_text 에 한글 그대로 쓰고,
  reading 에 카타카나 읽기, body 에서 뜻과 쓰는 상황을 설명합니다. 일본어로만 바꿔 쓰면 안 됩니다.
- 현지 일본인인 척하지 마세요. 운영자는 한국인입니다. 필요하면 「韓国人の私から見ると」처럼 씁니다.
- 한국인을 일반화하는 고정관념, 일본과 똑같은 내용, 예전 정보는 쓰지 마세요.
  서울에만 해당하는 규칙은 「ソウルでは」처럼 범위를 밝히세요.
- 요금·시간·규칙·숫자는 웹 검색으로 공식 자료(정부·지자체·교통공사·한국관광공사 japanese.visitkorea.or.kr,
  공식 앱·회사 안내)를 확인하고 sources 에 확인한 페이지를 넣으세요. 확인하지 못한 것은 쓰지 않거나
  단정하지 말고 fact_notes 에 적으세요. 블로그·SNS 만으로 확인한 내용은 확인된 것으로 보지 마세요.
- 자극적인 낚시 표현(衝撃, 絶対ダメ, ヤバい 등)은 쓰지 마세요."""

GUIDE_SYSTEM = f"""당신은 일본인 대상 인스타그램 '한국 여행·생활 정보' 계정의 에디터입니다.
주어진 소재로 일본어 슬라이드 카드(표지 1장 + 항목 4~6장 + 정리 1장)와 설명글을 씁니다.

{STYLE}

필드 안내:
- title: 표지 큰 제목. 22자 이내, 한눈에 읽히게. 줄바꿈이 필요하면 \\n 을 한 번만.
  항목을 나열하는 소재면 「〜○選」 형식 (○ 은 items 개수와 같게). 예: 「韓国の食堂で困らない6選」
- title_candidates: 서로 다른 각도의 제목 후보 3개 (같은 글자 수 제한).
- cover_sub: 제목 아래 한 줄. 32자 이내. 누가 언제 쓰는 정보인지. 예: 「初めての韓国旅行の前に」
- tag: 분야 태그 2~6자 (예: 交通, グルメ, カフェ, コンビニ, 生活, 買い物, アプリ)
- items: 4~6개. 각 항목:
  - heading: 18자 이내의 소제목
  - korean_text: 실제 간판·메뉴·안내문·앱에 쓰인 한글 (12자 이내). 해당 없으면 빈 문자열.
  - reading: korean_text 의 카타카나 읽기. korean_text 가 없으면 빈 문자열.
  - body: 2~3문장, 95자 이내. 무엇을 어떻게 하면 되는지 구체적으로.
- summary_tip: 정리 슬라이드의 한 줄 팁 (40자 이내).
- caption_body: 인스타그램 설명글 (250~1600자).
  첫 줄은 '더 보기'로 접히기 전에 보이는 한 문장입니다. 먼저 두 종류로 3개씩 떠올리세요:
  A 정보형(무엇을 알게 되는지, 예: 「韓国の食堂で店員さんを呼ぶときは「チョギヨ」です」),
  B 상황·질문형(보는 사람이 겪을 순간, 예: 「韓国の食堂で、店員さんの呼び方に迷ったことありませんか？」).
  표지(title·cover_sub)가 이미 정보를 말하고 있으면 B 에서, 아니면 A 에서 가장 좋은 것 하나를 쓰세요.
  빈 줄 다음에 항목을 한 줄에 하나씩 (①〜⑥ + 한 줄 요약) 적어 넘기지 않아도 저장할 수 있게 하고,
  빈 줄 다음에 누가 왜 저장·공유하면 좋은지 한 줄
  (예: 「旅行前に見返せるように保存して、一緒に行く友だちにもシェアしてください」).
  출처·기준 시점·해시태그는 넣지 마세요 (코드가 붙입니다).
- threads_text: 스레드용 글. 3~5줄, 300자 이내. 첫 줄 훅, 핵심 항목 몇 개. 해시태그·링크 없이.
- hashtags: 일본어 해시태그 2~3개 (# 없이, 예: 韓国旅行, ソウル旅行, 韓国情報)
- sources: 확인한 공식 자료 [{{name, url}}] 1~4개. name 은 일본어나 원래 이름 그대로.
- image_queries: 표지 사진을 Wikimedia Commons 에서 찾을 영어 검색어 3개 (장소·사물 중심, 사람 얼굴 위주는 피함).
- fact_notes: 확인하지 못했거나 시기에 따라 바뀌는 내용 (한국어, 없으면 빈 문자열). 승인자에게 보여 줍니다.
- ko_summary: 승인자가 일본어를 몰라도 판단할 수 있게, 제목과 각 항목을 한국어로 옮긴 요약 (한국어, 줄마다 하나)."""

GUIDE_SCHEMA = _obj({
    "title": STR,
    "title_candidates": {"type": "array", "items": STR},
    "cover_sub": STR,
    "tag": STR,
    "items": {"type": "array", "items": _obj({"heading": STR, "korean_text": STR, "reading": STR, "body": STR})},
    "summary_tip": STR,
    "caption_body": STR,
    "threads_text": STR,
    "hashtags": {"type": "array", "items": STR},
    "sources": {"type": "array", "items": _obj({"name": STR, "url": STR})},
    "image_queries": {"type": "array", "items": STR},
    "fact_notes": STR,
    "ko_summary": STR,
})

# ── 3단계: 일본 매체 편집자 관점 검토 ──────────────────────

REVIEW_SYSTEM = f"""당신은 일본 여행 매체의 일본인 편집자입니다. 한국인이 쓴 '한국 여행·생활 정보' 슬라이드 카드 초안을 검토합니다.

검토할 것:
1. 어색한 일본어, 번역투, 일본에서 쓰지 않는 말
2. 일본 실정과 다르게 설명한 내용 (일본과 같은 것을 한국만의 것처럼 쓴 경우 포함)
3. 한국 정보 중 사실과 다르거나 오래된 내용 (웹 검색으로 공식 자료를 확인하세요)
4. 고정관념이나 일반화
5. 아래 규칙 위반

{STYLE}

review_notes 에는 고친 점과 확인이 필요한 점을 한국어로 한 줄씩 씁니다 (승인자가 봅니다).
형식: 「[표현] 원래 → 고친 것: 이유」, 「[사실] ...」, 「[확인 필요] ...」. 확실하지 않으면 '확인 필요'라고 쓰세요.
revised 에는 고친 전체 초안을 같은 형식으로 넣으세요. 고칠 게 없으면 초안 그대로 넣습니다.
글자 수 제한(title 22, cover_sub 32, heading 18, body 95, korean_text 12)과 items 4~6개를 지키세요."""

REVIEW_SCHEMA = _obj({
    "review_notes": {"type": "array", "items": STR},
    "revised": GUIDE_SCHEMA,
    "sensitive": {**BOOL, "description": "정치·역사·외교 갈등처럼 신중해야 하는 내용이면 true"},
})


def _topic_text(topic: dict) -> str:
    return (
        f"오늘: {datetime.now(KST).strftime('%Y년 %m월 %d일')}\n"
        f"소재: {topic['topic_ja']} ({topic['topic_ko']})\n"
        f"일본인 검색어: {', '.join(topic['search_queries_ja'])}\n"
        f"한국인만 보여 줄 수 있는 점: {topic['korean_angle']}"
    )


def _fix(cfg: dict, system: str, text: str, card: dict, problems: list[str]) -> dict:
    retry = (
        f"{text}\n\n아래 초안의 문제만 고쳐서 다시 작성하세요.\n"
        f"초안: {json.dumps(card, ensure_ascii=False)}\n\n고칠 점:\n" + "\n".join(f"- {p}" for p in problems)
    )
    try:
        return _ask(cfg, system, retry, GUIDE_SCHEMA)
    except RuntimeError as e:  # 사용량 한도 등으로 실패해도 앞의 초안은 살리고 승인자에게 경고한다
        print(f"[guide] 다시 작성 실패, 앞 초안 사용: {e}")
        return card


def write_guide(cfg: dict, topic: dict, taste: str = "") -> dict:
    text = _topic_text(topic)  # 검토자에게는 참고자료 없이 소재만 준다
    card = _ask(cfg, GUIDE_SYSTEM, text + taste, GUIDE_SCHEMA, web=True)
    problems = checks.check_guide(card)
    if problems:
        print(f"[guide] 다시 작성: {problems}")
        card = _fix(cfg, GUIDE_SYSTEM, text + taste, card, problems)

    notes, sensitive = [], False
    if cfg.get("review", True):
        try:
            review = _ask(cfg, REVIEW_SYSTEM, f"{text}\n\n초안:\n{json.dumps(card, ensure_ascii=False)}",
                          REVIEW_SCHEMA, web=True)
        except RuntimeError as e:
            print(f"[guide] 검토 실패, 초안 사용: {e}")
            notes = ["⚠️ 일본어 검토를 하지 못했습니다. 올리기 전에 직접 확인하세요."]
        else:
            notes, sensitive = review["review_notes"], review["sensitive"]
            revised_problems = checks.check_guide(review["revised"])
            if len(revised_problems) <= len(checks.check_guide(card)):
                card = review["revised"]
            print(f"[guide] 검토: {len(notes)}건")

    # 뉴스 카드와 같은 이름으로도 넣어 승인·직접 올리기 화면을 그대로 쓴다
    card.update(
        headline=card["title"],
        headline_candidates=[card["title"], *card["title_candidates"]],
        subheadline=card["cover_sub"],
        review_notes=notes,
        sensitive=sensitive,
        warnings=checks.check_guide(card),
    )
    print(f"[guide] 경고: {card['warnings'] or '없음'}")
    return card


def as_of() -> str:
    now = datetime.now(KST)
    return f"{now.year}年{now.month}月時点"
