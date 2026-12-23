# idj 订阅自动发现（已过滤成人）

## 需求
GitHub 自动搜索 idj 插件订阅仓 → 过滤成人 → 形成订阅 → 导入 fnStream。

## 现状调研
- fnStream 已有 idj 导入（proxy/idj.py，完整版特性 IDJ）：订阅 JSON
  `{name, plugins:[{id,name,version,type,adult,manifest}]}`，manifest 可为
  .idjplugin 整包或 manifest.json（同目录 entry.js），导入时并发下载、
  integrity 校验、type/adult 以 manifest 显式标记为准；影视库过滤
  novel/music 类型。
- idj 生态与 guoapp 不同：没有统一模块组织，插件以 .idjplugin 整包托管
  在各订阅仓，仓根 subscription.json（少数 index.json）即目录，条目
  带 adult 字段。官方仓 my-name-is-alan/idj-plugins（74 条，61 条成人），
  另有 feyakit / StudyOnway 镜像、sunjun0621 私人库（216 条）、
  yuliflora / ericto888 / 9889680-pixel / one9527art 等合集仓。

## 设计
1. 发现：GitHub Search API 五组查询（idj-plugins / iduanju-plugins /
   idj-sources / idj-subscription / iduanju-sources in:name），逐仓读根
   subscription.json（回退 index.json），无目录的备份仓/散包仓剔除。
2. 过滤成人：adult=true 直接剔除（名字看不出成人的条目靠此字段，
   只靠关键词会漏）；id/name/description/manifest 命中成人关键词表
   再剔除（防漏标）；type=novel/music 剔除（fnStream 影视库不用）。
3. 生成订阅：按 id 去重（官方仓优先，其余按 star），manifest 解析为
   绝对 raw URL，输出 fnStream idj 订阅格式 subscription.json。
4. 调度：GitHub Actions 每日自动跑（见下），结果为空报错不覆盖旧清单。
5. 安全：只生成目录不自动安装，导入仍走 fnStream 现有流程。

## 原型
discover.py：搜索→读目录过滤成人→生成 subscription.json。
离线自测含成人过滤/去重用例（`python3 discover.py --selftest`）。

## 每日自动更新
GitHub Actions `.github/workflows/daily.yml` 每日 03:17 UTC
（北京时间 11:17）自动运行 discover.py，有变化时提交
subscription.json；也可在 Actions 页手动触发（workflow_dispatch）。
搜索结果为空时脚本报错退出，不覆盖旧清单。

订阅 URL：https://raw.githubusercontent.com/funwukong/idj-subscription/main/subscription.json

## 测活
每日 discover.py 对每个保留条目的 manifest URL 做存活探测（HEAD，405/501 回退 GET Range，超时 10s，失败重试一次，8 并发），结果写条目 `health` 字段：`status`（alive/degraded/dead/unknown）、`http_status`、`latency_ms`、`checked_at`、`fail_streak`、`error`。连续 3 天失败才剔除（防误杀），剔除条目进顶层 `removed`（带 fail_streak 持久化，防次日重新发现复活；探测恢复自动回到清单）。单日 >=80% 条目同时失败判定网络/上游整体故障，当日不计数标 `unknown`。
