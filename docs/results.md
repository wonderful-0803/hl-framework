# 缓存准入实验

这是一个可离线复现的合成示例。项目自带[模拟器](../hl/templates/cache/judge/judge.py)、[提案程序](../hl/templates/cache/agent/propose.py)和[基线策略](../hl/templates/cache/baseline/policy.py)。提案程序根据反馈在事先实现的几条路线之间选择。

从仓库根目录执行以下命令。运行前确认目标目录尚不存在。

~~~bash
python3 -m hl init ./cache-run
python3 -m hl -p ./cache-run start
python3 -m hl -p ./cache-run loop --steps 3
python3 -m hl -p ./cache-run replay r1-compact
python3 -m hl -p ./cache-run freeze
python3 -m hl -p ./cache-run accept
python3 -m hl -p ./cache-run audit
python3 -m hl -p ./cache-run report
~~~

打开 `cache-run/.hl/report.html`，点击候选查看动作变化，切换到冻结验收查看新请求流。想复查保留的策略，可以执行 `python3 -m hl -p ./cache-run restore stable ./cached-policy`。

## 结果与局限

目标为减少总回源数。硬约束为每条请求流的请求数不变，最后一轮访问的缺失次数不能上升。主指标相同才比较写入量。缓存使用 LRU 淘汰，策略只能看到当前键、驻留键和前 12 次请求。每次评测重新启动策略进程并按顺序推进缓存，策略动作会改变后续可见状态。

| 策略 | 开发回源 / 813 次请求 | 开发写入 | 末轮退步的轨迹 | 去留 |
|---|---:|---:|---:|---|
| 初始 LRU | 288 | 288 | 0 | 对照 |
| 固定缓存内容 | 371 | 82 | 6 | 违反约束 |
| 复用最近的键，旧热点消失后也准入 | 284 | 127 | 0 | 首次改善 |
| 只在近期出现过时准入 | 272 | 115 | 0 | 冻结，复测一致 |

冻结后，36 条合成请求流共 1,674 次请求。基线回源 603 次，候选 535 次，减少 68 次，约 11.28%。写入 603 → 221。两边最后一轮都没有缺失。按轨迹看，24 条改善，12 条退步。开发集的 6 个热点切换样本全部增加了回源，因为首次出现的新键更晚才写入。下一轮应单独评价切换初期的代价。当前约束只保护末轮。样本来自同一个生成器，绝对收益不代表生产命中率。
