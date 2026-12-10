import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "output"
TEMPLATE_DIR = ROOT / "templates"

USER_AGENT = "cardnews-bot/1.0 (+https://github.com/{})".format(
    os.environ.get("GITHUB_REPOSITORY", "local")
)

# config.yaml 맨 위 설정이 이 계정이고, accounts: 아래의 계정은 여기에 바꿀 값만 덮어쓴다
DEFAULT_ACCOUNT = "ko"
# 계정마다 따로 받는 값. 다른 계정은 이름 뒤에 _계정이름 을 붙인다 (예: IG_ACCESS_TOKEN_JA)
ACCOUNT_SECRETS = ("IG_USER_ID", "IG_ACCESS_TOKEN", "THREADS_ACCESS_TOKEN", "FB_PAGE_ID", "FB_PAGE_ACCESS_TOKEN")

_suffix = ""  # 지금 다루는 계정의 비밀값 꼬리표


def _load_dotenv():
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for key, value in over.items():
        out[key] = _merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return out


def load_config(account: str = "") -> dict:
    _load_dotenv()
    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        return for_account(yaml.safe_load(f), account)


def account_names(cfg: dict) -> list[str]:
    return [DEFAULT_ACCOUNT, *(cfg["_raw"].get("accounts") or {})]


def for_account(raw: dict, account: str = "") -> dict:
    """계정 설정을 만들고, 이후 env() 가 그 계정의 토큰을 읽게 한다."""
    global _suffix
    account = account or DEFAULT_ACCOUNT
    accounts = raw.get("accounts") or {}
    if account != DEFAULT_ACCOUNT and account not in accounts:
        raise RuntimeError(f"config.yaml 에 없는 계정입니다: {account} (있는 계정: {DEFAULT_ACCOUNT}, {', '.join(accounts)})")
    base = {k: v for k, v in raw.items() if k != "accounts"}
    cfg = _merge(base, accounts.get(account) or {})
    cfg.update(account=account, _raw=raw)
    cfg.setdefault("label", account)
    _suffix = "" if account == DEFAULT_ACCOUNT else account.upper()
    return cfg


def entry_config(cfg: dict, entry: dict) -> dict:
    """카드를 만든 계정의 설정. 예전 카드에는 계정 표시가 없으므로 기본 계정으로 본다."""
    return for_account(cfg["_raw"], entry.get("account", DEFAULT_ACCOUNT))


def env_name(name: str) -> str:
    """지금 계정에서 읽을 환경변수 이름 (다른 계정의 토큰으로 잘못 올리지 않도록 기본값으로 대신하지 않는다)."""
    return f"{name}_{_suffix}" if _suffix and name in ACCOUNT_SECRETS else name


def env(name: str, required: bool = False) -> str:
    name = env_name(name)
    value = os.environ.get(name, "")
    if required and not value:
        raise RuntimeError(f"환경변수 {name} 가 설정되지 않았습니다 (.env 또는 GitHub Secrets 확인)")
    return value
