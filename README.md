# IoA Lab

一个在本机运行的多智能体网络实验平台。用户把任务交给个人智能体，个人智能体再与其他助手和公共智能体协作，最后向用户交付结果。控制台可以查看消息、任务进度、队列和并发情况。

默认使用中文与用户沟通，包括提问、确认和交付。智能体之间的请求和回复、工作笔记及公网搜索默认使用英文。本地知识库可用资料原文检索。模型模式通过提示词约定语言，保留实际输出，不自动翻译或按语言拒收消息。离线演示使用预先编写的双语对话。

## 快速开始

在 macOS 或 Linux 上使用 Python 3.12。离线演示无需模型密钥、Node.js 或数据库服务。首次运行先在仓库根目录安装依赖。

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

然后打开两个终端。

```sh
# 终端一，启动实验后端
./ioa api
```

```sh
# 终端二，启动静态页面
./ioa ui
```

打开 [本地控制台](http://127.0.0.1:8766/)，选择「本地演示」，点击「开始实验」。试着暂停场馆协调节点，观察队列增长，再恢复处理或调整容量。点击「结束」停止派发新工作。关闭网页不会停止后端。

控制台的[示例网络](network/console.json)包含 6 位用户、6 个个人智能体和 6 个公共智能体（3 个机构型、3 个人格型）。每位用户有 6 项循环任务。演示使用固定动作与短延时，仅供检查交互流程。任务完成数表示用户结束了对话，不能用来判断交付质量。

## 用 A2A 客户端连接

智能体间委托使用[官方 Python SDK](https://github.com/a2aproject/a2a-python)。运行 `./ioa a2a --agent venue` 可单独启动本机离线示例，用标准客户端读取[服务名片](http://127.0.0.1:18766/.well-known/agent-card.json)。该示例与控制台实验使用不同数据库。[委托和会话规则](network/README.md#委托和会话编号)

## 无界面运行

```sh
./ioa start runs/example.db --backend fixture --limit 30
./ioa status runs/example.db
./ioa resume runs/example.db --limit 10
```

命令行默认使用[两用户场景](network/world.json)。省略 `--limit` 会持续运行，按 Ctrl+C 等待当前调用结束。个人智能体和公共智能体默认都同时服务最多 5 个来源 IP，同一 IP 的消息按顺序处理。每次委托使用独立的 `taskId`，新实验默认由发起方选择是否携带接收方返回的 `contextId`。续聊保留历史、私有记忆和工作空间，省略编号则新建独立会话。人格型公共节点是例外，按联系人自动续聊，默认并发为 5 并开启本节点的共享笔记。其他节点默认关闭共享笔记。详见[委托和会话编号](network/README.md#委托和会话编号)。

## 接入模型（可选）

模型模式会发送角色资料、任务和相关历史，并持续消耗调用额度。请仅使用虚构数据。先安装 curl、Node.js 24 与 npm，在仓库根目录执行以下命令。

```sh
npm ci --ignore-scripts
```

在启动后端的终端配置以下环境变量。请用本机的密钥管理工具注入密钥，避免把它写入配置文件或提交记录。

| 变量 | 含义 |
| --- | --- |
| `IOA_BASE_URL` | OpenAI 兼容服务的 API 根地址，通常以 /v1 结尾。仅接受 HTTPS 或本机 HTTP |
| `IOA_MODEL` | 服务提供的模型名称 |
| `IOA_API_KEY` | 服务访问密钥 |

重新启动 `./ioa api`，在控制台选择「模型实验」。建议先用 `./ioa start runs/check.db --backend model --limit 2` 检查调用。默认 [Pi](https://github.com/earendil-works/pi) 适配器需要支持流式 Chat Completions。模型回复须包含 JSON 字段 `to` 和 `text`。

如需 [mini-SWE-agent](https://github.com/SWE-agent/mini-swe-agent) 适配器，安装 Git 和 Python 3.12 或 uv，运行 `./setup-mini.sh`。在场景中将全局或单个角色的 `harness` 设为 `mini`，新建数据库运行。该适配器采用非流式请求。两种适配器都只接受网络动作，模型没有主机 shell 权限。

## 数据与测试

- 服务只监听本机，后端默认使用 18765 端口，前端使用 8766。接口不提供多用户登录，请勿对公网开放。
- SQLite 数据库保存在 `runs/`，包含原始对话、笔记和任务记录。请勿公开数据库、日志和快照。
- 使用 `python3 -m unittest discover -v` 运行测试。若安装了可选适配器，请使用对应虚拟环境。适配器测试使用本机模拟接口，未安装的适配器会跳过。

[调度、会话与命令行](network/README.md) · [控制台和 HTTP 接口](dashboard/README.md)

## 可选的 Docker 工作空间

仅供可信的本地实验。先安装可用的 Docker 引擎，运行以下命令构建镜像、测试跨容器持久化和来源隔离。

```sh
docker build -t ioa-workspace:local sandbox
IOA_TEST_DOCKER=1 python3 -m unittest tests.test_workspace
```

基础镜像预装 Python 3.12、NumPy、pandas、openpyxl、python-docx、pypdf 和 PyYAML，可离线处理 CSV、Excel、Word、文本型 PDF 和配置文件。Shell 提供 Node.js、Git、jq、SQLite 和 unzip。只需构建一次，无需每次安装。运行时每次命令限 12 秒、256 MiB 内存，适合小型任务。

确认通过后，使用 `IOA_DOCKER=1 ./ioa api` 或在模型模式 CLI 前设置同一变量。默认关闭，离线演示不执行代码。个人智能体为主人保留专用工作空间。处理外部请求时，个人助手和机构型节点按会话使用独立数据卷。每个人格型公共节点拥有一份跨联系人共用的工作卷，即使关闭共享记忆，该节点在其他会话中仍可读写这些文件。旧卷保持独立，不自动合并。用户没有工具权限。可用角色字段 `"workspace": false` 单独禁用。

每次 Python 或 Shell 调用启动临时容器，网络关闭，使用非 root 账号，根文件系统只读。工作文件保存在 /workspace，最多每次决策调用三次工具。容器权限限制不能代替对不可信代码的安全审查。工具输出会进入日志和模型上下文，请勿使用敏感数据。卷名由数据库绝对路径和智能体决定，按会话隔离的卷还包括会话标识。同一路径下续聊复用卷，移动数据库或另存快照不会复制工作文件。卷会持续占用磁盘，可用 `docker volume ls --filter name=ioa-work-` 查看。

### 搜索与只读知识库

模型模式启动时设置 `IOA_DOCKER=1` 后，默认提供 web_search（Bing RSS，最多五条）及 web_read（公开 HTTPS 文本网页，前 6000 字符）。请先按上文重建镜像。联网工具仅运行固定程序，不挂载工作卷。只允许访问解析为公网 IPv4 的 HTTPS 443，重定向逐次检查。网站可看到提交的查询或 URL。仅使用虚构数据。搜索可能限流或跑题，中文检索尤其需要核对原文。静态演示不联网。

平台不设搜索或网页读取的小时、每日配额。单轮沿用所有工具合计三次的执行预算，可连续搜索或阅读多页。同一会话的相同请求成功后缓存 30 分钟，失败不缓存。用 `IOA_WEB=0` 全局关闭，或给节点配置 `"web": false`。外部服务仍可能限流，Bing RSS 没有经过持续负载验证。

可在新实验的智能体配置中添加 `"knowledge": {"工作手册": "第一条内容\n第二条内容"}`。kb_search 按关键词查找最相关的四行，返回文档名和行号，不需要 Docker 或联网。资料随实验配置保存，不会由模型改写。公共智能体在各会话都可以查自己的资料，个人智能体仅在主人通道可以查。已写入输出或转述的信息可能继续传播。示例见 network/console.json 的 venue。已有数据库保留创建时的配置。
