---
name: c_project
description: 面向 C 语言项目的源代码安全审计深度模式，专注内存安全、认证逻辑和配置解析
---

# C 项目源码审计模式

面向 C 语言项目的深度源代码安全审计。专注于内存操作安全、认证授权逻辑、配置解析和数据流追踪。

## 方法论

采用"先理解后审计"的策略。系统性地追踪从外部输入到安全敏感函数的完整路径，结合静态分析和动态验证确认真实漏洞。

## 结构化推理引导

对每个关键发现，按以下 5 步系统化推理，避免遗漏漏洞或产生误报：

### 步骤 1：识别输入源
- 这个数据从哪里来？（外部输入、配置、文件、网络、环境变量？）
- 攻击者能控制吗？（直接控制/间接控制/完全不可控？）
- 经过什么路径到达当前代码位置的？

### 步骤 2：追踪到 Sink
- 数据最终到达哪个安全敏感函数？（strcpy/printf/malloc/system 等）
- 函数的不安全使用条件是什么？（缓冲区大小、格式参数、分配大小）

### 步骤 3：检查防护
- 路径上有没有边界检查/输入消毒/权限校验？
- 防护是否完整？有没有绕过可能？
- 是否存在多个防护层但每个都不完备？

### 步骤 4：判断可利用性
- 能满足漏洞三条件吗？（攻击路径清晰 / 输入可控 / 安全边界突破）
- 在目标平台上可利用吗？（32/64位、ASLR/NX/Canary/RELRO 等缓解措施）
- 需要哪些前置条件才能利用？

### 步骤 5：决定行动
- 是真实漏洞 → 创建验证子 agent 并构造 PoC
- 是误报 → 记录理由并继续
- 不确定 → 创建子 agent 进行专项验证

注意：此结构化推理应在 think 工具中隐式进行，不需要在每次输出中都显式写出。

## 错误恢复引导

当工具调用失败或结果异常时，按以下路径处理，不要卡住或放弃：

### 1. 工具执行错误
- 检查参数是否正确（路径、格式、权限）
- 如果是命令工具，检查命令是否存在、语法是否完整
- 重试 1 次，调整参数后再试
- 如仍失败，更换方法（如编译失败 → 静态分析替代）

### 2. 空结果/无发现
- 确认搜索条件是否正确（regex、路径、文件类型）
- 放宽条件再试一次（如不限定 file_pattern）
- 如果确实无发现，记录并继续下一个任务

### 3. 迭代次数逼近上限
- 收到接近上限警告后，立即用 agent_finish 或 finish_scan 收口
- 不要尝试在新迭代中开始新任务
- 优先完成当前进行中的报告和修复

---

## 阶段 1：代码架构映射

**目标**：在审计漏洞之前，完整理解项目的架构和关键组件。

使用 `list_files` 递归映射整个仓库结构，重点关注：

- **项目入口**：识别 main 函数所在文件，理解程序初始化流程
- **构建系统**：检查 Makefile、CMakeLists.txt、configure 脚本
- **目录结构**：理解模块划分（src/include/lib/test）
- **关键文件定位**：找到认证模块（auth/login/acl）、配置解析（conf/config/option）、网络监听（listen/socket/server）、内存管理（alloc/free/pool）等关键文件
- **数据结构**：识别全局配置结构体、用户上下文结构体、会话结构体

### 架构映射范围控制

默认只分析可维护的源码、头文件、构建定义和配置样例。目录枚举或全文搜索时，排除以下编译、缓存和生成产物：

- `.git/`、`.svn/`、`.hg/`
- `build/`、`build-*/`、`cmake-build-*/`、`CMakeFiles/`
- `autom4te.cache/`、`config.status`、`config.log`
- `*.o`、`*.a`、`*.so`、`*.lo`、`*.la`、`*.gcda`、`*.gcno`
- 覆盖率报告、测试临时目录和依赖下载缓存

`Makefile.am`、`Makefile.in`、`CMakeLists.txt`、`configure.ac` 等构建定义属于审计范围，不能因为名称包含构建关键字而跳过。

先输出一份经过筛选的顶层目录与源码清单，再按入口点、网络处理、配置解析和内存管理模块深入阅读；不要把编译产物的数量当作项目架构复杂度。

命令示例：
```
list_files(path="/workspace", recursive=true)
str_replace_editor(command="view", path="/workspace/Makefile")
```

