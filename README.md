# 小团队项目应变智能体

华为 ICT 大赛创新赛题 2 的本地原型。以校园创客开放日为例，当容量、主讲人或截止时间发生变化，系统核对证据，定位受影响任务，检查备选方案，再将经负责人确认的方案转成执行清单。

```text
app/case.py      活动事实、证据、任务依赖和方案规则
app/changes.py   本地变更识别和结构化字段校验
app/planner.py   影响传播、方案检查和估算排程
app/service.py   方案确认、任务跟踪与状态保存
app/server.py    本机 HTTP API 与页面服务
app/agentarts.py AgentArts 工作流调用与结果校验
web/             中文交互演示
```

## 运行

使用 Python 3.10 或更新版本，无需安装第三方包。Windows 上可以双击 `start-demo.cmd` 打开演示，也可以在项目目录执行以下命令。

```powershell
python -m app.server
```

打开 <http://127.0.0.1:8765>。可用 `--port` 更换端口，用 `--state-file` 指定其他状态文件。默认进度保存在 `data/state.json`。

## 演示顺序

1. 使用「场地限额缩水」样例并点击分析。报名人数为 160 人，现场限额降为 80 人。分场和线上直播可以执行，备用场地待确认。
2. 再使用「主讲人只能讲一场」样例。分场方案因主讲档期不足被拦截。
3. 采用「现场加线上直播」，按前置依赖标记任务完成。
4. 重置后，分别试用「关键人员退出」和「准备截止提前」。活动数据为演示用样例。

准备时长按给定的任务依赖和负责人排程估算，假设每个负责人一次执行一项任务。方案通过检查表示满足样例的已知条件。

运行中的方案遇到新条件会归档，下一轮影响分析从刚才的执行清单出发。这能覆盖直播联调等首次调整时新增的任务。

接入华为云请参见 [AgentArts 工作流配置](docs/agentarts.md)。默认运行本地模式。当前提供的是单项目演示，初始资料、任务定义与备选方案放在 `app/case.py` 中。

## 测试

```powershell
python -m unittest discover -s tests -v
```

测试覆盖变更分析、方案校验、任务依赖、进度重载、HTTP 请求处理以及按官方接口构造的 AgentArts 模拟响应。联调真实工作流需要已部署的 AgentArts 应用和调用凭证。

## 恢复 Git 历史

分发包内的 `project-change-agent.bundle` 包含完整提交历史。解压后可在该目录运行 `git clone project-change-agent.bundle project-change-agent-repo`，得到可继续开发的仓库。
