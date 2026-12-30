# HL Framework · 0.2.0

HL Framework 是一个本地启发式学习（Heuristic Learning）实验框架。项目提供可改的策略与可信评测命令。Codex 或本地提案程序读取开发反馈、修改策略。框架保留对照、执行实验、检查逐例约束、管理冻结和验收。所有晋级都只发生在实验库。

[自动接入](docs/onboarding.md) · [评测协议](docs/protocol.md) · [缓存实验与结果](docs/results.md) · [最小接入示例](hl/templates/starter) · [MIT 许可证](LICENSE)

## 在 Codex 里用一句话接入

在 Linux 或 macOS 上准备 Python 3.11 以上版本。克隆框架后在本仓库根目录运行一次 `python3 tools/install_skill.py`。安装器将通用技能与单文件工具写入个人技能目录，遇到已有的同名技能会停止，保留原文件。

在要改进的项目里打开 Codex 新对话，告诉它

> 给这个项目接入 HL

Codex 会阅读实际调用链和公开测试，选择一个有可信反馈的决策，建立 `.hl-lab/<目标>/`，跑基线，基于开发错误修改候选并实测。工具按条件复测和验收，留下 `DECISION.md`、`.hl/HS.md` 与 `.hl/report.html`。改动限定在实验副本。缺少独立验收数据时只交付开发结果。没有可靠评测依据时说明具体缺口。

见[安装和工作流程](docs/onboarding.md)。未启用技能自动匹配时，可显式说“用 $hl 给这个项目接入 HL”。只读选题用 `python3 -m hl scan /path/to/project`。

## 先花一分钟跑通

准备 Linux 或 macOS 和 Python 3.11 以上版本。框架运行仅依赖标准库。已在 Linux 上验证 3.11 与 3.14。直接从源码运行，无需安装，也不需要 API 密钥。

~~~bash
git clone https://github.com/wonderful-0803/hl-framework.git
cd hl-framework
python3 -m hl demo ./my-first-hs
python3 -m hl -p ./my-first-hs status
python3 -m hl -p ./my-first-hs audit
~~~

目录须为新目录。打开 `my-first-hs/.hl/report.html`，切换开发对照、冻结验收，点选候选，展开分歧样本。演示会依次运行基线、三次本地提案与实测、冻结、成对验收、复核，没有云端调用。提案器使用预先实现的探索路线，根据上一条反馈选择下一条规则。没有隐式启动模型或驻留服务。

## 手动接入自己的项目

先在仓库旁新建一个实验目录，按例子跑通。要接业务时创建第二个新目录，在 start 前替换业务文件。运行前审阅策略和评测器，只在可信代码上执行。

~~~bash
python3 -m hl init ./search-hs --template starter
python3 -m hl -p ./search-hs start
python3 -m hl -p ./search-hs batch plan.json
python3 -m hl -p ./search-hs freeze
python3 -m hl -p ./search-hs accept
python3 -m hl -p ./search-hs report
python3 -m hl -p ./search-hs restore stable ./verified-policy
~~~

starter 是一个大小写敏感的索引查询示例。候选优先精确命中，再尝试无歧义的大小写折叠。开发和验收都保护已有正确结果。可在 [模板目录](hl/templates/starter) 查看最小实现。

| 要替换的内容 | 职责 |
|---|---|
| `hl.json` | 定义目标、评测命令、主指标、不可退步项、并发和预算 |
| `baseline/` | 足以恢复当前策略的源码、补丁或模型配置。每次在副本中运行 |
| `judge/` | 项目自己的执行和计分代码。接收策略目录和一组数据，返回 JSON |
| `data/dev/` 与 `data/gate/` | 可反复查看的开发数据和冻结后仅使用一次的验收数据，也可用外部评测任务的描述文件 |
| `candidates/名称/` | 待试的新版本。可以由 Codex 从稳定版恢复后修改 |
| `agent/` 可选 | 本地提案程序。只拿到开发反馈、当前领先策略副本与输出目录 |

程序和评测器之间通过命令行与 JSON 通信。无需把一个搜索服务、编译器或 TypeScript 应用改写成按帧执行的环境。只有汇总分时使用评测服务授权的汇总结果，按协议注明分母和限制。没有可信评价标准时先补反馈。

## 如何让 Codex 持续参与

初始化会在实验目录中生成 `AGENTS.md`。在该目录开启 Codex 对话，提供当次目标和允许修改的范围。仓库自带的指令足以指导手动迭代。若已安装本仓库的 [`$hl` 技能](skills/hl)，也可以在下列提示前加上它。

