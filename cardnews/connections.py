"""연결 상태 확인. 읽기 요청만 보내고 아무것도 게시하지 않는다.

공개 저장소의 실행 기록은 누구나 볼 수 있으므로 토큰과 계정 이름은 출력하지 않는다.
"""
import os

import requests

from . import publish, telegram
from .config import account_names, env, env_name, for_account

OK, OFF, ERROR = "✅ 연결됨", "⬜ 연결 안 됨", "❌ 오류"


def _claude(cfg: dict) -> tuple[str, str]:
    name = "ANTHROPIC_API_KEY" if cfg.get("llm") == "api" else "CLAUDE_CODE_OAUTH_TOKEN"
    if env(name):
        return "✅ 등록됨", "실제 호출은 하지 않았습니다"
    return OFF, f"{name} 필요"


def _telegram() -> None:
    telegram._call("getMe")
    telegram._call("getChat", chat_id=env("TELEGRAM_CHAT_ID"))


def _test(names: tuple[str, ...], call) -> tuple[str, str]:
    missing = [env_name(n) for n in names if not env(n)]
    if len(missing) == len(names):
        return OFF, ", ".join(missing) + " 필요"
    if missing:
        return ERROR, ", ".join(missing) + " 값이 빠졌습니다"
    try:
        call()
    except requests.RequestException as e:
        return ERROR, f"접속 실패 ({type(e).__name__})"  # 예외 문구에는 토큰이 든 주소가 있어 쓰지 않는다
    except (RuntimeError, ValueError) as e:
        detail = str(e)
        for n in names:
            detail = detail.replace(env(n), "(가림)")
        return ERROR, detail[:200]
    return OK, ""


def check(cfg: dict) -> list[tuple[str, str, str]]:
    rows = [("Claude", *_claude(cfg)),
            ("텔레그램 승인", *_test(("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"), _telegram))]
    accounts = account_names(cfg)
    for account in accounts:
        acfg = for_account(cfg["_raw"], account)  # 계정마다 다른 토큰 이름(_JA 등)을 쓴다
        prefix = f"[{acfg['label']}] " if len(accounts) > 1 else ""
        for platform in acfg["platforms"]:
            info = publish.PLATFORMS[platform]
            state, detail = _test(info["needs"], lambda p=platform, c=acfg: publish.verify(c, p))
            if state == OFF:
                detail = f"직접 올리기로 동작합니다 (자동 게시하려면 {detail})"
            rows.append((prefix + info["name"], state, detail))
    for_account(cfg["_raw"], cfg["account"])
    return rows


def report(cfg: dict) -> None:
    rows = check(cfg)
    for name, state, detail in rows:
        print(f"{state}  {name}" + (f" - {detail}" if detail else ""))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("## 연결 상태\n\n| 항목 | 상태 | 설명 |\n|---|---|---|\n")
            for name, state, detail in rows:
                f.write(f"| {name} | {state} | {detail.replace('|', '/')} |\n")
