"""Fail-closed, at-most-once delivery guard backed by this GitHub repository."""
import base64
import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone, timedelta


def delivery_key(channel, destination, stable_identity):
    raw = "\\0".join((str(channel), str(destination), str(stable_identity))).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def delivery_date():
    """Moscow date of the original GitHub workflow run, not the delayed runner execution date."""
    repo, token, _branch = _config()
    run_id = os.environ.get("GITHUB_RUN_ID", "").strip()
    if not run_id:
        raise RuntimeError("Нет GITHUB_RUN_ID: невозможно безопасно определить дату задания.")
    data = _request("GET", f"https://api.github.com/repos/{repo}/actions/runs/{run_id}", token)
    created = datetime.fromisoformat(str(data["created_at"]).replace("Z", "+00:00"))
    return (created.astimezone(timezone.utc) + timedelta(hours=3)).date().isoformat()


def daily_delivery_key(channel, destination, message):
    return delivery_key(channel, destination, delivery_date() + "\\0" + str(message))


def _config():
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    branch = os.environ.get("GITHUB_REF_NAME", "").strip() or "main"
    if not repo or not token:
        raise RuntimeError("Защита от повторной отправки остановила действие: нет GITHUB_REPOSITORY/GITHUB_TOKEN.")
    return repo, token, branch


def _request(method, url, token, payload=None):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Accept": "application/vnd.github+json",
        "Authorization": "Bearer " + token,
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "p6-watchdog-delivery-guard",
        "Content-Type": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=25) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        exc.delivery_body = exc.read().decode("utf-8", "replace")
        raise


def reserve_delivery(key, channel, destination, description=""):
    repo, token, branch = _config()
    path = ".delivery-ledger/" + key[:2] + "/" + key + ".json"
    url = f"https://api.github.com/repos/{repo}/contents/{path}"
    record = {"version": 1, "key": key, "channel": str(channel), "destination": str(destination),
              "description": str(description)[:160], "status": "SENDING",
              "reserved_at": datetime.now(timezone.utc).isoformat()}
    payload = {"message": "Reserve outbound delivery " + key[:12],
               "content": base64.b64encode(json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode()).decode(),
               "branch": branch}
    for attempt in range(3):
        try:
            _request("PUT", url, token, payload)
            return True
        except urllib.error.HTTPError as exc:
            if exc.code not in (409, 422):
                raise RuntimeError(f"Не удалось зарезервировать отправку (GitHub HTTP {exc.code}); отправка запрещена.") from exc
            # 409 can also be a concurrent commit to another ledger file; only an existing exact path is a duplicate.
            try:
                _request("GET", url + "?ref=" + branch, token)
                return False
            except urllib.error.HTTPError as check:
                if check.code == 404 and attempt < 2:
                    time.sleep(0.25 * (attempt + 1))
                    continue
                raise RuntimeError(f"Не удалось проверить резервирование (GitHub HTTP {check.code}); отправка запрещена.") from check
        except Exception as exc:
            raise RuntimeError(f"Не удалось подтвердить резервирование отправки ({exc}); отправка запрещена.") from exc
    raise RuntimeError("Не удалось зарезервировать отправку после конфликтов GitHub; отправка запрещена.")


def finish_delivery(key, status, detail=""):
    if status not in ("SENT", "UNKNOWN"):
        raise ValueError("Недопустимый статус доставки")
    repo, token, branch = _config()
    path = ".delivery-ledger/" + key[:2] + "/" + key + ".json"
    url = f"https://api.github.com/repos/{repo}/contents/{path}?ref={branch}"
    try:
        current = _request("GET", url, token)
        record = json.loads(base64.b64decode(current["content"]).decode("utf-8"))
        record["status"] = status
        record["finished_at"] = datetime.now(timezone.utc).isoformat()
        if detail:
            record["detail"] = str(detail)[:240]
        payload = {"message": f"Mark outbound delivery {key[:12]} {status}",
                   "content": base64.b64encode(json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode()).decode(),
                   "sha": current["sha"], "branch": branch}
        _request("PUT", url.split("?")[0], token, payload)
    except Exception as exc:
        print(f"Журнал отправок: не удалось записать {status} для {key[:12]}: {exc}")