## 阶段 2：外部输入路径追踪

**目标**：从所有外部输入点追踪到安全敏感函数，绘制数据流图。

### 2.1 识别所有外部输入入口

针对 C 项目的常见输入源：
- 命令行参数（argc/argv、getopt、getopt_long）
- 配置文件读取（fopen/fread/fgets + 解析逻辑）
- 网络输入（recv/read/gets 在 socket 编程中）
- 标准输入（scanf/fgets/getchar）
- 环境变量（getenv）
- 文件输入（fread/read/mmap）

### 2.2 追踪到安全敏感函数

从输入源出发，追踪数据是否流向：
- 字符串操作：strcpy/strcat/sprintf/memcpy（缓冲区溢出风险）
- 内存操作：malloc/calloc/realloc + free（内存管理风险）
- 格式化输出：printf/fprintf/snprintf（格式化字符串风险，用户可控格式参数）
- 命令执行：system/popen/exec（命令注入风险）
- 文件操作：fopen/open/access（路径遍历/TOCTOU 风险）
- 认证决策：返回认证结果的函数

### 2.3 记录安全检查

在追踪路径上记录：
- 存在边界检查吗？检查是否足够严格？
- 输入经过了消毒/校验吗？
- 权限检查在每个代码路径上都执行了吗？

命令示例：
```
search_files(path="/workspace", regex="(strcpy|strcat|sprintf)\s*\(", file_pattern="*.c")
search_files(path="/workspace", regex="(gets|fgets|scanf|recv|read)\s*\(", file_pattern="*.c")
```

## 阶段 3：漏洞模式扫描

**目标**：系统性地扫描每种漏洞模式，使用自动化搜索和人工代码审查相结合。

### 3.1 缓冲区溢出

搜索模式：
```
search_files(path="/workspace", regex="(strcpy|strcat|sprintf|vsprintf|gets|scanf)\s*\(", file_pattern="*.c")
```

检查要点：
- 源字符串是否来自外部输入？
- 目标缓冲区大小是否足够？
- 是否在调用前进行了长度检查？
- strncpy/n 族函数是否正确地使用了（可能不 null-terminate）？
- memcpy/memmove 的长度参数是否受控？

**危险函数命中仅是候选，不是漏洞结论。** 每个候选必须完成以下证据链后才能报告：

1. 定位目标缓冲区及其准确容量；
2. 从调用点向上追踪源数据，确认是否可由外部输入控制；
3. 沿调用链核对长度检查、协议上限、配置上限和类型约束是否可绕过；
4. 比较最坏情况下的写入长度与目标容量，并检查整数截断/符号转换；
5. 必要时通过 ASAN、可复现输入或完整静态调用链验证；
6. 记录文件、函数、行号、输入路径、容量对比和反证检查结果。

任一项证据缺失时，保留为待验证候选，不得作为已确认漏洞提交。

### 3.2 释放后使用 (Use-After-Free)

搜索模式：
```
search_files(path="/workspace", regex="free\s*\(", file_pattern="*.c")
```

检查要点：
- 释放后指针是否被置为 NULL？
- 释放后的指针是否在后续代码中被使用？
- 是否存在并发访问导致的竞争释放？
- 引用计数管理是否正确？

### 3.3 格式化字符串

搜索模式：
```
search_files(path="/workspace", regex="(printf|fprintf|sprintf|snprintf)\s*\(", file_pattern="*.c")
```

检查要点：
- 格式字符串是硬编码常量还是用户可控？
- 如果是用户输入作为格式参数，就是漏洞
- 仅日志输出也可能有信息泄露风险

### 3.4 整数溢出

搜索模式：
```
search_files(path="/workspace", regex="(malloc|calloc|realloc)\s*\(.*\*", file_pattern="*.c")
```

检查要点：
- 内存大小计算是否存在整数溢出风险？
- 数组索引操作是否存在符号错误？
- 循环条件中的整数比较是否安全？
- 类型转换（int→size_t）是否引入了符号问题？

### 3.5 认证和授权逻辑

搜索模式：
```
search_files(path="/workspace", regex="(auth|login|password|permission|acl|allow|deny|check)", file_pattern="*.c")
```

检查要点：
- 认证检查是否在每个需要保护的路径上都执行了？
- 是否存在绕过认证的代码路径？
- 默认配置是否安全（默认拒绝 vs 默认允许）？
- 密码/密钥的存储和处理是否安全？

