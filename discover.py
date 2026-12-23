#!/usr/bin/env python3
"""idj 插件自动发现：GitHub 搜索订阅仓 -> 过滤成人 -> 订阅 JSON。

与 guoapp 不同，idj（iDuanJu idj1 协议）生态没有统一模块组织，
插件以 .idjplugin 整包形式托管在各订阅仓里，仓根 subscription.json
（少数 index.json）即插件目录，条目带 id/name/type/adult/manifest。
本脚本搜索这类订阅仓、合并目录、过滤成人，输出 fnStream idj
订阅格式 {name, plugins:[{id,name,version,type,adult,description,manifest}]}
（manifest 解析为绝对 raw URL，fnStream 导入时拉 .idjplugin 整包）。

只生成目录，不安装、不内置成人源。

过滤口径（2026-12-22 真实搜索验证）：
- adult=true 直接剔除（官方仓 74 条中 61 条成人，标记可靠；
  名字看不出成人的条目也靠此字段剔除，只靠关键词会漏）
- id/name/description/manifest 命中成人关键词表剔除（防 adult 漏标）
- type=novel/music 剔除（fnStream 影视库导入时本就过滤小说/音乐，
  留着只会在导入结果里刷 filtered 错误）
- 无根 subscription.json/index.json 的仓剔除（备份仓/散包仓非订阅源）
- 按 id 去重，官方仓 my-name-is-alan/idj-plugins 优先，其余按 star
- 结果为空时报错退出、不覆盖旧 subscription.json（防搜索故障清空订阅）
"""
import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

ADULT_WORDS = ["adult", "18+", "nsfw", "porn", "xxx", "missav", "jav",
               "hentai", "hanime", "xvideos", "youporn", "eporner",
               "spankbang", "xhamster", "cam4", "stripchat", "onlyfans",
               "成人", "色情", "福利", "夜色", "蜜桃", "麻豆", "天美",
               "皇冠", "黄果", "野果", "探花", "黑料", "吃瓜", "爆料",
               "四虎", "每日大赛", "91porn", "911bl", "黄豆", "禁果"]
QUERIES = ["idj-plugins in:name", "iduanju-plugins in:name",
           "idj-sources in:name", "idj-subscription in:name",
           "iduanju-sources in:name"]
# 官方仓优先去重（其余镜像/合集同 id 条目让位）
PRIORITY_REPOS = ["my-name-is-alan/idj-plugins"]
FILTER_TYPES = {"novel", "music"}
TOKEN = os.environ.get("GITHUB_TOKEN", "")


def _get_json(url: str):
    headers = {"Accept": "application/vnd.github+json",
               "User-Agent": "idj-subscription-discover"}
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def is_adult(entry: dict) -> bool:
    if entry.get("adult") is True:
        return True
    text = " ".join(str(entry.get(k) or "") for k in
                    ("id", "name", "description", "manifest")).lower()
    return any(w in text for w in ADULT_WORDS)


def search_github(query: str) -> list[dict]:
    url = ("https://api.github.com/search/repositories?q="
           + urllib.parse.quote(query) + "&per_page=50")
    return _get_json(url).get("items", [])


def fetch_catalog(full: str) -> dict | None:
    """读订阅仓根目录 subscription.json（回退 index.json）。

    走 Contents API（api.github.com），无 token 时亦可（限额低）。
    不存在/解析失败/无 plugins 数组返回 None（非订阅仓）。
    """
    for path in ("subscription.json", "index.json"):
        url = f"https://api.github.com/repos/{full}/contents/{path}"
        try:
            data = _get_json(url)
            text = base64.b64decode(data["content"]).decode("utf-8", "replace")
            obj = json.loads(text)
        except (urllib.error.HTTPError, urllib.error.URLError,
                ValueError, KeyError, TypeError):
            continue
        if isinstance(obj, dict) and isinstance(obj.get("plugins"), list):
            return obj
    return None


def _abs_manifest(repo: dict, manifest: str) -> str:
    manifest = manifest.strip()
    if manifest.startswith(("http://", "https://")):
        return manifest
    full = repo.get("full_name") or ""
    branch = repo.get("default_branch") or "main"
    return (f"https://raw.githubusercontent.com/{full}/{branch}/"
            + manifest.lstrip("/"))