> 使用本项目的 HL Framework。先读 AGENTS.md、hl.json 和 .hl/HS.md，核对稳定版，查看 context 里的开发失败。最多试三个不同机制的策略，先说清会在哪个输入上产生分歧。只改候选副本，保留一个简化机会。不读取验收数据。满足开发约束才 freeze，使用一份新验收组做一次 accept。最后 audit、report 并用 note 记录经验。不要部署、调用付费服务或修改生产默认值。

第一次先 start，已有研究先 status。下面用源码根目录运行的命令演示一次手动提案。工作区设为已启动且仍处于开发阶段的项目。

~~~bash
python3 -m hl -p ./study context > feedback.json
python3 -m hl -p ./study restore stable ./study/candidates/v2
# 在新目录中修改策略，保留独立的评测程序。
python3 -m hl -p ./study trial v2 --parent stable \
  --hypothesis "只让近期重复的键进入已满缓存，可保留热键" \
  --probe "扫描后重访旧键，应比直接替换少回源" \
  --reject "任何尾部退化或没有总收益"
python3 -m hl -p ./study replay v2
~~~

`trial` 记录单个提案，`batch plan.json --jobs 2` 同时评测独立候选，`loop --steps 3` 则调用项目自行配置的提案程序。三条路径复用同一套评测和保留规则。可以多轮修改代码，也可以更换提案器。框架不会替你发起付费的模型会话。

## 何时算学到了东西

1. `start` 固定协议并复测稳定版。首轮从 baseline 取起点。之后继承上轮获准的策略快照。
2. `trial`、`batch` 或 `loop` 产生开发证据。所有候选均与同一轮基线配对。累计分数上涨也不能抵消任一硬约束失败。
3. `freeze` 锁定领先候选，也可以写明版本名。没有改进时用 `close "原因"` 结束。可用 `replay 版本名` 检验确定性。
4. `accept` 用同一份验收组运行基线和冻结版。只有再次满足改进标准才替换实验库的 stable 指针。证据不足或退化则保留原版本，已消耗的验收组不可重试。
5. `audit` 从记录复算，`report` 生成离线看板，`restore stable 新目录` 导出策略。没有自动合并、发布或覆盖工作树的步骤。
6. 新增 `data/next-set/manifest.json` 和真正未使用的样本，再执行 `start --gate next-set`。历史验收结果用于开发后只能当回归证据。

## 留下哪些东西

| 文件 | 用途 |
|---|---|
| `.hl/HS.md` | 自动生成的当前选择、失败方向和下一步 |
| `.hl/trials.jsonl` | 人和脚本可读的执行账本，含父版本、开始时间、预算和去留 |
| `.hl/state.json` | 权威状态，原子替换，带内容摘要 |
| `.hl/snapshots/` | 按内容保存的完整策略目录，可导出 |
| `.hl/runs/` | 逐次评分证据。验收组删除动作与诊断，并以摘要替代标识 |
| `.hl/report.html` | 离线交互看板，执行 report 后更新 |

想复用一条经验，先审阅并精简其内容，再使用 `note 经验.json` 保存，`export-note 1 导出.json` 导出。另一项目用 `note 导出.json` 显式导入。[示例](examples/notes)包含触发条件、检查办法、适用边界与反例。不要把原项目私有样本带入其他项目。

## 工程入口

~~~bash
python3 -B -m unittest discover -s tests -v
python3 tools/build.py dist/hl.pyz
python3 dist/hl.pyz --version
# 跑过上面的两个示例后，可将两份报告合并。
python3 tools/compare_reports.py joint.html ./my-first-hs ./search-hs
~~~

将生成的 `dist/hl.pyz` 复制到其他机器时，只需在目标机准备兼容的 Python 环境和项目依赖。也提供 pyproject.toml，可在自己的虚拟环境执行 `python3 -m pip install .` 获得 `hl` 命令。命令行与 Codex 的 `$hl` 技能各自独立。

**使用边界**　每次执行使用独立临时目录、精简环境变量、进程超时和前后摘要检查。相同操作系统用户仍可能访问其他路径、网络与进程。涉及不可信代码或真正盲测时，隔离工作区、独立评测账号或外部评测服务由项目方提供。不要把密钥放进策略、配置、异常日志、看板或导出的经验。首版侧重可控的本地实验。详见[协议与限制](docs/protocol.md)。

## 方法参考

框架的实验方法受 Jiayi Weng 的 [Learning Beyond Gradients](https://trinkle23897.github.io/learning-beyond-gradients/) 和 [Beating Neural Nets with Code](https://trinkle23897.github.io/beating-neural-nets/) 启发。本仓库是独立实现。
