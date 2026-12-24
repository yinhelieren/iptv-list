#!/usr/bin/env python3
"""从飞牛本地 iptv-clean 产物生成 M3U/TXT，并通过 GitHub API 发布。"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "providers.json"
LOCAL_CONFIG_PATH = ROOT / "config" / "providers.local.json"
SYNC_STATE_PATH = ROOT / "config" / ".sync-state.json"
GITHUB_API = "https://api.github.com"
DEFAULT_REPO = "yinhelieren/iptv-list"


def log(message: str) -> None:
    print(f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {message}", flush=True)


def load_providers() -> list[dict]:
    if not CONFIG_PATH.exists():
        raise FileNotFoundError(f"配置文件不存在：{CONFIG_PATH}")

    base = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    providers = list(base.get("providers", []))

    if LOCAL_CONFIG_PATH.exists():
        local = json.loads(LOCAL_CONFIG_PATH.read_text(encoding="utf-8"))
        local_by_key = {
            item.get("key"): item
            for item in local.get("providers", [])
            if item.get("key")
        }

        merged: list[dict] = []
        seen_keys: set[str] = set()
        for provider in providers:
            key = provider.get("key")
            if key in local_by_key:
                merged.append(local_by_key[key])
            else:
                merged.append(provider)
            if key:
                seen_keys.add(key)

        for provider in local.get("providers", []):
            key = provider.get("key")
            if key not in seen_keys:
                merged.append(provider)

        providers = merged

    return [item for item in providers if item.get("enabled") is True]


def read_source_bytes(provider: dict) -> bytes:
    source_path = provider.get("sourcePath")
    if source_path:
        path = Path(source_path)
        if path.exists():
            log(f"读取本地文件：{path}")
            return path.read_bytes()
        log(f"本地文件不存在，尝试 HTTP 兜底：{path}")

    nas_base = str(provider.get("nasBase", "")).rstrip("/")
    profile_name = provider.get("profileName", "")
    if not nas_base or not profile_name:
        raise FileNotFoundError("既没有可用的 sourcePath，也没有配置 nasBase/profileName")

    encoded_name = urllib.parse.quote(profile_name)
    url = f"{nas_base}/profiles/{encoded_name}.m3u"
    log(f"下载 HTTP 源：{url}")

    request = urllib.request.Request(url, headers={"User-Agent": "iptv-list-updater/1.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def clean_channel_name(name: str) -> str:
    name = name.strip()
    previous = None
    while previous != name:
        previous = name
        name = re.sub(r"\s*\[[^\]\r\n]*\]\s*$", "", name)
    name = re.sub(r"\s*备\s*\d+\s*$", "", name)
    return name.strip()


def convert_m3u_to_txt(m3u_bytes: bytes) -> str:
    text = m3u_bytes.decode("utf-8-sig", errors="replace")

    current_name: str | None = None
    current_group = "未分组"
    records: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        if line.startswith("#EXTINF:"):
            group_match = re.search(r'group-title="([^"]*)"', line)
            if group_match and group_match.group(1).strip():
                current_group = group_match.group(1).strip()
            else:
                current_group = "未分组"

            comma = line.rfind(",")
            current_name = line[comma + 1 :].strip() if comma >= 0 else ""
            current_name = clean_channel_name(current_name)
        elif not line.startswith("#"):
            url = line
            if current_name and url:
                dedup_key = (current_group, current_name, url)
                if dedup_key not in seen:
                    seen.add(dedup_key)
                    records.append(dedup_key)
            current_name = None

    lines: list[str] = []
    last_group: str | None = None
    for group, name, url in records:
        if group != last_group:
            lines.append(f"{group},#genre#")
            last_group = group
        lines.append(f"{name},{url}")

    return "\r\n".join(lines) + "\r\n"


def write_if_changed(path: Path, data: bytes) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")
    temp_path.write_bytes(data)

    if path.exists():
        old_hash = hashlib.sha256(path.read_bytes()).digest()
        new_hash = hashlib.sha256(data).digest()
        if old_hash == new_hash:
            temp_path.unlink(missing_ok=True)
            return False

    temp_path.replace(path)
    return True


def run_git_text(*args: str) -> str:
    env = os.environ.copy()
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    result = subprocess.run(
        ["git", "-c", "safe.directory=*", "-C", str(ROOT), *args],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(f"Git 本地命令失败：{detail}")
    return result.stdout


def managed_files() -> list[str]:
    raw = run_git_text("ls-files", "-co", "--exclude-standard", "-z")
    return [item for item in raw.split("\0") if item]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_sync_state() -> dict:
    if SYNC_STATE_PATH.exists():
        try:
            state = json.loads(SYNC_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(state, dict):
                state.setdefault("files", {})
                state.setdefault("commit", "")
                return state
        except Exception:  # noqa: BLE001
            log("同步状态文件损坏，将重新建立状态")
    return {"files": {}, "commit": ""}


def save_sync_state(state: dict) -> None:
    temp = SYNC_STATE_PATH.with_name(SYNC_STATE_PATH.name + ".tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(SYNC_STATE_PATH)


def github_api(token: str, method: str, path: str, body: dict | None = None) -> dict:
    url = f"{GITHUB_API}{path}"
    data = None
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "iptv-list-updater/1.0",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"

    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"GitHub API {method} {path} 返回 HTTP {exc.code}：{detail}") from None
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"GitHub API {method} {path} 网络失败：{exc}") from None


def github_repo() -> str:
    return os.environ.get("GITHUB_REPO", DEFAULT_REPO).strip("/")


def get_remote_head(token: str, repo: str) -> tuple[str, str]:
    try:
        ref = github_api(token, "GET", f"/repos/{repo}/git/ref/heads/main")
        head_sha = ref["object"]["sha"]
    except RuntimeError as exc:
        if "HTTP 404" not in str(exc):
            raise
        return "", ""

    commit = github_api(token, "GET", f"/repos/{repo}/git/commits/{head_sha}")
    return head_sha, commit["tree"]["sha"]


def create_blob(token: str, repo: str, data: bytes) -> str:
    response = github_api(
        token,
        "POST",
        f"/repos/{repo}/git/blobs",
        {
            "content": base64.b64encode(data).decode("ascii"),
            "encoding": "base64",
        },
    )
    return response["sha"]


def sync_via_github_api(
    changed: list[str],
    deleted: list[str],
    current_hashes: dict[str, str],
    message: str,
) -> str:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        raise RuntimeError("未配置 GITHUB_TOKEN，无法通过 GitHub API 发布")

    repo = github_repo()
    head_sha, base_tree = get_remote_head(token, repo)

    entries: list[dict] = []
    for rel_path in changed:
        path = ROOT / rel_path
        data = path.read_bytes()
        blob_sha = create_blob(token, repo, data)
        mode = "100755" if path.stat().st_mode & 0o111 else "100644"
        entries.append({
            "path": rel_path,
            "mode": mode,
            "type": "blob",
            "sha": blob_sha,
        })

    for rel_path in deleted:
        entries.append({
            "path": rel_path,
            "mode": "100644",
            "type": "blob",
            "sha": None,
        })

    tree_body: dict = {"tree": entries}
    if base_tree:
        tree_body["base_tree"] = base_tree
    tree = github_api(token, "POST", f"/repos/{repo}/git/trees", tree_body)
    tree_sha = tree["sha"]

    if head_sha:
        commit = github_api(
            token,
            "POST",
            f"/repos/{repo}/git/commits",
            {
                "message": message,
                "tree": tree_sha,
                "parents": [head_sha],
            },
        )
        commit_sha = commit["sha"]
        github_api(
            token,
            "PATCH",
            f"/repos/{repo}/git/refs/heads/main",
            {"sha": commit_sha, "force": False},
        )
    else:
        commit = github_api(
            token,
            "POST",
            f"/repos/{repo}/git/commits",
            {"message": message, "tree": tree_sha, "parents": []},
        )
        commit_sha = commit["sha"]
        github_api(
            token,
            "POST",
            f"/repos/{repo}/git/refs",
            {"ref": "refs/heads/main", "sha": commit_sha},
        )

    state = {"files": current_hashes, "commit": commit_sha}
    save_sync_state(state)

    # 尽力同步本地 Git 索引；失败不影响 GitHub API 发布结果。
    try:
        run_git_text("add", "-A")
        env = os.environ.copy()
        subprocess.run(
            ["git", "-c", "safe.directory=*", "-C", str(ROOT), "commit", "-m", message],
            check=False,
            capture_output=True,
            text=True,
            env=env,
        )
    except Exception:  # noqa: BLE001
        pass

    return commit_sha


def main() -> int:
    log("开始更新 IPTV 清单")
    providers = load_providers()
    if not providers:
        log("没有启用的运营商/地区配置")
        return 0

    changed_outputs: list[Path] = []
    failed: list[str] = []

    for provider in providers:
        key = provider.get("key", "unknown")
        try:
            log(f"处理 {provider.get('displayName', key)} ({key})")
            m3u_bytes = read_source_bytes(provider)

            output_dir = ROOT / provider.get("outputDir", "")
            m3u_path = output_dir / provider.get("m3uFileName", "playlist.m3u")
            txt_path = output_dir / provider.get("txtFileName", "playlist.txt")

            if write_if_changed(m3u_path, m3u_bytes):
                log(f"M3U 已更新：{m3u_path}")
                changed_outputs.append(m3u_path)
            else:
                log(f"M3U 无变化：{m3u_path}")

            txt_content = convert_m3u_to_txt(m3u_bytes)
            txt_bytes = txt_content.encode("utf-8-sig")
            if write_if_changed(txt_path, txt_bytes):
                log(f"TXT 已更新：{txt_path}")
                changed_outputs.append(txt_path)
            else:
                log(f"TXT 无变化：{txt_path}")
        except Exception as exc:  # noqa: BLE001
            log(f"ERROR {key}: {exc}")
            failed.append(key)

    if failed:
        raise RuntimeError(f"以下清单更新失败：{', '.join(failed)}")

    current_files = managed_files()
    current_hashes = {rel: sha256_file(ROOT / rel) for rel in current_files}
    state = load_sync_state()
    old_hashes = state.get("files", {})

    changed = [rel for rel in current_files if old_hashes.get(rel) != current_hashes[rel]]
    deleted = [rel for rel in old_hashes if rel not in current_hashes]

    if not changed and not deleted:
        log("所有清单和仓库文件均无变化")
        return 0

    today = dt.date.today().isoformat()
    if any(rel.startswith("lists/") for rel in changed):
        message = f"update: {today} IPTV lists"
    else:
        message = f"chore: update iptv-list automation ({today})"

    log(f"待发布文件 {len(changed)} 个，删除 {len(deleted)} 个")
    commit_sha = sync_via_github_api(changed, deleted, current_hashes, message)
    log(f"GitHub API 发布完成：{commit_sha[:12]}")
    if changed_outputs:
        log(f"本次更新清单：{', '.join(path.name for path in changed_outputs)}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001
        log(f"FATAL: {exc}")
        raise SystemExit(1)