def build_subscription(repos: list[dict], catalog_fn=fetch_catalog,
                       stats: dict | None = None) -> dict:
    # 去重仓 + 排序：官方优先，其余 star 降序
    uniq = {}
    for repo in repos:
        full = repo.get("full_name") or ""
        if full and not repo.get("archived"):
            uniq.setdefault(full, repo)
    ordered = sorted(
        uniq.values(),
        key=lambda r: (PRIORITY_REPOS.index(r["full_name"])
                       if r["full_name"] in PRIORITY_REPOS
                       else len(PRIORITY_REPOS),
                       -(r.get("stargazers_count") or 0)))
    plugins, seen = [], set()
    for repo in ordered:
        full = repo["full_name"]
        catalog = catalog_fn(full)
        if catalog is None:
            print(f"skip no catalog: {full}")
            if stats is not None:
                stats.setdefault("no_catalog", []).append(full)
            continue
        kept = dropped_adult = dropped_type = dropped_dup = 0
        for p in catalog["plugins"]:
            if not isinstance(p, dict):
                continue
            pid = str(p.get("id") or "").strip()
            manifest = str(p.get("manifest") or "").strip()
            if not pid or not manifest:
                continue
            if is_adult(p):
                dropped_adult += 1
                continue
            if str(p.get("type") or "").strip().lower() in FILTER_TYPES:
                dropped_type += 1
                continue
            if pid in seen:
                dropped_dup += 1
                continue
            seen.add(pid)
            kept += 1
            plugins.append({
                "id": pid,
                "name": str(p.get("name") or pid),
                "version": str(p.get("version") or ""),
                "type": str(p.get("type") or "video"),
                "adult": False,
                "description": str(p.get("description") or ""),
                "manifest": _abs_manifest(repo, manifest),
            })
        print(f"{full}: kept={kept} adult={dropped_adult} "
              f"type={dropped_type} dup={dropped_dup}")
        if stats is not None:
            stats.setdefault("repos", []).append(
                {"repo": full, "kept": kept, "adult": dropped_adult,
                 "type": dropped_type, "dup": dropped_dup})
    plugins.sort(key=lambda p: (p["type"], p["id"]))
    return {"name": "idj 自动发现（已过滤成人）", "plugins": plugins}

# ---- 测活：每日对保留条目的 manifest URL 做存活探测 ----
# 口径：HEAD 探测（405/501 回退 GET Range），超时 10s，失败重试一次；
# 当日仍失败 fail_streak+1，连续 DEAD_STREAK 天失败才剔除（防误杀），
# 剔除条目进 subscription.json 顶层 removed（带 streak 持久化，防次日
# 重新发现又复活；探测恢复则自动回到清单）。若 >=80% 条目同时失败
# 判定为网络/上游整体故障，当日不计数、标 unknown。
import concurrent.futures as _cf
import datetime as _dt
import time as _time

PROBE_TIMEOUT = 10
DEAD_STREAK = 3


def probe_url(url: str, timeout: int = PROBE_TIMEOUT) -> dict:
    """探测单个 URL 可达性，返回 {ok, http_status, latency_ms, error}。"""
    if not str(url).startswith(("http://", "https://")):
        return {"ok": False, "http_status": None, "latency_ms": None,
                "error": "bad url"}
    last = None
    for method in ("HEAD", "GET"):
        headers = {"User-Agent": "subscription-health-probe"}
        if method == "GET":
            headers["Range"] = "bytes=0-0"
        req = urllib.request.Request(url, method=method, headers=headers)
        t0 = _time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                if method == "GET":
                    r.read(1)
                return {"ok": 200 <= r.status < 400,
                        "http_status": r.status,
                        "latency_ms": int((_time.monotonic() - t0) * 1000),
                        "error": None}
        except urllib.error.HTTPError as e:
            last = {"ok": False, "http_status": e.code,
                    "latency_ms": int((_time.monotonic() - t0) * 1000),
                    "error": f"HTTP {e.code}"}
            if e.code in (405, 501) and method == "HEAD":
                continue  # 不支持 HEAD，回退 GET
            return last
        except Exception as e:  # 超时/DNS/连接重置等
            return {"ok": False, "http_status": None,
                    "latency_ms": int((_time.monotonic() - t0) * 1000),
                    "error": type(e).__name__}
    return last


def _probe_entry(entry: dict, probe_fn) -> dict:
    r = probe_fn(entry.get("manifest") or "")
    if not r["ok"]:
        r = probe_fn(entry.get("manifest") or "")  # 当日重试一次防抖动
    return r


def apply_health(entries: list, old: dict, list_key: str,
                 probe_fn=probe_url, today: str | None = None):
    """给条目加 health 字段，连续失败达阈值的移入 removed。

    返回 (kept, removed)。old 为上一版 subscription.json（读 fail_streak）。
    """
    today = today or _dt.datetime.now(_dt.timezone.utc).date().isoformat()
    old_streak = {}
    for e in (old.get(list_key) or []) + (old.get("removed") or []):
        if isinstance(e, dict) and e.get("id"):
            old_streak[e["id"]] = int((e.get("health") or {})
                                      .get("fail_streak") or 0)
    with _cf.ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(lambda e: _probe_entry(e, probe_fn), entries))
    fails = sum(1 for r in results if not r["ok"])
    outage = len(entries) >= 3 and fails >= 0.8 * len(entries)
    if outage:
        print(f"health: {fails}/{len(entries)} failed, "
              "suspected outage, streak not counted")
    kept, removed = [], []
    for entry, r in zip(entries, results):
        streak = old_streak.get(entry["id"], 0)
        if r["ok"]:
            status, streak = "alive", 0
        elif outage:
            status = "unknown"
        else:
            streak += 1
            status = "dead" if streak >= DEAD_STREAK else "degraded"
        entry["health"] = {"status": status,
                           "http_status": r["http_status"],
                           "latency_ms": r["latency_ms"],
                           "checked_at": today,
                           "fail_streak": streak,
                           "error": r["error"]}
        print(f"health {entry['id']}: {status} "
              f"http={r['http_status']} {r['latency_ms']}ms streak={streak}")
        (removed if status == "dead" else kept).append(entry)
    return kept, removed