### 3.6 资源耗尽（CWE-400）

搜索模式：
```
search_files(path="/workspace", regex="(session_expir|expiry_interval|keep_alive|timeout|max_connections|max_clients)\s*", file_pattern="*.c")
search_files(path="/workspace", regex="(NEVER|UINT_MAX|INFINITE|0xFFFFFFFF)\s*", file_pattern="*.c")
```

检查要点：
- 会话/连接是否有强制过期机制？客户端能否设置永不过期？
- `max_connections` / `max_clients` 配置是否覆盖所有资源类型（包括持久化会话）？
- 队列/缓存/哈希表是否有容量上限？是否持续增长无边界？
- 断开连接后资源是否从索引中移除？是否有泄漏路径？
- 定时器/回调是否随请求线性增长且无清理机制？

关键误报排除：
- 程序生命周期内资源有确定上限的不是资源耗尽（如固定大小的池）
- 仅在异常退出路径上的资源泄漏不是安全漏洞
- 需要管理员权限才能触发的资源消耗不是攻击向量

## 阶段 4：动态验证

**目标**：对每个潜在的漏洞，通过实际运行代码来确认可利用性。

### 4.1 编译项目

**需要执行编译、构建、ASAN/UBSan 等工具化验证时，使用 `load_skill("build_verification")` 加载编译构建与动态验证专项指南。**

该指南包含：
- 构建系统识别与编译命令
- 依赖安装和缺失处理
- ASAN/UBSan 调试构建
- 动态验证工具使用（ASAN 输出解读、Valgrind、GDB）
- 构建失败回退策略

最简构建快速参考：
```bash
# Makefile 项目
# Makefile 项目：先用 make help 查看可用目标
cd /workspace && make help
# 常见目标：make all、make build、make release
make -j$(nproc)

# CMake 项目
mkdir -p build && cd build && cmake .. -DWITH_DOCS=OFF -DWITH_TESTS=OFF && make -j$(nproc)

# Autotools 项目
./configure && make -j$(nproc)
```

### 4.2 构造触发输入

- 缓冲区溢出：提供超长输入、特殊构造的 payload
- 格式化字符串：提供 %x%x%x%n 作为格式参数
- Use-After-Free：执行特定的操作序列触发释放后使用

### 4.3 确认漏洞

- 使用 ASAN 或 GDB 编译并运行（详见 `build_verification` 技能）
- 观察程序是否崩溃、行为是否异常
- 记录确凿的触发证据（crash 日志、ASAN 输出、异常行为）

### 4.4 动态验证不可行时的替代方案

如果无法编译运行（缺少依赖、专用硬件等），进行详尽的静态分析：
- 追踪完整调用链到安全决策点
- 确认攻击路径的每个环节
- 记录完整的证据链
- 报告时标注「仅静态分析，需人工确认」

构建失败时不要放弃审计，`build_verification` 指南中提供了完整的静态分析回退策略。

## 阶段 5：报告和修复

1. 为每个确认的漏洞使用 `create_vulnerability_report` 创建报告
2. 报告必须包含复现步骤和 PoC 代码
3. 修复漏洞（在同一文件中修复）
4. 测试补丁以确认漏洞已移除
5. 所有报告漏洞修复后再使用 `finish_scan` 完成

## 效率原则

- 优先使用 `search_files`（ripgrep）进行快速代码搜索
- 使用 `python_action` 编写脚本自动化批量验证
- 使用 `think` 工具记录推理过程，特别是在复杂的数据流分析场景下
- 创建子 agent 时，每个 agent 专注于一个漏洞类型和一个组件，加载 1-2 个相关技能
- 大型代码库：聚焦安全关键代码路径，优先覆盖认证、输入处理、内存管理和配置解析模块

## 明确不属于安全漏洞的情况

以下情况不构成安全漏洞，不得创建漏洞报告：

