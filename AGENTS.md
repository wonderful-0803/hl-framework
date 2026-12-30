# HL Framework 开发约定

框架用于在受信任的本地项目中迭代程序策略。先读 README.md 和 docs/protocol.md。代码只使用 Python 3.11 以上标准库。对框架做工程维护，先运行 python3 -B -m unittest discover -s tests -v。更改协议时同步更新样例、解析器、审计器和文档。改动包内代码或模板后用 python3 tools/build.py dist/hl.pyz 重新生成单文件版并从新建的临时目录运行 demo。

优化具体策略时，遵照实验项目的 AGENTS.md，若已安装 $hl 技能则结合使用。在新的实验目录工作。禁止把候选覆盖到业务源码，禁止将已使用的验收数据称作新盲测。不要在未授权的情况下连接云服务、使用其他项目的私有数据或增加长期后台任务。