def load_old_subscription(path: str = "subscription.json") -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            obj = json.load(f)
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError):
        return {}


def _selftest():
    repos = [
        {"full_name": "my-name-is-alan/idj-plugins", "stargazers_count": 134,
         "default_branch": "main"},
        {"full_name": "someone/idj-plugins", "stargazers_count": 1,
         "default_branch": "main"},
        {"full_name": "someone/backup", "stargazers_count": 0,
         "default_branch": "main"},
    ]
    catalogs = {
        "my-name-is-alan/idj-plugins": {"name": "官方", "plugins": [
            {"id": "com.hongguo", "name": "红果短剧", "type": "shortdrama",
             "adult": False, "manifest": "packages/hongguo.idjplugin"},
            # 名字看不出成人，adult=true 必须剔除
            {"id": "com.yeguo", "name": "野果", "type": "video",
             "adult": True, "manifest": "packages/yeguo.idjplugin"},
            # adult 漏标，关键词剔除
            {"id": "com.missav", "name": "MissAV", "type": "video",
             "adult": False, "manifest": "packages/missav.idjplugin"},
            {"id": "com.music", "name": "音乐", "type": "music",
             "adult": False, "manifest": "packages/music.idjplugin"},
        ]},
        "someone/idj-plugins": {"name": "合集", "plugins": [
            # 与官方同 id，去重让位官方
            {"id": "com.hongguo", "name": "红果短剧", "type": "shortdrama",
             "adult": False, "manifest": "hongguo.idjplugin"},
            {"id": "com.4kvm", "name": "4KVM", "type": "video",
             "adult": False, "manifest": "4kvm.idjplugin"},
        ]},
        "someone/backup": None,  # 无目录
    }
    sub = build_subscription(repos, lambda full: catalogs.get(full))
    ids = [p["id"] for p in sub["plugins"]]
    assert ids == ["com.hongguo", "com.4kvm"], ids
    assert sub["plugins"][0]["manifest"] == (
        "https://raw.githubusercontent.com/my-name-is-alan/idj-plugins"
        "/main/packages/hongguo.idjplugin")
    assert all(p["adult"] is False for p in sub["plugins"])
    # 测活：连续失败达阈值剔除、恢复复活、全网故障不计数
    def _ok(url):
        return {"ok": True, "http_status": 200, "latency_ms": 5,
                 "error": None}
    def _bad(url):
        return {"ok": False, "http_status": 404, "latency_ms": 5,
                 "error": "HTTP 404"}
    e = [{"id": "a", "manifest": "https://x/a"},
         {"id": "b", "manifest": "https://x/b"},
         {"id": "c", "manifest": "https://x/c"},
         {"id": "d", "manifest": "https://x/d"}]
    old = {"plugins": [{"id": "a", "health": {"fail_streak": 2}}],
           "removed": [{"id": "b", "health": {"fail_streak": 5}}]}
    kept, removed = apply_health(
        [dict(x) for x in e], old, "plugins",
        probe_fn=lambda u: _ok(u) if u.endswith(("/b", "/c", "/d"))
        else _bad(u), today="2026-12-23")
    assert [x["id"] for x in removed] == ["a"], removed  # 2+1 达阈值
    assert kept[0]["health"]["status"] == "alive"  # b 恢复复活 streak 清零
    assert kept[0]["health"]["fail_streak"] == 0
    kept, removed = apply_health([dict(x) for x in e], {}, "plugins",
                                 probe_fn=_bad, today="2026-12-23")
    assert not removed and all(
        x["health"]["status"] == "unknown" for x in kept)  # 全挂不误杀
    print("selftest OK", json.dumps(sub, ensure_ascii=False))


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        _selftest()
        raise SystemExit
    repos = []
    for q in QUERIES:
        repos += search_github(q)
    sub = build_subscription(repos)
    old = load_old_subscription()
    kept, removed = apply_health(sub["plugins"], old, "plugins")
    sub["plugins"] = kept
    sub["removed"] = removed
    if not sub["plugins"]:
        print("ERROR: 0 plugins found, keep old subscription.json",
              file=sys.stderr)
        raise SystemExit(1)
    with open("subscription.json", "w", encoding="utf-8") as f:
        f.write(json.dumps(sub, ensure_ascii=False, indent=1) + "\n")
    print(f"plugins: {len(sub['plugins'])} -> subscription.json")