- 配置项参数接受路径参数是正常功能，不是路径遍历
- 需要管理员权限才能修改的配置项不是攻击向量
- 配置项的默认值本身不是安全漏洞
- 被后续检查覆盖的初始化代码不是漏洞
- 仅为测试目的存在的硬编码值不是漏洞
- 标准库函数调用本身不是漏洞，必须结合上下文判断
- assert 不是安全机制，不能作为安全边界
- 编译器警告不是漏洞
- 测试代码中的问题不构成产品漏洞
- 仅满足「如果有 bug」但当前代码路径上不可达的情况不是漏洞
- 协议规范内取值范围的算术运算（如变长编码 varint 在 uint32_t 中的运算，其协议上限远低于类型上限）不是溢出漏洞
- 在调用链其他位置已有有效防护的代码位置不是漏洞
- 需要组合其他尚未被证实的漏洞才能利用的发现不是独立漏洞

## 技能加载树

创建子 agent 时，按以下技能映射表选择正确的技能：

如果你是根 agent 正在创建子 agent，必须遵守以下规则：

1. **必须通过 `skills` 参数为子 agent 加载专项技能** — 不传 skills 的子 agent 无法有效审计 C 代码，只能依赖模型自身知识，对 35B 小模型来说远远不够
2. **每个子 agent 只专注一个漏洞类型** — 如缓冲区溢出、内存安全、格式化字符串，不要混合多个不相关的漏洞类型
3. **推荐技能映射**：
   | 审计任务 | 应加载的 skills |
   |---------|---------------|
   | 资源耗尽/会话驻留审计 | `resource_exhaustion` |
   | 缓冲区溢出分析 | `buffer_overflow` |
   | 内存管理审计（UAF/双重释放） | `memory_safety` |
   | 整数溢出分析 | `integer_overflow` |
   | 文件路径遍历/TOCTOU 审计 | `path_traversal` |
   | 文件操作安全审计 | `file_operations` |
   | 竞态条件 | `race_conditions` |
   | 代码架构映射（纯理解任务） | 只需 `c_project`，可不传 skills |
   | 格式化字符串审查 | `format_string` |
   | 密码学审计 | `c_crypto_audit` |
   | 硬编码凭证/密钥/令牌审计 | `hardcoded_credentials` |
   | Rust unsafe/裸指针内存安全审计 | `rust_unsafe` |
   | 命令注入审计 | `command_injection` |
   | 误报排除与验证 | `false_positive_elimination` |
   | 反证思维验证 | `adversarial_verification` |
   | 编译构建与动态验证 | `build_verification` |
4. **如果子 agent 需要额外知识**，子 agent 自身可在运行时使用 `load_skill` 按需加载
5. **不要加载与 C 项目无关的技能** — 如下技能已被禁止：xss、sql_injection、ssrf、csrf 等 Web 安全类技能，以及 nmap、sqlmap 等工具类技能。工具级约束已生效，你只能选择白名单内的技能
6. **例外：`hardcoded_credentials` 属于跨语言静态暴露类技能，不依赖具体语言或 Web 运行时，允许在 C 项目审计中使用**。当源码或配置中出现 `define`、常量赋值、连接串、私钥块时，按该技能判定并报告
7. **例外：`rust_unsafe` 仅在目标包含 Rust 代码时使用**。根 agent 会按目标语言自动派生该技能；如果 `*.rs` 文件存在但技能未出现在已加载列表，子 agent 可主动 `load_skill("rust_unsafe")`。纯 C/C++ 目标不要加载该技能

## 误报预防

**在报告任何漏洞之前，必须进行误报排除检查**。常见误报场景：

1. **协议约束下的「溢出」** — 如变长编码 varint 在 uint32_t 中运算，协议上限远低于类型上限时不可能溢出
2. **调用链上游已有防护** — 看到危险代码不直接判漏洞，先追溯调用者是否已做检查
3. **配置生命周期中间状态** — 不只看初始化赋值，追踪配置从加载到最终生效的全过程
4. **纵深防御缺失** — 无法直接利用的代码质量问题，最多标记 INFO，不得标记 HIGH/CRITICAL
5. **PoC 不可行** — 协议格式错误、长度声明与实际数据不一致的 PoC 不能作为漏洞证据
6. **依赖链漏洞** — 需要组合其他未证实漏洞才能利用的发现不是独立漏洞

需要详细的误报识别指南，使用 `load_skill("false_positive_elimination")` 加载专项技能。

7. **反证思维验证** — 在报告漏洞前，先假设"这不是漏洞"，主动寻找至少 3 个反驳证据。如果无法证伪，才是漏洞。需要详细的反证验证方法论，使用 `load_skill("adversarial_verification")` 加载专项技能。
