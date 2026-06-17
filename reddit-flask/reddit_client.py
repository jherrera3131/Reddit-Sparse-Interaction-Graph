import os, time, random
from typing import Optional, Dict, Any
import requests
from dotenv import load_dotenv
from config import UA

load_dotenv() 
CLIENT_ID = os.getenv("REDDIT_CLIENT_ID")
CLIENT_SECRET = os.getenv("REDDIT_CLIENT_SECRET")

SESSION = requests.Session()
TOKEN_CACHE = {"access_token": None, "expires_at": 0.0}

def get_app_token() -> str:
    #reuse token
    if TOKEN_CACHE["access_token"] and time.time() < TOKEN_CACHE["expires_at"] - 60:
        return TOKEN_CACHE["access_token"]
    #client credentials
    resp = SESSION.post(
        "https://www.reddit.com/api/v1/access_token",
        auth=(CLIENT_ID, CLIENT_SECRET),
        data={"grant_type": "client_credentials", "scope": "read"},
        headers={"User-Agent": UA},
        timeout=20,
    )
    resp.raise_for_status()
    tok = resp.json()
    TOKEN_CACHE["access_token"] = tok["access_token"]
    TOKEN_CACHE["expires_at"] = time.time() + float(tok.get("expires_in", 3600))
    return TOKEN_CACHE["access_token"]

def oauth_headers() -> Dict[str, str]:
    return {"Authorization": f"bearer {get_app_token()}", "User-Agent": UA}

def get_json_with_retries(
    url: str,
    params: Optional[Dict[str, Any]] = None,
    timeout: int = 20,
    max_retries: int = 3,
) -> dict:
    """
    GET JSON from oauth.reddit.com with bearer auth.
    Retries on 429/5xx with exponential backoff + jitter.
    Raises HTTPError if still failing after retries.
    """
    last_resp = None
    for attempt in range(max_retries):
        hdrs = oauth_headers()
        resp = SESSION.get(url, params=params, headers=hdrs, timeout=timeout)
        last_resp = resp

        if 200 <= resp.status_code < 300:
            return resp.json()

        if resp.status_code in (429, 502, 503, 504):
            ra = resp.headers.get("Retry-After")
            try:
                delay = float(ra) if ra else (0.9 * (2 ** attempt) + random.uniform(0.0, 0.4))
            except Exception:
                delay = 0.9 * (2 ** attempt) + random.uniform(0.0, 0.4)
            time.sleep(delay)
            continue

        resp.raise_for_status()

    if last_resp is not None:
        last_resp.raise_for_status()
    raise requests.HTTPError("request failed")
