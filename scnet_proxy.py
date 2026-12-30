#!/usr/bin/env python3
"""SCNet2API Hub - a small standalone OpenAI-compatible gateway for SCNet.

The gateway keeps a pool of SCNet API keys and optional console sessions in its
own accounts/ directory, rotates keys on demand, exposes /v1/models and
/v1/chat/completions, and serves a lightweight local dashboard.

Zero third-party dependencies: Python 3.9+ standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = "0.1.0"
if getattr(sys, "frozen", False):
    ROOT = Path(sys.executable).resolve().parent
    RESOURCE_ROOT = Path(getattr(sys, "_MEIPASS", ROOT))
else:
    ROOT = Path(__file__).resolve().parent
    RESOURCE_ROOT = ROOT
ACCOUNTS_DIR = ROOT / "accounts"
CRED_PATH = ACCOUNTS_DIR / "scnet-credentials.json"
STATE_PATH = ACCOUNTS_DIR / "scnet-keys-state.json"
DASHBOARD_PATH = RESOURCE_ROOT / "dashboard.html"
LOG_PATH = ACCOUNTS_DIR / "scnet-request-log.json"
DEFAULT_BASE = "https://api.scnet.cn/api/llm/v1"
CONSOLE_ORIGIN = "https://www.scnet.cn"
CHECKIN_ACTIVITY = "8pL1aTrZ"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/153.0.0.0 Safari/537.36"
)

CONTEXT_WINDOWS = {
    "DeepSeek-V4-Flash-0731": 1048576,
    "DeepSeek-V4-Pro-0813": 1048576,
    "DeepSeek-V4.1-Flash": 1048576,
    "DeepSeek-V4.1-Flash-1017": 1048576,
    "DeepSeek-V4.1-Flash-261214": 1048576,
    "GLM-5": 204800,
    "GLM-5.1": 206848,
    "GLM-5.2": 1048576,
    "GLM-5.3": 1048576,
    "GLM-5.3-Flash": 1048576,
    "GLM-5.4": 1048576,
    "Kimi-K2.5": 262144,
    "Kimi-K2.6": 262144,
    "Kimi-K2.7-Code": 262144,
    "Kimi-K3": 1024000,
    "Kimi-K3.1-Pro": 1048576,
    "Kimi-K3.1-Pro-Highspeed": 1048576,
    "MiniMax-M2.5": 204800,
    "MiniMax-M2.7": 204800,
    "MiniMax-M3": 1048576,
    "MiniMax-M3.1-Flash": 1048576,
    "MiniMax-M4": 1048576,
    "Qwen3-Embedding-8B": 131072,
    "Qwen3.5-122B-A10B": 102400,
    "Qwen3.6-27B": 262144,
    "Qwen3.7-Max": 1014784,
    "Qwen3.7-Plus": 1014784,
    "Qwen3.8-Flash": 1048576,
    "Qwen3.8-Max": 1048576,
    "Qwen4-Max": 1048576,
    "SCNet-Max": 1048576,
    "Spark-X2.5": 262144,
}

MAX_OUTPUTS = {
    "GLM-5.3-Flash": 131072,
    "SCNet-Max": 131072,
}

if getattr(sys, "frozen", False):
    try:
        _log_fh = open(ROOT / "scnet-proxy.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = _log_fh
        sys.stderr = _log_fh
    except Exception:
        pass

_lock = threading.RLock()
_config_cache = None
_state_cache = None
_cursor = 0
_models_cache = {"at": 0, "items": []}


def now_ms():
    return int(time.time() * 1000)


def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except Exception:
        return default


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def import_dsh_accounts():
    dsh_cred = Path.home() / ".dsh" / "scnet-credentials.json"
    dsh_state = Path.home() / ".dsh" / "scnet-keys-state.json"
    if not CRED_PATH.exists() and dsh_cred.exists():
        save_json(CRED_PATH, load_json(dsh_cred, {}))
        if dsh_state.exists() and not STATE_PATH.exists():
            save_json(STATE_PATH, load_json(dsh_state, {}))
    if not CRED_PATH.exists():
        save_json(CRED_PATH, {
            "provider": "scnet",
            "baseUrl": DEFAULT_BASE,
            "keys": [],
            "reserve": 0,
            "rotation": "round-robin",
            "autoCheckin": True,
        })


def load_config():
    global _config_cache
    import_dsh_accounts()
    data = load_json(CRED_PATH, {})
    if not isinstance(data, dict):
        data = {}
    data.setdefault("provider", "scnet")
    data.setdefault("baseUrl", DEFAULT_BASE)
    data.setdefault("keys", [])
    data.setdefault("reserve", 0)
    data.setdefault("rotation", "round-robin")
    data.setdefault("autoCheckin", True)
    for key in data["keys"]:
        key.setdefault("id", f"key-{int(time.time() * 1000)}")
        key.setdefault("enabled", True)
        key.setdefault("name", "SCNet")
    _config_cache = data
    return data


def load_state():
    global _state_cache
    data = load_json(STATE_PATH, {})
    if not isinstance(data, dict):
        data = {}
    data.setdefault("cursor", 0)
    data.setdefault("keys", {})
    _state_cache = data
    return data


def save_config(cfg):
    save_json(CRED_PATH, cfg)


def save_state(state):
    save_json(STATE_PATH, state)


_request_log = None
_request_lock = threading.RLock()


def load_request_log():
    global _request_log
    with _request_lock:
        if _request_log is None:
            data = load_json(LOG_PATH, [])
            _request_log = data if isinstance(data, list) else []
        return _request_log


def log_request(entry):
    with _request_lock:
        logs = load_request_log()
        logs.insert(0, entry)
        del logs[5000:]
        try:
            save_json(LOG_PATH, logs)
        except Exception:
            pass


def stats_from_logs():
    logs = load_request_log()
    total = len(logs)
    success = sum(1 for x in logs if x.get("status") == 200)
    streams = sum(1 for x in logs if x.get("stream"))
    tokens = sum(int(x.get("total_tokens") or 0) for x in logs)
    return {"total": total, "success": success, "errors": total - success, "streams": streams, "total_tokens": tokens}


def key_state(state, key_id):
    return state.setdefault("keys", {}).setdefault(key_id, {})


def mask_key(value):
    s = str(value or "")
    if len(s) <= 8:
        return "*" * len(s)
    return s[:4] + "..." + s[-4:]


def cooling(state, key_id, now=None):
    st = key_state(state, key_id)
    now = now or now_ms()
    return (st.get("cooldownUntil") or 0) > now


def reserve_blocked(cfg, state, key):
    reserve = float(cfg.get("reserve") or 0)
    if reserve <= 0:
        return False
    b = key_state(state, key.get("id")).get("balance") or {}
    if not b.get("ok"):
        return False
    try:
        return float(b.get("remain") or 0) <= reserve
    except Exception:
        return False


def select_key(cfg, state, exclude=None):
    exclude = exclude or set()
    pool = [k for k in cfg.get("keys", []) if k.get("enabled", True) and k.get("apiKey") and k.get("id") not in exclude]
    if not pool:
        return None
    allowed = [k for k in pool if not reserve_blocked(cfg, state, k)]
    if not allowed:
        return None
    usable = [k for k in allowed if not cooling(state, k.get("id"))]
    candidates = usable or allowed
    mode = cfg.get("rotation") or "round-robin"
    if mode == "fill-first":
        return candidates[0]
    if mode == "least-used":
        return sorted(candidates, key=lambda k: int(key_state(state, k["id"]).get("requests") or 0))[0]
    ids = [k["id"] for k in pool]
    cursor = int(state.get("cursor") or 0)
    for i in range(len(ids)):
        candidate_id = ids[(cursor + i) % len(ids)]
        for key in candidates:
            if key["id"] == candidate_id:
                state["cursor"] = (cursor + i + 1) % len(ids)
                return key
    return candidates[0]


def record_use(state, key_id):
    st = key_state(state, key_id)
    st["requests"] = int(st.get("requests") or 0) + 1
    st["lastUsedAt"] = now_ms()
    st["lastError"] = ""
    save_state(state)


def mark_failure(state, key_id, kind, message, retry_after_ms=0):
    st = key_state(state, key_id)
    st["failures"] = int(st.get("failures") or 0) + 1
    st["lastError"] = str(message or kind or "")[:200]
    st["lastErrorAt"] = now_ms()
    if kind == "AUTH":
        st["cooldownUntil"] = now_ms() + 6 * 3600 * 1000
    elif kind == "QUOTA":
        st["exhaustedUntil"] = now_ms() + 10 * 60 * 1000
    elif kind == "RATE_LIMIT":
        wait = retry_after_ms if retry_after_ms > 0 else 60 * 1000
        st["cooldownUntil"] = now_ms() + max(20000, min(wait, 10 * 60 * 1000))
    save_state(state)


def api_base(cfg):
    return str(cfg.get("baseUrl") or DEFAULT_BASE).rstrip("/")


def build_model_list(cfg, state):
    cache = _models_cache
    if cache["items"] and now_ms() - cache["at"] < 30000:
        return cache["items"]
    ids = []
    for key in cfg.get("keys", []):
        if not key.get("enabled", True) or not key.get("apiKey"):
            continue
        req = urllib.request.Request(
            api_base(cfg) + "/models",
            headers={"Authorization": "Bearer " + key["apiKey"], "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                payload = json.loads(resp.read().decode("utf-8", "replace"))
            ids = [x.get("id") for x in payload.get("data", []) if x.get("id")]
            if ids:
                break
        except Exception:
            continue
    items = []
    for mid in ids:
        items.append({
            "id": mid,
            "object": "model",
            "owned_by": "SCNet",
            "context_length": CONTEXT_WINDOWS.get(mid, 200000),
            "max_output_tokens": MAX_OUTPUTS.get(mid, 32768),
        })
    _models_cache["at"] = now_ms()
    _models_cache["items"] = items
    return items


def console_request(session, method, path, body=None, timeout=20):
    headers = {
        "user-agent": USER_AGENT,
        "accept": "application/json, text/plain, */*",
        "referer": CONSOLE_ORIGIN + "/ui/console/index.html",
        "version": "2.9.2",
    }
    if session.get("cookie"):
        headers["cookie"] = session["cookie"]
    if session.get("token"):
        headers["token"] = session["token"]
    data = None
    if method == "POST":
        headers["content-type"] = "application/json"
        data = json.dumps(body or {}).encode("utf-8")
    req = urllib.request.Request(CONSOLE_ORIGIN + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError("平台接口 HTTP %s" % exc.code)
    if isinstance(payload, dict) and payload.get("code") not in (None, "0", 0):
        raise RuntimeError(str(payload.get("msg") or "平台返回 code=%s" % payload.get("code")))
    return payload.get("data") if isinstance(payload, dict) else payload


def login_by_desktop_token(desktop_token):
    data = urllib.parse.urlencode({"desktopToken": desktop_token}).encode("utf-8")
    req = urllib.request.Request(
        CONSOLE_ORIGIN + "/ac/api/auth/loginDesktopClientByToken.action",
        data=data,
        headers={"content-type": "application/x-www-form-urlencoded", "user-agent": USER_AGENT, "accept": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw_cookies = resp.headers.get_all("Set-Cookie") or []
        cookie = "; ".join(c.split(";")[0] for c in raw_cookies if c)
        payload = json.loads(resp.read().decode("utf-8", "replace"))
    if not cookie:
        raise RuntimeError("平台会话登录失败：未返回 Cookie")
    info = payload.get("data") if isinstance(payload, dict) else {}
    info = info if isinstance(info, dict) else {}
    return {
        "cookie": cookie,
        "token": str(info.get("X-Jwt-Access-Token") or ""),
        "accountId": str(info.get("id") or ""),
        "source": "desktopToken",
    }


def list_of(data):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("records", "list", "data", "rows", "items"):
            if isinstance(data.get(key), list):
                return data[key]
    return []


def resolve_acct_id(session):
    try:
        info = console_request(session, "GET", "/acx/user/accounts/account-user-info")
        rows = list_of(info)
        row = next((r for r in rows if str(r.get("acctRole") or "").lower() == "leader" and (r.get("acctId") or r.get("accountId"))), None)
        row = row or next((r for r in rows if r.get("acctId") or r.get("accountId")), None)
        if row:
            return str(row.get("acctId") or row.get("accountId"))
    except Exception:
        pass
    return str(session.get("accountId") or "")


def fetch_free_credits(session, acct_id):
    if not acct_id:
        raise RuntimeError("未找到平台账户 ID")
    records = []
    pages = 1
    summary = None
    for page in range(1, min(pages, 10) + 1):
        data = console_request(session, "POST", "/acx/charge/account/llmapi/resource/list/statistics", {
            "accountId": acct_id,
            "page": page,
            "size": 100,
        })
        records.extend(list_of(data))
        if page == 1 and isinstance(data, dict):
            def number(value):
                try:
                    return float(value)
                except (TypeError, ValueError):
                    return 0.0
            summary = {
                "totalBalance": number(data.get("totalBalance")),
                "totalPurchaseCount": number(data.get("totalPurchaseCount")),
                "totalUsed": number(data.get("totalUsed")),
            }
            pages = int(number(data.get("pages")) or 1)
    items = []
    for r in records:
        model = str(r.get("resourceId") or r.get("model") or "")
        if not model:
            continue
        items.append({
            "model": model,
            "total": float(r.get("purchaseCount") if r.get("purchaseCount") is not None else (r.get("total") or 0)),
            "remain": float(r.get("balance") if r.get("balance") is not None else (r.get("remain") or 0)),
            "unit": r.get("unit") or "MTOKENS",
            "validTime": r.get("validTime") or "",
            "expireTime": r.get("expireTime") or "",
            "status": r.get("status") or "enable",
        })
    active = [r for r in items if not r.get("status") or r.get("status") == "enable"]
    remain = summary["totalBalance"] if summary and summary["totalBalance"] > 0 else sum(r["remain"] for r in active)
    total = summary["totalPurchaseCount"] if summary and summary["totalPurchaseCount"] > 0 else sum(r["total"] for r in active)
    used = summary["totalUsed"] if summary else max(0, sum(r["total"] - r["remain"] for r in active))
    return {"ok": True, "remain": remain, "total": total, "used": used, "records": items, "checkedAt": now_ms()}


def read_local_desktop_token():
    candidates = []
    if os.environ.get("APPDATA"):
        candidates.append(Path(os.environ["APPDATA"]) / "scnet-client" / "config.json")
    candidates.append(Path.home() / "AppData" / "Roaming" / "scnet-client" / "config.json")
    candidates.append(Path.home() / ".config" / "scnet-client" / "config.json")
    for path in candidates:
        data = load_json(path, None)
        if isinstance(data, dict) and data.get("accessToken"):
            return str(data["accessToken"])
    return ""


def refresh_balance(cfg, state, key_id=None):
    keys = [k for k in cfg.get("keys", []) if k.get("enabled", True)]
    if key_id:
        keys = [k for k in keys if k.get("id") == key_id]
    for key in keys:
        st = key_state(state, key.get("id"))
        session = None
        if isinstance(key.get("session"), dict) and key["session"].get("cookie"):
            session = {
                "cookie": key["session"].get("cookie"),
                "token": key["session"].get("token") or "",
                "accountId": key.get("accountId") or "",
            }
        else:
            token = key.get("desktopToken") or read_local_desktop_token()
            if token:
                try:
                    session = login_by_desktop_token(token)
                    key["desktopToken"] = token
                    key["session"] = {"cookie": session["cookie"], "token": session["token"], "updatedAt": now_ms()}
                except Exception as exc:
                    st["balance"] = {"ok": False, "error": str(exc), "checkedAt": now_ms()}
                    continue
        if not session:
            st["balance"] = {
                "ok": False,
                "error": "未绑定平台会话（需要 Cookie 或 desktopToken）",
                "checkedAt": now_ms(),
            }
            continue
        try:
            acct_id = key.get("accountId") or resolve_acct_id(session)
            key["accountId"] = acct_id
            st["balance"] = fetch_free_credits(session, acct_id)
        except Exception as exc:
            st["balance"] = {"ok": False, "error": str(exc), "checkedAt": now_ms()}
    save_config(cfg)
    save_state(state)
    return state


def import_dsh_accounts_now(cfg, state):
    dsh_cred = Path.home() / ".dsh" / "scnet-credentials.json"
    dsh_state = Path.home() / ".dsh" / "scnet-keys-state.json"
    source = load_json(dsh_cred, {})
    added = 0
    if not isinstance(source, dict):
        return {"ok": False, "error": "未找到 DSH 账号配置"}
    existing = {k.get("apiKey") for k in cfg.get("keys", [])}
    for key in source.get("keys", []) or []:
        api_key = str(key.get("apiKey") or "").strip()
        if not api_key:
            continue
        if api_key in existing:
            target = next((k for k in cfg.get("keys", []) if k.get("apiKey") == api_key), None)
            if target and key.get("session"):
                target["session"] = key["session"]
            if target and key.get("desktopToken"):
                target["desktopToken"] = key["desktopToken"]
            continue
        new_key = dict(key)
        new_key.setdefault("id", "key-%s" % int(time.time() * 1000))
        new_key.setdefault("enabled", True)
        new_key.setdefault("name", "SCNet")
        cfg.setdefault("keys", []).append(new_key)
        existing.add(api_key)
        added += 1
    dsh_st = load_json(dsh_state, {})
    if isinstance(dsh_st, dict) and isinstance(dsh_st.get("keys"), dict):
        for key_id, value in dsh_st["keys"].items():
            if key_id not in state.setdefault("keys", {}):
                state["keys"][key_id] = value
    save_config(cfg)
    save_state(state)
    return {"ok": True, "added": added}


def test_key(cfg, state, key_id):
    key = next((k for k in cfg.get("keys", []) if k.get("id") == key_id), None)
    if not key:
        return {"ok": False, "error": "找不到账号"}
    req = urllib.request.Request(
        api_base(cfg) + "/models",
        headers={"Authorization": "Bearer " + key.get("apiKey", ""), "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
        models = [x.get("id") for x in payload.get("data", []) if x.get("id")]
        return {"ok": True, "status": 200, "models": len(models)}
    except urllib.error.HTTPError as exc:
        message = exc.read().decode("utf-8", "replace")
        return {"ok": False, "status": exc.code, "error": message[:200]}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def perform_checkin(session):
    from datetime import datetime, timezone, timedelta
    today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    data = console_request(session, "POST", "/acx/operation/market/activity/published/list", {
        "activityType": "clientActivity",
        "status": "enable",
        "page": 1,
        "size": 20,
    })
    rows = list_of(data)
    activity = next((r for r in rows if str(r.get("marketActivityId")) == CHECKIN_ACTIVITY), None)
    if not activity:
        activity = next((r for r in rows if "每日" in str(r.get("activityName") or "") and "token" in str(r.get("activityName") or "").lower()), None)
    if not activity:
        return {"day": today, "ok": False, "status": "no-activity", "message": "未找到每日 Token 活动"}
    code = str(activity.get("marketActivityId"))
    try:
        info = console_request(session, "POST", "/acx/market/coupon/redeem-status", {"activityCode": code})
        status = info.get("status") if isinstance(info, dict) else None
    except Exception:
        status = None
    if str(status) == "20":
        return {"day": today, "ok": True, "status": "already", "message": "今日已领取", "activityCode": code}
    try:
        console_request(session, "POST", "/acx/market/coupon/claim-and-redeem", {"activityCode": code})
        return {"day": today, "ok": True, "status": "claimed", "message": "领取成功", "activityCode": code}
    except Exception as exc:
        if "已领" in str(exc) or "已试用" in str(exc):
            return {"day": today, "ok": True, "status": "already", "message": "今日已领取", "activityCode": code}
        raise


def do_checkin(cfg, state, key_id=None):
    for key in cfg.get("keys", []):
        if not key.get("enabled", True):
            continue
        if key_id and key.get("id") != key_id:
            continue
        st = key_state(state, key.get("id"))
        session = None
        try:
            if isinstance(key.get("session"), dict) and key["session"].get("cookie"):
                session = {"cookie": key["session"].get("cookie"), "token": key["session"].get("token") or ""}
            else:
                token = key.get("desktopToken") or read_local_desktop_token()
                if token:
                    session = login_by_desktop_token(token)
                    key["desktopToken"] = token
                    key["session"] = {"cookie": session["cookie"], "token": session["token"], "updatedAt": now_ms()}
            if session:
                st["checkin"] = perform_checkin(session)
        except Exception as exc:
            st["checkin"] = {"day": time.strftime("%Y-%m-%d"), "ok": False, "message": str(exc)}
    save_config(cfg)
    save_state(state)
    return state


def forward_chat(cfg, state, payload):
    tried = set()
    last_error = None
    for _ in range(max(1, len(cfg.get("keys", [])))):
        key = select_key(cfg, state, tried)
        if not key:
            break
        tried.add(key["id"])
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Authorization": "Bearer " + key["apiKey"],
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if payload.get("stream") else "application/json",
            "User-Agent": USER_AGENT,
        }
        req = urllib.request.Request(api_base(cfg) + "/chat/completions", data=body, headers=headers, method="POST")
        try:
            resp = urllib.request.urlopen(req, timeout=600)
        except urllib.error.HTTPError as exc:
            status = exc.code
            body_text = exc.read().decode("utf-8", "replace")
            if status in (401, 402, 429, 434):
                kind = "AUTH" if status == 401 else "RATE_LIMIT" if status == 429 else "QUOTA"
                mark_failure(state, key["id"], kind, body_text, 0)
                last_error = (status, body_text)
                continue
            return status, body_text, exc.headers.get("content-type") or "application/json", None
        except Exception as exc:
            last_error = (502, str(exc))
            continue
        record_use(state, key["id"])
        return 200, resp, resp.headers.get("content-type") or "application/json", key

    status, message = last_error or (503, "No available SCNet API key")
    try:
        obj = json.loads(message) if isinstance(message, str) else None
    except Exception:
        obj = None
    if obj is None:
        obj = {"error": {"message": str(message), "type": "server_error"}}
    return status, obj, "application/json", None


def sanitize_key_view(key, state):
    st = key_state(state, key.get("id"))
    b = st.get("balance") or {}
    return {
        "id": key.get("id"),
        "name": key.get("name") or key.get("id"),
        "apiKey": mask_key(key.get("apiKey")),
        "enabled": key.get("enabled", True),
        "hasSession": bool(key.get("session") or key.get("desktopToken")),
        "requests": int(st.get("requests") or 0),
        "balance": b,
        "checkin": st.get("checkin"),
        "coolingDown": cooling(state, key.get("id")),
        "lastError": st.get("lastError") or "",
    }


def state_payload(cfg, state):
    return {
        "ok": True,
        "version": VERSION,
        "endpoint": "http://127.0.0.1:%s/v1" % (server_port[0] if server_port else 8791),
        "keys": [sanitize_key_view(k, state) for k in cfg.get("keys", [])],
        "settings": {
            "reserve": cfg.get("reserve", 0),
            "rotation": cfg.get("rotation", "round-robin"),
            "autoCheckin": bool(cfg.get("autoCheckin", True)),
        },
        "models": build_model_list(cfg, state),
        "stats": stats_from_logs(),
    }


def beijing_day():
    from datetime import datetime, timezone, timedelta
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")


def background_tasks():
    last_checkin_day = ""
    last_balance = 0.0
    time.sleep(5)
    while True:
        try:
            cfg = load_config()
            state = load_state()
            if cfg.get("autoCheckin"):
                day = beijing_day()
                if day != last_checkin_day:
                    do_checkin(cfg, state)
                    last_checkin_day = day
            now = time.time()
            if now - last_balance >= 3600:
                refresh_balance(cfg, state)
                last_balance = now
        except Exception:
            pass
        time.sleep(300)


server_port = [8791]
httpd_ref = [None]


class Handler(BaseHTTPRequestHandler):
    server_version = "SCNet2API/" + VERSION

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    def send_json(self, status, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.end_headers()
        self.wfile.write(data)

    def read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        return json.loads(raw.decode("utf-8", "replace"))

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.end_headers()

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
        if path == "/":
            try:
                data = DASHBOARD_PATH.read_bytes()
            except Exception:
                data = b"<h1>SCNet2API Hub</h1>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/health":
            return self.send_json(200, {"ok": True, "version": VERSION, "endpoint": "http://127.0.0.1:%s/v1" % server_port[0]})
        if path in ("/v1/models", "/models"):
            cfg, state = load_config(), load_state()
            return self.send_json(200, {"object": "list", "data": build_model_list(cfg, state)})
        if path == "/api/state":
            cfg, state = load_config(), load_state()
            return self.send_json(200, state_payload(cfg, state))
        if path == "/api/logs":
            logs = load_request_log()
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                limit = int((qs.get("limit") or ["100"])[0])
            except ValueError:
                limit = 100
            return self.send_json(200, {"ok": True, "logs": logs[: max(1, min(limit, 5000))], "count": len(logs)})
        return self.send_json(404, {"error": "Not found"})

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
        try:
            body = self.read_json()
        except Exception:
            return self.send_json(400, {"error": {"message": "Invalid JSON"}})
        cfg, state = load_config(), load_state()
        if path in ("/v1/chat/completions", "/chat/completions"):
            payload = body if isinstance(body, dict) else {}
            model = payload.get("model") or ""
            stream = bool(payload.get("stream"))
            started = time.time() * 1000
            status, result, ctype, key = forward_chat(cfg, state, payload)
            if status == 200 and stream:
                self.send_response(200)
                self.send_header("Content-Type", ctype or "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                first_ms = None
                tail = ""
                try:
                    while True:
                        chunk = result.read(8192)
                        if not chunk:
                            break
                        if first_ms is None and chunk.strip():
                            first_ms = int(time.time() * 1000 - started)
                        self.wfile.write(chunk)
                        self.wfile.flush()
                        tail = (tail + chunk.decode("utf-8", "ignore"))[-4096:]
                except Exception:
                    pass
                finally:
                    try:
                        result.close()
                    except Exception:
                        pass
                prompt_tokens = completion_tokens = total_tokens = None
                for m in re.finditer(r'"prompt_tokens"\s*:\s*(\d+)', tail):
                    prompt_tokens = int(m.group(1))
                for m in re.finditer(r'"completion_tokens"\s*:\s*(\d+)', tail):
                    completion_tokens = int(m.group(1))
                for m in re.finditer(r'"total_tokens"\s*:\s*(\d+)', tail):
                    total_tokens = int(m.group(1))
                log_request({
                    "at": now_ms(), "model": model, "key": key.get("name") if key else "", "stream": True,
                    "duration_ms": int(time.time() * 1000 - started), "first_ms": first_ms, "status": 200,
                    "prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens, "total_tokens": total_tokens,
                })
                return
            if status == 200:
                data = result.read()
                prompt_tokens = completion_tokens = total_tokens = None
                try:
                    obj = json.loads(data.decode("utf-8", "replace"))
                    usage = obj.get("usage") or {}
                    prompt_tokens = usage.get("prompt_tokens")
                    completion_tokens = usage.get("completion_tokens")
                    total_tokens = usage.get("total_tokens")
                except Exception:
                    pass
                self.send_response(200)
                self.send_header("Content-Type", ctype or "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(data)
                try:
                    result.close()
                except Exception:
                    pass
                duration = int(time.time() * 1000 - started)
                log_request({
                    "at": now_ms(), "model": model, "key": key.get("name") if key else "", "stream": False,
                    "duration_ms": duration, "first_ms": duration, "status": 200,
                    "prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens, "total_tokens": total_tokens,
                })
                return
            error_obj = result if isinstance(result, dict) else {"error": {"message": str(result)}}
            duration = int(time.time() * 1000 - started)
            log_request({
                "at": now_ms(), "model": model, "key": key.get("name") if key else "", "stream": stream,
                "duration_ms": duration, "first_ms": None, "status": status,
                "error": str(error_obj.get("error", {}).get("message") if isinstance(error_obj.get("error"), dict) else error_obj)[:200],
            })
            return self.send_json(status, error_obj)
        if path == "/api/keys":
            action = (body or {}).get("action")
            keys = cfg.get("keys", [])
            if action == "add":
                api_key = str((body or {}).get("apiKey") or "").strip()
                if not api_key:
                    return self.send_json(400, {"ok": False, "error": "API Key 不能为空"})
                key = next((k for k in keys if k.get("apiKey") == api_key), None)
                if not key:
                    key = {"id": "key-%s" % int(time.time() * 1000), "name": str((body or {}).get("name") or "SCNet"), "apiKey": api_key, "enabled": True}
                    keys.append(key)
                key["name"] = str((body or {}).get("name") or key.get("name") or "SCNet")
                session = (body or {}).get("session")
                if isinstance(session, dict) and session.get("cookie"):
                    key["session"] = {"cookie": session["cookie"], "token": session.get("token") or "", "updatedAt": now_ms()}
                if (body or {}).get("desktopToken"):
                    key["desktopToken"] = body["desktopToken"]
                save_config(cfg)
                return self.send_json(200, state_payload(cfg, state))
            if action == "remove":
                ids = str((body or {}).get("id") or "")
                cfg["keys"] = [k for k in keys if k.get("id") != ids]
                save_config(cfg)
                return self.send_json(200, state_payload(cfg, state))
            if action == "toggle":
                key = next((k for k in keys if k.get("id") == (body or {}).get("id")), None)
                if not key:
                    return self.send_json(404, {"ok": False, "error": "找不到 Key"})
                key["enabled"] = not bool(key.get("enabled", True))
                save_config(cfg)
                return self.send_json(200, state_payload(cfg, state))
            if action in ("enable-all", "disable-all"):
                for key in keys:
                    key["enabled"] = action == "enable-all"
                save_config(cfg)
                return self.send_json(200, state_payload(cfg, state))
            if action == "import-dsh":
                result = import_dsh_accounts_now(cfg, state)
                return self.send_json(200 if result.get("ok") else 400, state_payload(cfg, state) if result.get("ok") else result)
            if action == "test":
                result = test_key(cfg, state, str((body or {}).get("id") or ""))
                payload = state_payload(cfg, state)
                payload["test"] = result
                return self.send_json(200, payload)
            return self.send_json(400, {"ok": False, "error": "未知操作"})
        if path == "/api/settings":
            if (body or {}).get("reserve") is not None:
                cfg["reserve"] = body["reserve"]
            if (body or {}).get("rotation") in ("round-robin", "fill-first", "least-used"):
                cfg["rotation"] = body["rotation"]
            if "autoCheckin" in (body or {}):
                cfg["autoCheckin"] = bool(body["autoCheckin"])
            save_config(cfg)
            return self.send_json(200, state_payload(cfg, state))
        if path == "/api/logs/clear":
            global _request_log
            with _request_lock:
                _request_log = []
                try:
                    save_json(LOG_PATH, [])
                except Exception:
                    pass
            return self.send_json(200, {"ok": True})
        if path == "/api/balance":
            refresh_balance(cfg, state, (body or {}).get("id"))
            return self.send_json(200, state_payload(cfg, state))
        if path == "/api/checkin":
            do_checkin(cfg, state, (body or {}).get("id"))
            return self.send_json(200, state_payload(cfg, state))
        if path == "/api/shutdown":
            self.send_json(200, {"ok": True})
            def _stop():
                time.sleep(0.25)
                try:
                    httpd_ref[0].shutdown()
                except Exception:
                    pass
            threading.Thread(target=_stop, daemon=True).start()
            return
        return self.send_json(404, {"error": "Not found"})


def main():
    parser = argparse.ArgumentParser(description="SCNet2API Hub")
    parser.add_argument("--port", type=int, default=int(os.environ.get("SCNET2API_PORT") or 8791), help="listen port (default: 8791)")
    parser.add_argument("--host", default="127.0.0.1", help="bind address (default: 127.0.0.1)")
    args = parser.parse_args()
    server_port[0] = args.port
    load_config()
    load_state()
    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    httpd_ref[0] = httpd
    threading.Thread(target=background_tasks, daemon=True).start()
    print("SCNet2API Hub %s" % VERSION)
    print("API: http://%s:%s/v1" % (args.host, args.port))
    print("Dashboard: http://%s:%s/" % (args.host, args.port))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping...")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
