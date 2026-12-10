"""Instagram / Threads 공식 API 로 게시. 두 API 모두 이미지를 '공개 URL'에서 직접 가져간다."""
import time

import requests

from .config import env, env_name

THREADS_API = "https://graph.threads.net/v1.0"

# needs: 자동 게시에 필요한 값. 하나라도 없으면 직접 올리기로 넘긴다
# intent: 글이 미리 채워진 작성 화면을 여는 주소 (뒤에 글을 붙인다)
PLATFORMS = {
    "instagram": {"name": "인스타그램", "url": "https://www.instagram.com/", "needs": ("IG_USER_ID", "IG_ACCESS_TOKEN")},
    "threads": {"name": "스레드", "url": "https://www.threads.com/", "needs": ("THREADS_ACCESS_TOKEN",),
                "intent": "https://www.threads.com/intent/post?text="},
    "facebook": {"name": "페이스북", "url": "https://www.facebook.com/", "needs": ("FB_PAGE_ID", "FB_PAGE_ACCESS_TOKEN")},
}


def connected(platform: str) -> bool:
    return all(env(name) for name in PLATFORMS[platform]["needs"])


def post_text(entry: dict, platform: str) -> str:
    return entry["threads_text"] if platform == "threads" else entry["caption"]


def image_paths(entry: dict) -> list[str]:
    """카드 이미지들 (저장소 기준 경로). 슬라이드형은 여러 장, 첫 장이 표지."""
    return entry.get("image_paths") or [entry["image_path"]]


def _graph(cfg: dict, host: str) -> str:
    return f"https://graph.{host}.com/{cfg.get('ig_api_version', 'v23.0')}"


def _ig_base(cfg: dict) -> str:
    return _graph(cfg, "facebook" if cfg.get("ig_login") == "facebook" else "instagram")


def _check(resp: requests.Response, what: str) -> dict:
    try:
        body = resp.json()
    except ValueError:
        body = {"raw": resp.text[:500]}
    if resp.status_code >= 400 or "error" in body:
        raise RuntimeError(f"{what} 실패 ({resp.status_code}): {body}")
    return body


def _wait_ready(url: str, field: str, token: str, what: str, tries: int = 20) -> None:
    for _ in range(tries):
        body = _check(requests.get(url, params={"fields": field, "access_token": token}, timeout=30), what)
        status = body.get(field)
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"{what}: 미디어 처리 실패 ({body})")
        time.sleep(5)
    raise RuntimeError(f"{what}: 미디어 처리 시간 초과")


def instagram(cfg: dict, image_urls: list[str], caption: str) -> str:
    """이미지가 여러 장이면 슬라이드(캐러셀) 게시물로 올린다 (최대 10장)."""
    token = env("IG_ACCESS_TOKEN", required=True)
    user_id = env("IG_USER_ID", required=True)
    base = _ig_base(cfg)

    def create(what: str, **data) -> str:
        container = _check(requests.post(f"{base}/{user_id}/media", data={**data, "access_token": token},
                                         timeout=60), what)["id"]
        _wait_ready(f"{base}/{container}", "status_code", token, what)
        return container

    if len(image_urls) == 1:
        container = create("인스타 컨테이너 생성", image_url=image_urls[0], caption=caption)
    else:
        children = [create(f"인스타 슬라이드 {i}", image_url=url, is_carousel_item="true")
                    for i, url in enumerate(image_urls[:10], 1)]
        container = create("인스타 슬라이드 묶기", media_type="CAROUSEL", children=",".join(children), caption=caption)

    media_id = _check(requests.post(f"{base}/{user_id}/media_publish", data={
        "creation_id": container, "access_token": token,
    }, timeout=60), "인스타 게시")["id"]
    info = _check(requests.get(f"{base}/{media_id}", params={
        "fields": "permalink", "access_token": token,
    }, timeout=30), "인스타 링크 조회")
    return info.get("permalink", media_id)


def threads(image_urls: list[str], text: str) -> str:
    """image_urls 가 비어 있으면 글만, 여러 장이면 슬라이드로 게시한다."""
    token = env("THREADS_ACCESS_TOKEN", required=True)

    def create(what: str, **data) -> str:
        container = _check(requests.post(f"{THREADS_API}/me/threads", data={**data, "access_token": token},
                                         timeout=60), what)["id"]
        _wait_ready(f"{THREADS_API}/{container}", "status", token, what)
        return container

    if not image_urls:
        container = create("스레드 컨테이너 생성", media_type="TEXT", text=text)
    elif len(image_urls) == 1:
        container = create("스레드 컨테이너 생성", media_type="IMAGE", image_url=image_urls[0], text=text)
    else:
        children = [create(f"스레드 슬라이드 {i}", media_type="IMAGE", image_url=url, is_carousel_item="true")
                    for i, url in enumerate(image_urls[:20], 1)]
        container = create("스레드 슬라이드 묶기", media_type="CAROUSEL", children=",".join(children), text=text)

    post_id = _check(requests.post(f"{THREADS_API}/me/threads_publish", data={
        "creation_id": container, "access_token": token,
    }, timeout=60), "스레드 게시")["id"]
    info = _check(requests.get(f"{THREADS_API}/{post_id}", params={
        "fields": "permalink", "access_token": token,
    }, timeout=30), "스레드 링크 조회")
    return info.get("permalink", post_id)


def facebook(cfg: dict, image_url: str, caption: str) -> str:
    token = env("FB_PAGE_ACCESS_TOKEN", required=True)
    page_id = env("FB_PAGE_ID", required=True)
    body = _check(requests.post(f"{_graph(cfg, 'facebook')}/{page_id}/photos", data={
        "url": image_url, "caption": caption, "published": "true", "access_token": token,
    }, timeout=60), "페이스북 게시")
    return f"https://www.facebook.com/{body.get('post_id') or body['id']}"


def verify(cfg: dict, platform: str) -> None:
    """토큰이 살아 있는지 읽기 요청으로 확인한다. 문제가 있으면 RuntimeError."""
    if platform == "instagram":
        url, fields, token = f"{_ig_base(cfg)}/{env('IG_USER_ID')}", "username", env("IG_ACCESS_TOKEN")
    elif platform == "threads":
        url, fields, token = f"{THREADS_API}/me", "id", env("THREADS_ACCESS_TOKEN")
    else:
        url, fields, token = f"{_graph(cfg, 'facebook')}/{env('FB_PAGE_ID')}", "id", env("FB_PAGE_ACCESS_TOKEN")
    _check(requests.get(url, params={"fields": fields, "access_token": token}, timeout=30), PLATFORMS[platform]["name"])


def refresh_tokens(cfg: dict) -> None:
    """장기 토큰(60일)을 연장한다. 출력된 새 토큰을 GitHub Secrets 에 다시 넣으면 된다."""
    ver = cfg.get("ig_api_version", "v23.0")
    targets = [
        ("IG_ACCESS_TOKEN", f"https://graph.instagram.com/{ver}/refresh_access_token", "ig_refresh_token"),
        ("THREADS_ACCESS_TOKEN", f"{THREADS_API}/refresh_access_token", "th_refresh_token"),
    ]
    for name, url, grant in targets:
        token = env(name)
        if not token or (name == "IG_ACCESS_TOKEN" and cfg.get("ig_login") == "facebook"):
            continue  # 페이스북 로그인으로 받은 페이지 토큰은 만료일이 없다
        body = _check(requests.get(url, params={"grant_type": grant, "access_token": token}, timeout=30), name)
        days = body.get("expires_in", 0) // 86400
        print(f"{env_name(name)} (약 {days}일 유효):\n{body['access_token']}\n")
