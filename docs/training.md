# 编程仿真训练

2026-12-21 的模式级决策仅适用于新训练任务。文字包含模式名、模式绑定 training 或 execution_policy.training 为 true 都会冻结为直接 B → C。保留任务、附件、角色、并发、租约与逐调用审计，禁用联网研究和知识登记。训练题包有独立下载与导入入口。它没有 TutorialVersion，也不使用教程阅读或免复检交付。

B 取得完整文字层或缩放至最长边 2048 像素的 JPEG。原始文件另存。照片支持可接收图像的 HTTP 模型、Codex 图片附件及声明图像能力的 WorkBuddy 原生通道，是否可调用仍取决于账号与模型，按每图额外预留 24576 个上下文单位估算，不能推断真实计费。附件和程序均按不可信数据处理。C 只看识别后的题面、样例、变量和输出类型，不看 B 解答。因此双解一致不能证明照片转录完全正确。

原 Python 子集每包一道整数题，1 至 8 个闭区间字段，可包含由前置字段决定长度的数组。无样例、无独立隐藏点、额外关联约束、浮点或多解等情况不放行。生成器覆盖上下界、相邻值、中点、负零正代表、两字段组合、数组升降序与交替。检查输入长度和所有元素，原样例与参考输出必须相符。C 确认后用另一程序逐点比对，再核对重建的输入、期望值和步数。题包及判定版本、来源记录、模型回执和散列保存在本地任务状态。

integer-vm.v1 通过 AST 白名单解释，禁止主机执行。程序至多 4096 字符，512 个 AST 节点，整数绝对值小于 2 的 63 次方，至多输出 256 个整数。每条语句、表达式、for 迭代、聚合访问元素计一步。参考解与复算程序每点上限 50000 步，提交每点限额为参考解最慢点步数的两倍。超限即 limit，其他执行异常为 error，按完整整数序列比对得到 ok 或 wrong。耗时通过 perf_counter_ns 测量解释过程并转换成微秒，不含解析和传输。判定只依赖固定输入、代码和解释器版本。倍率借鉴 [ICPC](https://icpc.io/problem-package-format/spec/2025-09.html)，未校准到纸面秒数。

## 多语言判题

新任务读取需求中的 C、C++、Python 或 Java，冻结为 C17、C++17、Python 3 或 Java 21，B 和 C 使用同一门语言。需求未指定语言的任务沿用 Python 整数解释器。历史题包按其原版本运行。标准输入输出题包版本为 `stdio.v1`，每包最多 15 题。每题支持公开样例、隐藏点和合法的自定义输入。明确指定测试点总数时包含公开样例，服务端按题校验数量。每题至少有一个隐藏点。客观测试点无法满足要求时任务失败。

C 和 C++ 复用 YoWASP Clang 与 Wasmtime。部署时在 `services/api` 安装 requirements.txt，在 `services/api/training-compiler` 执行 `npm ci --ignore-scripts`。编译在虚拟文件系统中执行。每点使用全新 Wasmtime store，内存限额 64 MiB、输出 16 KiB，无宿主目录预开放。指令预算为参考解最慢点的两倍。

标准 Python 和 Java 使用本机 Docker 的 Linux 容器。部署分别设置 `AIEDU_TRAINING_PYTHON_IMAGE` 和 `AIEDU_TRAINING_JAVA_IMAGE` 为预置镜像的完整本地 ID（`sha256:…`）。镜像分别提供 Python 3 或 JDK 21，以及 `/bin/sh`、`head` 和 `/usr/bin/timeout`。Java 源文件名固定为 Main.java，类名 Main。每点单独运行，容器断网、根文件系统只读、无宿主目录挂载，以非特权用户执行并限制 CPU、内存、进程与输出。默认 8 秒宿主等待预算包含容器启动及 Java 编译。后端只访问本机 Docker，禁止自动拉取镜像。运行环境不可用时在 B 前报错。

Windows 无本机 Linux Docker 引擎时，桌面后端可以从工作区的 `.toolchains/training-judge` 使用专用 Linux 虚拟机。运行配置只记录虚拟机加速器与两个本地镜像 ID。启动器先检查 QEMU 与 SDL3 文件，再无窗口启动虚拟机。Docker 控制连接只监听 Windows 回环端口 23761，使用双向 TLS。评测启动禁用虚拟机外连，题目程序同时使用 Docker 的断网和资源限制。Pillow 和 Wasmtime 可从同一运行目录的 `python-deps` 加载。

服务端先校验样例、输入验证器与参考程序，再让 C 只看题面、判定器与公开样例并独立编程。逐点复算验证输出，Wasm 同时校验指令消耗。浮点比较拒绝非有限数，绝对或相对误差为 1e-6。耗时用于本地观察。双解一致仅覆盖实际测试点。

## 导入与导出

从任务卡或工作台下载 `.aiedu-training`，再到「导入外部任务」选取该文件。题包包含题面、参考程序、测试点和包校验值。浏览器草稿、笔记、提交记录、原始附件及模型凭据留在本机。

与本库已通过 C 的存档哈希精确匹配时，导入复用本库原复核证据并开放训练。外来包先识别为编程仿真训练，用户可打开任务并点击「复核并开放训练」。这会在本机隔离运行导入包的候选参考程序，重新调用 C 盲解并复算，成功才开放训练。包内自带复核结论无法授予训练许可。

## 训练页
训练页只显示本次题包，目录按顺序定位，索引、语言、代码及进度与任务运行绑定。编辑内容、笔记、最近 20 次提交记录保存在本机浏览器。移动端分题面与代码两个视图。CodeMirror 提供高亮、缩进和折叠。桌面分栏与下方控制台可拖动，Ctrl+Enter 运行，Ctrl+Shift+Enter 提交。

## 受保护接口

cpp17.v1 与 stdio.v1 复用以下路径。GET 返回 language 与 problems，每题仅包括 title、statement、starter、notes、checker、budget 和公开 samples。POST 额外带从 0 开始的 index，run 可带 custom。公开点返回 input、output、expected 字符串，隐藏点只返回状态、步数和耗时。公开样例不计入隐藏点保密范围。浏览器通过 POST 同路径加 /evaluations 入队，使用返回的 evaluation_id 轮询；运行期间允许编辑，判题按点击时的代码快照执行。结果保存在当前后端进程内的有界队列。

### integer-vm.v1

GET /api/v2/tasks/{task_id}/training/{run_id} 只公开 title、statement、fields、samples 与 budget。POST 同路径提交 code 和 action。run 仅运行样例，submit 包含隐藏点。每点返回 status、steps、us，只有样例返回字符串数组 output。接口检查本机身份、任务归属、回收状态、C 结论、版本和包散列。提交代码不写入数据库。旧训练解释器版本不兼容时拒绝评测。
