# 多智能体项目怎样分配进程、线程和异步任务

这里比较六个项目的具体执行路径。链接固定到所读的提交。同一项目的其他运行模式可能采用不同安排。

## 先看 Worker 究竟代表什么

在 CAMEL 中，Worker 可以是团队里负责接单的成员。在 Ray 中，异步 Actor 有自己的进程和事件循环。在 verl 中，一个 AgentLoopWorker 接手一批样本。想判断进程数，要看启动代码创建了什么，以及跨进程传递的究竟是整个智能体、一次请求还是一批数据。

## AgentSociety 两代实现

**早期版本用常驻进程管理一组智能体。** 2025 年 4 月 9 日的实现按 `group_size` 对智能体列表切片，创建多个 Ray Actor，登记每个 ID 属于哪组。每个 Actor 保存一组智能体，在一次仿真步内用 `asyncio.gather` 并发运行组员。这个分组由列表次序与组大小决定，和模拟世界里谁与谁交流是两个问题。见[分组与路由](https://github.com/tsinghua-fib-lab/AgentSociety/blob/fe9609a08995b76e751e74b95d39c94102eaed9e/agentsociety/simulation/agentsociety.py#L357-L384)、[Actor 定义](https://github.com/tsinghua-fib-lab/AgentSociety/blob/fe9609a08995b76e751e74b95d39c94102eaed9e/agentsociety/simulation/agentgroup.py#L32-L56)和[组内执行](https://github.com/tsinghua-fib-lab/AgentSociety/blob/fe9609a08995b76e751e74b95d39c94102eaed9e/agentsociety/simulation/agentgroup.py#L315-L330)。

**AgentSociety 2 用批次分配计算。** 驱动程序每个仿真步按 ID 分批，批内从工作目录恢复智能体、执行、保存状态。批与批可以在不同进程运行。按默认每批 256 个 ID 计算，1,000 个智能体每步提交 4 个 Ray 任务，同时运行几个由资源预算决定。见[批大小与进程预算](https://github.com/tsinghua-fib-lab/AgentSociety/blob/e6396adcd232876f7891065267c7b2326274f7f9/packages/agentsociety2/agentsociety2/config/config.py#L518-L527)、[批量派发](https://github.com/tsinghua-fib-lab/AgentSociety/blob/e6396adcd232876f7891065267c7b2326274f7f9/packages/agentsociety2/agentsociety2/society/society.py#L982-L1012)、[任务入口](https://github.com/tsinghua-fib-lab/AgentSociety/blob/e6396adcd232876f7891065267c7b2326274f7f9/packages/agentsociety2/agentsociety2/agent/runner.py#L338-L381)和[批内并发](https://github.com/tsinghua-fib-lab/AgentSociety/blob/e6396adcd232876f7891065267c7b2326274f7f9/packages/agentsociety2/agentsociety2/agent/runner.py#L201-L212)。某处类注释仍写着批内顺序执行，这里的判断以实际执行的 `gather` 为准。

**共享环境有单独的进程边界。** CLI 把环境路由放在专用 Ray Actor 中。如果存在不支持并发的环境模块，路由就一次只处理一个调用。这样可在单处协调共享状态，环境里的串行操作也不会占住智能体的事件循环。开启跨进程模型配额时，归还额度涉及文件锁，代码用线程去等锁。见[环境进程创建](https://github.com/tsinghua-fib-lab/AgentSociety/blob/e6396adcd232876f7891065267c7b2326274f7f9/packages/agentsociety2/agentsociety2/society/cli.py#L627-L652)、[环境并发约束](https://github.com/tsinghua-fib-lab/AgentSociety/blob/e6396adcd232876f7891065267c7b2326274f7f9/packages/agentsociety2/agentsociety2/env/env_router_actor.py#L1-L28)和[线程归还额度](https://github.com/tsinghua-fib-lab/AgentSociety/blob/e6396adcd232876f7891065267c7b2326274f7f9/packages/agentsociety2/agentsociety2/config/llm_dispatcher.py#L1111-L1118)。

## 其他五个项目

| 项目 | 源码实际怎样执行 | 值得借鉴的地方 |
|---|---|---|
| CAMEL Workforce | 团队为每个子节点创建监听任务。节点收到委托后再次创建异步任务，继续监听。一个角色扮演 Worker 还能包含助手与用户两个角色。见[团队启动](https://github.com/camel-ai/camel/blob/7e3ff3b41f71c4bd0dd51efd5ed2c897ffdf199f/camel/societies/workforce/workforce.py#L5822-L5825)、[接收委托](https://github.com/camel-ai/camel/blob/7e3ff3b41f71c4bd0dd51efd5ed2c897ffdf199f/camel/societies/workforce/worker.py#L158-L181)、[角色组成](https://github.com/camel-ai/camel/blob/7e3ff3b41f71c4bd0dd51efd5ed2c897ffdf199f/camel/societies/workforce/role_playing_worker.py#L38-L55)。 | 可以按任务职责分团队，团队成员无需各占一个进程。 |
| OASIS | 平台在后台异步运行，智能体用队列发送动作。环境并发等待本轮动作，以信号量控制模型动作数。见[平台与模型调用](https://github.com/camel-ai/oasis/blob/d893432dca2516b262304c3aa6b7645112813765/oasis/environment/env.py#L118-L134)、[本轮汇合](https://github.com/camel-ai/oasis/blob/d893432dca2516b262304c3aa6b7645112813765/oasis/environment/env.py#L174-L198)和[消息队列](https://github.com/camel-ai/oasis/blob/d893432dca2516b262304c3aa6b7645112813765/oasis/social_platform/channel.py#L41-L60)。 | 平台人数、当轮活跃人数和允许的模型并发数应分别记录。 |
| Microsoft AutoGen | 群聊默认使用单线程运行时。它按队列取消息，为每条消息创建独立任务。异步工具直接等待，同步工具交给执行器。另有通过 gRPC 拆开运行服务的群聊示例。见[默认配置](https://github.com/microsoft/autogen/blob/8390985108cb1e3881f5f7297765758d8ad2540c/python/packages/autogen-agentchat/src/autogen_agentchat/teams/_group_chat/_base_group_chat.py#L135-L145)、[消息并发](https://github.com/microsoft/autogen/blob/8390985108cb1e3881f5f7297765758d8ad2540c/python/packages/autogen-core/src/autogen_core/_single_threaded_agent_runtime.py#L149-L157)、[工具执行](https://github.com/microsoft/autogen/blob/8390985108cb1e3881f5f7297765758d8ad2540c/python/packages/autogen-core/src/autogen_core/tools/_function_tool.py#L105-L131)和[分布式示例](https://github.com/microsoft/autogen/blob/8390985108cb1e3881f5f7297765758d8ad2540c/python/samples/core_distributed-group-chat/README.md#L1-L5)。 | 按顺序取出消息不能保证按顺序完成。需要严格保序的会话仍需单独控制。 |
| Google DeepMind Concordia | 同时行动模式将角色的观察和决策函数提交到线程池，收齐结果后再继续。见[角色决策](https://github.com/google-deepmind/concordia/blob/82d836e172374eaefbfc5d0e52baae0bd2134dca/concordia/environment/engines/simultaneous.py#L325-L374)、[线程池](https://github.com/google-deepmind/concordia/blob/82d836e172374eaefbfc5d0e52baae0bd2134dca/concordia/utils/concurrency.py#L43-L55)和[汇总结果](https://github.com/google-deepmind/concordia/blob/82d836e172374eaefbfc5d0e52baae0bd2134dca/concordia/utils/concurrency.py#L147-L176)。 | 线程也可以并发执行一整个同步的角色决策。调用的共享组件需要能安全地被多个线程使用。 |
| verl | 训练采样流程把输入拆给 Ray Worker，Worker 内每个样本各跑一个异步 Agent Loop。构造输入 token 等同步工作交给执行器。见[分配批次](https://github.com/verl-project/verl/blob/a6a02b9fd8de2f979c54f261a84602fbd0bda6bc/verl/experimental/agent_loop/agent_loop.py#L1328-L1371)、[样本级并发](https://github.com/verl-project/verl/blob/a6a02b9fd8de2f979c54f261a84602fbd0bda6bc/verl/experimental/agent_loop/agent_loop.py#L764-L777)和[输入处理](https://github.com/verl-project/verl/blob/a6a02b9fd8de2f979c54f261a84602fbd0bda6bc/verl/experimental/agent_loop/agent_loop.py#L371-L381)。 | 对跨机调度有参考价值。样本之间没有我们这种持续的互相委托关系。 |

## 对 ioa-lab 的建议

目前的 Ray 版分两层。主进程在 [World](world.py#L726-L758) 中为可执行消息创建协程，[驱动](drivers.py#L188-L280) 维护当前轮次。只有模型请求和沙盒操作交给 [Ray 执行进程](ray_pool.py#L46-L94)。同一 Worker 可以同时等待不同节点的操作，下一次操作可以分配到另一个进程。会话和权限不依赖这一分配。

| 观察到什么 | 优先检查什么 |
|---|---|
| 模型还没返回，其他会话也不动 | 看是否有同步阻塞代码占着事件循环，或五个执行位、模型额度已满。 |
| 调度延迟很小，但等模型很久 | 分开测 RPM、在途上限、服务端延迟。增加 Worker 不会提高外部配额。 |
| 大量本地计算拖慢了其他节点 | 单独拆出计算进程，测事件循环延迟和 CPU 后再扩容。 |
| 多个智能体要改同一份平台状态 | 设一个负责写入的服务，明确操作顺序及去重规则。热点过载再考虑分区。 |
| 需要研究小团体语言传播 | 按通讯录、历史、共享记忆权限构造团体。随机打散同一团体的进程分配，排查调度延迟造成的混淆。 |

事件循环只在当前任务让出执行权后运行其他就绪任务。异步等待网络时可让出执行权，直接调用阻塞函数会拖住同一循环。见 [Python asyncio 开发文档](https://docs.python.org/zh-cn/3.12/library/asyncio-dev.html#concurrency-and-multithreading)、[Ray Actor 的进程模型](https://docs.ray.io/en/latest/ray-core/actors.html)和 [Ray 异步 Actor](https://docs.ray.io/en/latest/ray-core/actors/async_api.html)。
