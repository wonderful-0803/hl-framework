# 接入已有评测或状态机

在私有临时目录中编写计划。`name`、`goal`、`why`、`oracle`、`sources` 同普通计划。其他字段全部换成 `"native":"adapter"`。`adapter` 相对于计划路径，使用以下文件。`hl.json` 的 name、goal 必须与计划一致。

~~~text
adapter/
  hl.json
  judge/score.py
  data/dev/manifest.json
  data/gate/manifest.json   可选
~~~

~~~json
{
  "schema":1, "name":"planner", "goal":"降低积压，逐场景不增加超期",
  "command":["{python}","-I","-B","score.py"],
  "objective":{"key":"backlog","direction":"min"},
  "guards":{"late":"min"},
  "budget":{"candidates":3,"calls":8,"timeout_s":30,"jobs":1}
}
~~~

- `sources` 从业务项目复制到策略副本。评测脚本和必要的冻结依赖放在 judge，保留框架生成的 provenance.json 文件名。只复制获准的必要内容。脚本应在临时目录搭建干净项目，调用真实策略与原有离线回放或测试。判定任务要求、回归和预算，区分运行失败与低分。数据和策略输入目录保持不变。
- 每组 `manifest.json` 至少含 `{"dataset":"dev-a","count":2}`。count 与评测行数一致。样本放在该组目录。手动验证开发与留出无重叠，框架的整组摘要检查不能排除部分重叠。无独立数据时省略整个 gate 目录。
- 评测进程在 judge 副本中启动。标准输入收到单个 `{"schema":1,"policy":"绝对策略副本路径","data":"单组数据副本路径"}`。仅给策略运行时允许的观测。进程成功时标准输出一个对象，例如以下两行，日志走 stderr。

~~~json
{"schema":1,"rows":[
  {"id":"a","ok":true,"metrics":{"backlog":4,"late":0},"group":"peak","action":"batch"},
  {"id":"b","ok":true,"metrics":{"backlog":1,"late":0},"group":"normal","action":"single"}
]}
~~~

id 唯一且版本间稳定。所有行提供同一组有限数字。主指标对行求和，guards 逐行约束，取 min、max 或 same。ok 表示不可违反的底线，基线也须满足。开发反馈可加 evidence。涉及噪声时用固定种子或预先约定的重复测量生成可复核结果，开发复测不一致会停止晋级。需要外部服务时先核对数据和调用权限。计划就绪后回到 [首轮步骤](onboard.md)。
