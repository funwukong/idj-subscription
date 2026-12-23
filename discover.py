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
    print("selftest OK", json.dumps(sub, ensure_ascii=False))


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        _selftest()
        raise SystemExit
    repos = []
    for q in QUERIES:
        repos += search_github(q)
    sub = build_subscription(repos)
    if not sub["plugins"]:
        print("ERROR: 0 plugins found, keep old subscription.json",
              file=sys.stderr)
        raise SystemExit(1)
    with open("subscription.json", "w", encoding="utf-8") as f:
        f.write(json.dumps(sub, ensure_ascii=False, indent=1) + "\n")
    print(f"plugins: {len(sub['plugins'])} -> subscription.json")
