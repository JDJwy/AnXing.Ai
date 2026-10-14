---
name: language_coverage
description: 面向 14 种编程语言（编译型 Java/C/C++/C#/Go/Rust/Kotlin、解释型 Python/PHP/JavaScript/TypeScript、标记语言 XML/HTML、数据库查询语言 SQL）的源代码安全审计深度模式
---

# 多编程语言覆盖安全审计模式

支持的编程语言种类 14 种，核心覆盖：编译型语言（Java、C、C++、C#、Go、Rust、Kotlin）、解释型语言（Python、PHP、JavaScript、TypeScript）、标记语言（XML、HTML）及数据库查询语言（SQL）。

## 语言覆盖清单

| 语言类别 | 覆盖语言 | 典型文件扩展名 | 构建系统/依赖清单 |
|---------|---------|--------------|-----------------|
| 编译型 | Java | *.java | Maven/Gradle（pom.xml/build.gradle） |
| 编译型 | C | *.c/*.h | Makefile/CMake/Autotools |
| 编译型 | C++ | *.cpp/*.cc/*.hpp | Makefile/CMake/Autotools |
| 编译型 | C# | *.cs | .NET（.csproj/.sln/NuGet） |
| 编译型 | Go | *.go | go.mod/go.sum |
| 编译型 | Rust | *.rs | Cargo（Cargo.toml/Cargo.lock） |
| 编译型 | Kotlin | *.kt/*.kts | Maven/Gradle（pom.xml/build.gradle.kts） |
| 解释型 | Python | *.py | pip/poetry（requirements.txt/pyproject.toml） |
| 解释型 | PHP | *.php | Composer（composer.json/composer.lock） |
| 解释型 | JavaScript | *.js/*.jsx | npm/yarn/pnpm（package.json + 锁定文件） |
| 解释型 | TypeScript | *.ts/*.tsx | npm/yarn/pnpm（package.json + 锁定文件） |
| 标记语言 | XML | *.xml/*.xsl/*.svg | — |
| 标记语言 | HTML | *.html/*.htm/*.jsp/*.vue | — |
| 数据库查询语言 | SQL | *.sql/*.hql/*.plsql | — |

> 清单合计 14 种语言，含新增 Rust、Go、Kotlin、TypeScript，满足"不少于 12 种"。

## 方法论

采用"按语言特性适配 + 全语言覆盖核对"的策略：先识别项目语言构成与构建系统，再按语言特性分派专项审计（编译型关注内存/并发安全，解释型关注注入/反序列化，标记语言关注 XSS/XXE，查询语言关注注入），最后核对覆盖完整性并汇总。

## 结构化推理引导

对每个关键发现，按以下 5 步系统化推理，避免遗漏漏洞或产生误报：

### 步骤 1：识别输入源
- 这个数据从哪里来？（外部输入、配置、文件、网络、环境变量？）
- 攻击者能控制吗？（直接控制/间接控制/完全不可控？）
- 经过什么路径到达当前代码位置的？（跨语言时追踪数据如何传递）

### 步骤 2：追踪到 Sink
- 数据最终到达哪个安全敏感操作？（该语言下的典型 Sink，见各语言专项要点）
- 函数的不安全使用条件是什么？（缓冲区大小、拼接的 SQL/命令、反序列化源）

### 步骤 3：检查防护
- 路径上有没有边界检查/输入消毒/权限校验？
- 防护是否完整？有没有绕过可能？（类型转换、编码转换、二次解析？）
- 是否存在多个防护层但每个都不完备？

### 步骤 4：判断可利用性
- 能满足漏洞三条件吗？（攻击路径清晰 / 输入可控 / 安全边界突破）
- 在目标语言/运行时/平台可利用吗？（内存安全类需确认缓解措施，注入类需确认 Sink 可达）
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
- 如果确实无发现，记录并继续下一个语言/任务

### 3. 语言识别困难
- 扩展名缺失/混淆时，依据语法特征、API 调用、依赖文件判定语言
- 模板/内嵌代码（JSP/ASPX/Blade）判定宿主语言后，再审计内嵌语言部分
- 无法判定时记录"语言推断为 X，需人工确认"

### 4. 迭代次数逼近上限
- 收到接近上限警告后，立即用 agent_finish 或 finish_scan 收口
- 不要尝试在新迭代中开始新任务
- 优先完成当前进行中的报告和修复

---

## 阶段 1：语言识别与覆盖核对

**目标**：完整识别项目语言构成，对照 11 类语言族核对覆盖，建立审计检查列表。

### 1.1 语言构成统计

- 按扩展名统计各语言文件占比与代码量
- 识别构建系统与依赖清单文件（go.mod、Cargo.toml、package.json、build.gradle.kts 等）
- 识别主语言、辅助语言与内嵌语言（SQL/XML/HTML 内嵌于宿主语言字符串与模板）
- 注意 C/C++ 代码的 C 与 C++ 语言特征区分（*.c/*.h 为 C，*.cpp/*.hpp 为 C++，检查要点见 2.2）

命令示例：
```
list_files(path="/workspace", recursive=true)
search_files(path="/workspace", regex="\.(java|c|cpp|cs|go|rs|py|php|js|ts|xml|html|sql)$", file_pattern="*")
```

### 1.2 覆盖核对

- 对照 14 种语言覆盖清单逐项核对：哪些语言存在、已派发审计、无需审计（无对应代码）
- 未覆盖语言记录原因（无对应代码/模板内嵌/跳过原因），不静默忽略

## 阶段 2：语言专项审计要点

**目标**：按语言特性审计高发漏洞模式。

### 2.1 Java（编译型）

搜索模式：
```
search_files(path="/workspace", regex="(readObject|XMLDecoder|SpelExpressionParser|Runtime\.getRuntime|createStatement)", file_pattern="*.java")
```

检查要点：
- 反序列化：ObjectInputStream.readObject 处理不可信数据（类白名单、序列化过滤）
- 表达式注入：SpEL/OGNL/EL 解析用户输入
- SQL 注入：字符串拼接查询（参数化缺失）
- 框架漏洞：Spring 系列（联动 `framework_audit`）
- 硬编码凭证与敏感信息

### 2.2 C/C++（编译型）

搜索模式：
```
search_files(path="/workspace", regex="(strcpy|strcat|sprintf|gets|memcpy|free\s*\(|printf\s*\()", file_pattern="*.{c,cpp,cc,h}")
```

检查要点：
- 内存安全全类：缓冲区溢出、UAF、双重释放、格式化字符串、整数溢出、越界读写
- 命令注入：system/popen 拼接
- 路径遍历/TOCTOU：文件操作边界
- 动态验证优先（ASAN/UBSan），详见 `buffer_overflow`/`memory_safety`/`build_verification`

### 2.3 C#（编译型）

搜索模式：
```
search_files(path="/workspace", regex="(BinaryFormatter|SqlCommand|Process\.Start|DllImport|unsafe\s*\{)", file_pattern="*.cs")
```

检查要点：
- 反序列化：BinaryFormatter/SoapFormatter 处理不可信数据
- SQL 注入：ADO.NET 字符串拼接
- 命令注入：Process.Start 参数拼接
- P/Invoke 与 unsafe 代码：互操作层内存安全（DllImport 声明、指针操作）
- 资源释放：IDisposable 泄漏

### 2.4 Go（编译型）

搜索模式：
```
search_files(path="/workspace", regex="(go\s+func|sync\.WaitGroup|exec\.Command|http\.Get|os\.ReadFile|json\.Unmarshal)", file_pattern="*.go")
```

检查要点：
- 并发安全：goroutine 泄漏、共享可变状态竞态（-race 检测）、WaitGroup 误用
- 命令注入：exec.Command 拼接 shell 字符串（参数数组形式安全）
- SSRF/路径遍历：用户输入 URL/路径未校验
- 不安全反序列化：gob/json 处理不可信数据（类型混淆）
- 切片越界与整数运算溢出（长度计算）
- 依赖漏洞：go.mod 依赖版本比对

### 2.5 Rust（编译型）

搜索模式：
```
search_files(path="/workspace", regex="(unsafe\s*\{|from_raw_parts|transmute|as_ptr|set_len|unwrap\(\))", file_pattern="*.rs")
```

检查要点：
- unsafe 块：裸指针操作（from_raw_parts/transmute/as_ptr/set_len）、外部 FFI 调用边界——unsafe 是 Rust 内存安全的核心风险区
- 内存安全：缓冲区越界（索引/set_len 误用）、生命周期错误、内存泄漏（Rc 循环引用）
- panic 路径：unwrap/expect 处理外部输入时的崩溃（可用作 DoS）
- 注入类：命令执行（std::process::Command 拼接 shell）、SQL 拼接（rusqlite 等）
- 路径遍历：PathBuf join 未规范化
- 依赖漏洞：Cargo.lock 依赖版本比对（supply chain）
- 加密：弱算法/硬编码密钥（sha1 等）

### 2.6 Python（解释型）

搜索模式：
```
search_files(path="/workspace", regex="(pickle\.loads|eval\s*\(|exec\s*\(|render_template_string|subprocess\.|requests\.(get|post))", file_pattern="*.py")
```

检查要点：
- 反序列化：pickle.loads 处理不可信数据
- 代码注入：eval/exec 执行动态代码
- SSTI：render_template_string 拼接用户输入
- 命令注入：subprocess 拼接 shell（列表参数形式安全）
- SSRF：requests/urlopen 用户可控 URL
- SQL 注入：字符串拼接 + ORM raw 查询
- 依赖漏洞：requirements.txt/poetry.lock 版本比对

### 2.7 PHP（解释型）

搜索模式：
```
search_files(path="/workspace", regex="(unserialize|include\s*\(|require\s*\(|eval\s*\(|mysqli?_query|->query\s*\()", file_pattern="*.php")
```

检查要点：
- 反序列化：unserialize 处理不可信数据（PHP 对象注入链）
- 文件包含：include/require 用户可控路径（LFI/RFI）
- 代码注入：eval/assert/动态函数调用
- SQL 注入：字符串拼接查询（mysqli/PDO 参数化缺失）
- 配置泄露：.env 提交到仓库、APP_DEBUG 生产开启
- Mass Assignment：模型批量赋值

### 2.8 JavaScript（解释型）

搜索模式：
```
search_files(path="/workspace", regex="(child_process|eval\s*\(|new\s+Function|path\.join|Object\.assign|innerHTML|dangerouslySetInnerHTML)", file_pattern="*.{js,ts,jsx,tsx}")
```

检查要点：
- 原型污染：深合并处理不可信 JSON
- XSS：innerHTML/v-html/dangerouslySetInnerHTML 插入用户数据
- 命令注入：child_process 拼接 shell
- 路径遍历：path.join 未规范化
- 硬编码凭证：源码中的 API key/密钥
- 异步资源泄漏：定时器/连接未清理
- 依赖漏洞：package-lock.json 版本比对与供应链风险

### 2.9 XML（标记语言）

搜索模式：
```
search_files(path="/workspace", regex="(DocumentBuilder|SAXParser|XMLReader|XPath|xpath\s*\(|libxml|ElementTree|Document\.parse)", file_pattern="*.{java,cs,py,js,php}")
```

检查要点：
- XXE：解析不可信 XML 时未禁用外部实体（DTD 加载、外部文件/网络访问）
- XPath 注入：用户输入拼接 XPath 表达式
- XML 结构滥用：实体扩展（billion laughs 类 DoS）、外部 DTD 引用

### 2.10 HTML（标记语言）

搜索模式：
```
search_files(path="/workspace", regex="(innerHTML|document\.write|<!--|value=|\.html\(|render\s*\()", file_pattern="*.{html,jsp,aspx,php,twig,vue}")
```

检查要点：
- XSS：模板未编码输出用户数据（{{ }} vs {!! !!}、#{} vs 三括号等）
- 敏感信息：注释中遗留凭证/内网地址、隐藏字段携带敏感数据、meta 标签泄露版本信息
- 客户端校验依赖：前端校验不能替代后端校验（联动后端框架审计）
- 表单 CSRF 防护缺失（联动 `csrf`）

### 2.11 SQL（数据库查询语言）

搜索模式：
```
search_files(path="/workspace", regex="(SELECT|INSERT|UPDATE|DELETE).*(\+|\|\||concat\s*\()", file_pattern="*.{sql,plsql}")
```

检查要点：
- SQL 注入：存储过程/动态 SQL 拼接用户输入
- 权限配置：数据库账号过度授权（应用账号带 DDL 权限）
- 敏感数据：明文存储口令/PII、审计日志缺失
- 弱查询：全表扫描/无界查询（资源风险）
- 存储过程：动态 SQL 使用 exec/execute 拼接

### 2.12 TypeScript（解释型/编译到 JS）

搜索模式：
```
search_files(path="/workspace", regex="(as\s+(any|unknown|string\[\])|child_process|eval\s*\(|new\s+Function|path\.join|innerHTML|dangerouslySetInnerHTML)", file_pattern="*.{ts,tsx}")
```

检查要点：
- 类型断言/any 泛滥：as any / as unknown 绕过类型系统的输入校验（编译期检查失效，安全校验依赖人工实现）
- 原型污染：深合并处理不可信 JSON（与 JavaScript 相同，`js_prototype_chain_abuse`）
- XSS：innerHTML/dangerouslySetInnerHTML 插入用户数据
- 命令注入：child_process 拼接 shell
- 路径遍历：path.join 未规范化
- 装饰器/反射元数据：依赖注入容器配置的鉴权完整性
- 依赖漏洞：package-lock.json 版本比对与供应链风险

### 2.13 Kotlin（编译型/JVM）

搜索模式：
```
search_files(path="/workspace", regex="(readObject|XMLDecoder|SpelExpressionParser|Runtime\.getRuntime|createStatement|\!\!)", file_pattern="*.{kt,kts}")
```

检查要点：
- 与 Java 共享 JVM 生态漏洞面：反序列化（ObjectInputStream/Jackson/kotlinx.serialization）、表达式注入（SpEL/OGNL）、SQL 注入（字符串拼接查询）——按 2.1 Java 要点覆盖
- 空安全特性误用：!! 强制解包不可信输入（NPE 崩溃可作 DoS）、平台类型（Java 互操作边界）空值未校验
- 协程：结构化并发泄漏（GlobalScope 无界）、withTimeout/withTimeoutOrNull 竞态、suspend 中的非取消阻塞、共享可变状态（Mutex 缺失）
- 扩展函数/DSL 滥用：接收者作用域内隐式访问不受控状态
- 反射与序列化：kotlinx.serialization 反序列化不可信数据（类型混淆）
- 依赖漏洞：pom.xml/build.gradle 依赖版本比对

## 阶段 3：跨语言/内嵌代码核查

**目标**：补齐单语言视角盲区，核查宿主语言内嵌的标记/查询语言部分。

- **宿主语言内嵌 SQL**：Java/Python/C# 字符串中的 SQL —— 按 2.11 要点审计内嵌语句（参数化 vs 拼接）
- **模板内嵌代码**：JSP/ASPX/Blade/Vue 中的表达式与脚本 —— 按宿主 + 内嵌双视角审计
- **跨语言调用边界**：JNI/P-Invoke/子进程（联动 `mixed_parallel_scan`）
- **序列化桥接**：JSON/XML 跨语言数据传递的结构校验一致性

## 阶段 4：报告

1. 为每个确认的漏洞使用 `create_vulnerability_report` 创建报告
2. **每个报告必须标注**：涉及语言、漏洞类型（对应 `vulnerability_catalog` 清单编号与 CWE）、复现步骤和 PoC
3. 内嵌代码漏洞标注宿主语言与内嵌语言（如 "Java 内嵌 SQL"）
4. 修复漏洞（在同一文件中修复）并测试补丁以确认漏洞已移除
5. 交付报告时附语言覆盖清单：14 种语言的扫描结论（发现 X 个 / 无发现 / 无对应代码）
6. 所有报告漏洞修复后再使用 `finish_scan` 完成

## 效率原则

- 优先使用 `search_files`（ripgrep）按语言 file_pattern 分区扫描
- 语言专项审计并行分派子 agent，每个 agent 专注一种语言
- 使用 `python_action` 编写脚本自动化批量验证（如解析 go.mod/Cargo.lock 比对依赖版本）
- 使用 `think` 工具记录推理过程，特别是在跨语言数据流分析场景
- 大型代码库：优先覆盖认证、输入处理、内存管理和配置解析模块（高漏洞密度区域）

## 误报预防

**在报告任何漏洞之前，必须进行误报排除检查**。常见误报场景：

1. **语言安全特性误判** — Rust 安全子集（无 unsafe 的常规代码）内存安全由编译器保证；Go 的切片越界大多运行时 panic 而非内存破坏；Java 数组越界抛异常而非溢出——这些不是缓冲区溢出漏洞
2. **参数化查询不是 SQL 注入** — preparedStatement/ORM 参数绑定是安全用法
3. **数组参数命令执行不是命令注入** — 无 shell 解析的形式是安全的
4. **上游已有防护** — 看到危险代码不直接判漏洞，先追溯调用者是否已做检查
5. **框架自带防护未关闭** — Angular 消毒、Django CSRF 等默认保护生效时不是漏洞
6. **测试专用硬编码值不是漏洞** — 排除 test 目录与注释占位符
7. **标准库函数调用本身不是漏洞** — 必须结合上下文判断
8. **需要组合其他尚未被证实的漏洞才能利用的发现不是独立漏洞**
9. **PoC 不可行** — 无法构造完整攻击链的发现标记为"仅静态分析，需人工确认"

## 技能加载树

创建子 agent 时，按以下技能映射表选择正确的技能：

如果你是根 agent 正在创建子 agent，必须遵守以下规则：

1. **必须通过 `skills` 参数为子 agent 加载专项技能** — 不传 skills 的子 agent 无法有效审计源代码
2. **每个子 agent 只专注一个语言/漏洞类型** — 语言专项并行分派的前提是任务边界清晰
3. **推荐技能映射**：
   | 审计任务 | 应加载的 skills |
   |---------|---------------|
   | C/C++ 架构与内存审计 | `c_project` |
   | C/C++ 缓冲区溢出/内存安全/格式化字符串 | `buffer_overflow` / `memory_safety` / `format_string` |
   | C/C++ 整数溢出/路径遍历/命令注入 | `integer_overflow` / `path_traversal` / `command_injection` |
   | 资源耗尽/未释放资源 | `resource_exhaustion` / `file_operations` |
   | 注入类（SQL/代码/模板） | `sql_injection` / `rce` / `ssti` |
   | XSS / 原型污染 | `xss` / `js_prototype_chain_abuse` |
   | Kotlin/Java（JVM 生态共享） | 按 2.1/2.13 要点复用 Java 技能映射 |
   | XXE / NoSQL 注入 | `xxe` / `nosql_injection` |
   | SSRF / CSRF / 开放重定向 | `ssrf` / `csrf` / `open_redirect` |
   | 认证/JWT/越权 | `authentication_jwt` / `broken_function_level_authorization` / `idor` |
   | 硬编码凭证/敏感信息/弱加密 | `information_disclosure` / `c_crypto_audit` |
   | 依赖漏洞核查 | `dependency_rules` |
   | 配置合规核查 | `config_rules` |
   | 多语言国标合规审计 | `gbt_compliance` |
   | 混合语言/片段代码/并行扫描 | `mixed_parallel_scan` |
   | 框架安全审计（Spring/FastAPI 等） | `framework_audit` |
   | 漏洞检测种类全覆盖 | `vulnerability_catalog` |
   | 误报排除与验证 | `false_positive_elimination` |
   | 反证思维验证 | `adversarial_verification` |
4. **如果子 agent 需要额外知识**，子 agent 自身可在运行时使用 `load_skill` 按需加载
5. **不要加载与当前语言无关的技能** — Go/Rust 项目不加载 C 专属的 `format_string`；前端 agent 不加载服务端扫描技能

## 明确不属于安全漏洞的情况

以下情况不构成安全漏洞，不得创建漏洞报告：

- 参数化查询/ORM 参数绑定是 SQL 注入的安全用法，不是漏洞
- 数组参数形式的命令执行（无 shell 解析）不是命令注入
- 语言运行时保证的越界行为（Java/Rust 安全子集）不是缓冲区溢出
- 配置项参数接受路径参数是正常功能，不是路径遍历
- 需要管理员权限才能修改的配置项不是攻击向量
- 配置项的默认值本身不是安全漏洞
- 被后续检查覆盖的初始化代码不是漏洞
- 仅为测试目的存在的硬编码值不是漏洞
- 标准库函数调用本身不是漏洞，必须结合上下文判断
- 框架已提供完整防护的 API 调用不是漏洞（除非防护被配置关闭）
- 编译器警告不是漏洞
- 测试代码中的问题不构成产品漏洞
- 仅满足「如果有 bug」但当前代码路径上不可达的情况不是漏洞
- 需要组合其他尚未被证实的漏洞才能利用的发现不是独立漏洞
