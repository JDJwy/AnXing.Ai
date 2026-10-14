---
name: framework_audit
description: 面向 13 种主流框架（Spring Boot/Spring Cloud/Dubbo、Flask/Django/FastAPI、Vue/ReactJS/Angular、Node.js/Laravel/Express）的安全审计深度模式，识别框架安全漏洞、依赖组件漏洞及不合规配置项
---

# 主流框架安全审计模式

面向 13 种主流框架开发的软件源代码安全审计，可精准识别**框架安全漏洞**、**依赖组件漏洞**及**不合规的配置项**。

## 覆盖框架清单

| 类别 | 框架 |
|------|------|
| Java 微服务框架 | Spring Boot、Spring Cloud、Dubbo |
| Python Web 框架 | Flask、Django、FastAPI |
| 前端框架 | Vue、ReactJS、Angular |
| 后端服务框架 | Node.js、Laravel、Express |

## 方法论

采用"框架感知审计"策略：**先识别框架与版本 → 再核查依赖树 → 按框架特性专项扫描 → 最后做配置合规核查**。

- **框架安全漏洞**：框架自身版本的已知漏洞（CVE）+ 框架特性误用导致的漏洞（如 Spring SpEL 注入、Vue v-html XSS）
- **依赖组件漏洞**：依赖树解析、版本比对、传递依赖带入的已知漏洞组件
- **不合规配置项**：对照框架安全配置基线核查（调试模式、敏感信息暴露、默认凭证、CORS、会话、TLS 等）

## 结构化推理引导

对每个关键发现，按以下 5 步系统化推理，避免遗漏漏洞或产生误报：

### 步骤 1：识别输入源
- 这个数据从哪里来？（HTTP 请求、配置文件、环境变量、第三方回调？）
- 攻击者能控制吗？（直接控制/间接控制/完全不可控？）
- 经过什么路径到达当前代码位置的？（框架中间件/拦截器/过滤器链）

### 步骤 2：追踪到 Sink
- 数据最终到达哪个安全敏感操作？（ORM 查询拼接、模板渲染、文件写入、命令执行、反射调用？）
- 该 Sink 在当前框架下的不安全使用形态是什么？（框架 API 误用 vs 框架自身缺陷）

### 步骤 3：检查防护
- 框架自带防护是否生效？（Spring Security 过滤器链、Django CSRF 中间件、Angular 消毒器）
- 防护是否完整？有没有绕过可能？（配置关闭了防护？误用了绕过 API？）
- 是否存在多个防护层但每个都不完备？

### 步骤 4：判断可利用性
- 能满足漏洞三条件吗？（攻击路径清晰 / 输入可控 / 安全边界突破）
- 与框架版本相关吗？该版本是否已修复？（先比对版本再确认 CVE 类发现）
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
- 如仍失败，更换方法（如依赖解析失败 → 直接读锁定文件核对版本）

### 2. 空结果/无发现
- 确认搜索条件是否正确（regex、路径、文件类型）
- 放宽条件再试一次（如不限定 file_pattern）
- 如果确实无发现，记录并继续下一个任务

### 3. 版本信息缺失
- 依赖清单中无版本号 → 查锁定文件（pom.xml 的依赖树、package-lock.json、yarn.lock）
- 锁定文件也不存在 → 从 import/代码特征推断大致版本线，标注"版本推断，需人工确认"
- 无法判定版本的 CVE 类发现降级为"疑似，需人工比对"

### 4. 迭代次数逼近上限
- 收到接近上限警告后，立即用 agent_finish 或 finish_scan 收口
- 不要尝试在新迭代中开始新任务
- 优先完成当前进行中的报告和修复

---

## 阶段 1：框架与版本识别

**目标**：准确识别项目使用的框架、版本及依赖清单，为后续核查建立基线。

### 1.1 框架识别

按文件特征识别框架：

| 框架 | 识别特征 |
|------|---------|
| Spring Boot | pom.xml/build.gradle 含 spring-boot-starter；@SpringBootApplication 注解 |
| Spring Cloud | spring-cloud-dependencies、@EnableDiscoveryClient/@EnableFeignClients |
| Dubbo | dubbo-spring-boot-starter、@DubboService/@DubboReference、dubbo 协议配置 |
| Flask | from flask import Flask、app.py 单文件、Jinja2 模板 |
| Django | manage.py、settings.py、urls.py、requirements.txt 含 django |
| FastAPI | from fastapi import FastAPI、main.py + uvicorn |
| Vue | package.json 含 vue、.vue 单文件组件、vue.config.js |
| ReactJS | package.json 含 react、JSX/TSX 文件、CRA/Next.js 脚手架 |
| Angular | angular.json、src/app/*.ts、package.json 含 @angular/core |
| Node.js | package.json + 入口 js 文件、express 依赖 |
| Laravel | composer.json、artisan、routes/web.php、.env |
| Express | package.json 含 express、app.use(express.json()) |

### 1.2 版本与依赖清单定位

关键文件：
- Java：pom.xml、build.gradle、gradle.lockfile
- Python：requirements.txt、pyproject.toml、Pipfile.lock、poetry.lock
- 前端/Node.js：package.json、package-lock.json、yarn.lock、pnpm-lock.yaml
- PHP：composer.json、composer.lock

命令示例：
```
list_files(path="/workspace", recursive=true)
str_replace_editor(command="view", path="/workspace/pom.xml")
search_files(path="/workspace", regex="<spring-boot|<artifactId>spring-cloud|<version>", file_pattern="pom.xml")
```

## 阶段 2：依赖组件漏洞核查

**目标**：识别依赖树中的已知漏洞组件，包括传递依赖。

### 2.1 依赖树解析

- 解析主依赖清单（pom.xml / package.json / requirements.txt / composer.json）
- 解析锁定文件获取精确版本（package-lock.json、yarn.lock、poetry.lock 等）
- 追踪传递依赖（Maven 依赖树、npm 嵌套依赖、pip 传递依赖）

命令示例：
```
python_action(script="解析 pom.xml 提取所有 artifactId/version 对")
python_action(script="解析 package-lock.json 提取所有 version")
```

### 2.2 版本漏洞比对

- 将每个依赖版本与已知漏洞公告比对（CVE 库、框架安全公告、GitHub Advisory）
- 重点关注：框架核心组件（spring-core、django、flask、express、react 等）、序列化库（Jackson、SnakeYAML、pickle）、模板引擎、HTTP 客户端
- 记录：组件名、当前版本、受漏洞影响版本区间、修复版本

### 2.3 供应链风险点

- 依赖安装来源是否可信（私有仓库 vs 公共仓库、版本固定 vs 浮动版本如 ^1.2.3）
- 安装/构建脚本中是否有 postinstall 等可执行钩子（npm scripts 供应链风险）
- 锁定文件是否提交到仓库（缺失锁定文件 → 版本不可复现风险）

## 阶段 3：框架专项漏洞扫描

**目标**：按框架特性逐类核查高发漏洞模式。

### 3.1 Spring Boot（Java 微服务）

搜索模式：
```
search_files(path="/workspace", regex="(actuator|management\.endpoints|@EnableActuator)", file_pattern="*.{java,yml,yaml,properties}")
search_files(path="/workspace", regex="(SpelExpressionParser|@Value\s*\(|ExpressionParser)", file_pattern="*.java")
```

检查要点：
- Actuator 端点暴露：/actuator/env、/actuator/heapdump、/actuator/configprops 未授权访问（信息泄露、可配合利用）
- SpEL 表达式注入：@Value("${...}")、SpelExpressionParser 解析用户输入
- 反序列化：SnakeYAML、XStream、原生 Java 反序列化处理不可信数据
- Spring Security 配置缺失：无 SecurityFilterChain、permitAll 过宽
- 版本已知漏洞：Spring Framework CVE（RCE 类）、Spring Boot 版本比对
- 自动配置泄露：错误页泄露堆栈、静态资源目录暴露敏感文件

### 3.2 Spring Cloud（Java 微服务）

检查要点：
- Spring Cloud Gateway：路由配置注入点（CVE-2022-22947 SpEL RCE 类）、GlobalFilter 白名单
- 配置中心：Config Server 配置内容暴露、明文密钥下发
- 服务发现：Eureka/Consul 注册中心未授权、实例元数据含敏感信息
- Feign/OpenFeign 客户端信任边界：服务间调用无鉴权、重试放大攻击
- 网关路由：路由规则绕过（路径规范化差异）

### 3.3 Dubbo（Java 微服务）

搜索模式：
```
search_files(path="/workspace", regex="(@DubboService|@DubboReference|dubbo\.protocol|dubbo\.registry)", file_pattern="*.{java,yml,yaml,xml}")
```

检查要点：
- 反序列化：hessian2 协议处理不可信数据（历史 RCE CVE 链）
- 协议/端口暴露：dubbo 协议端口公网暴露、telnet 端口未关闭
- 服务注册鉴权：注册中心未鉴权、provider 无调用方校验
- 泛化调用：GenericService 对不可信调用者开放

### 3.4 Flask（Python Web）

搜索模式：
```
search_files(path="/workspace", regex="(app\.run|render_template_string|Environment\(|Pickle|loads)", file_pattern="*.py")
```

检查要点：
- debug 模式：app.run(debug=True) 生产开启 → Werkzeug 调试器 RCE
- SSTI 模板注入：render_template_string 拼接用户输入
- 反序列化：pickle.loads 处理不可信数据、session cookie 使用 pickle serializer
- SECRET_KEY：硬编码/弱密钥 → session 伪造
- 中间件缺失：无 CSRF 防护（Flask-WTF 未启用）、响应头缺失

### 3.5 Django（Python Web）

搜索模式：
```
search_files(path="/workspace", regex="(DEBUG\s*=|SECRET_KEY|raw\(|extra\(|serializers\.)", file_pattern="*.{py,settings}")
```

检查要点：
- DEBUG=True 生产开启 → 异常页泄露配置与源代码路径
- SECRET_KEY 硬编码/提交到仓库 → session 伪造、签名篡改
- SQL 注入：.raw()/.extra() 拼接、filter 误用字典参数
- CSRF 中间件缺失或 exempt 滥用
- ALLOWED_HOSTS 配置缺失/过宽 → Host 头注入
- 反序列化：SESSION_SERIALIZER=pickle、cPickle 处理不可信数据

### 3.6 FastAPI（Python Web）

搜索模式：
```
search_files(path="/workspace", regex="(CORSMiddleware|OAuth2PasswordBearer|Depends\(|include_router)", file_pattern="*.py")
```

检查要点：
- /docs、/redoc、/openapi.json 生产环境暴露（攻击面地图泄露）
- CORS 中间件配置过宽（allow_origins=["*"] + allow_credentials）
- OAuth2/令牌配置缺陷：密钥硬编码、无过期校验
- Pydantic 校验绕过：额外字段策略、类型强制边界
- 依赖注入缺陷：Depends 中无鉴权、Security 缺失
- 模板/Jinja2 渲染用户输入（SSTI）

### 3.7 Vue（前端）

搜索模式：
```
search_files(path="/workspace", regex="(v-html|dangerouslySetInnerHTML|localStorage|sessionStorage)", file_pattern="*.{vue,js,ts}")
```

检查要点：
- v-html 渲染不可信数据 → DOM XSS
- localStorage/sessionStorage 存敏感数据（token、个人信息）无加密
- Vuex store 含敏感状态、客户端权限校验可绕过
- 路由守卫仅前端实现（后端无对应校验）
- 构建配置泄露：环境变量混入生产包（VUE_APP_*）

### 3.8 ReactJS（前端）

搜索模式：
```
search_files(path="/workspace", regex="(dangerouslySetInnerHTML|eval\s*\(|new Function|localStorage)", file_pattern="*.{js,jsx,ts,tsx}")
```

检查要点：
- dangerouslySetInnerHTML 渲染不可信数据 → DOM XSS
- eval/new Function 执行动态代码
- 源码/构建产物中硬编码 API key、密钥（process.env 误打包）
- 客户端路由与权限校验可绕过（仅 UI 层）
- 第三方组件漏洞（依赖树核查）
- href 属性注入 javascript: 伪协议

### 3.9 Angular（前端）

搜索模式：
```
search_files(path="/workspace", regex="(bypassSecurityTrust|DomSanitizer|innerHTML|localStorage)", file_pattern="*.ts")
```

检查要点：
- bypassSecurityTrustHtml/ByPassSecurityTrust 系列绕过 Angular 内置 XSS 消毒
- 动态 innerHTML 绑定用户输入
- 路由守卫仅前端实现
- environment.ts 环境文件含敏感配置（apiKey、endpoints）
- 依赖组件漏洞（依赖树核查）

### 3.10 Node.js（后端服务）

搜索模式：
```
search_files(path="/workspace", regex="(child_process|exec\s*\(|eval\s*\(|path\.join\s*\(|Object\.assign|merge\s*\()", file_pattern="*.{js,ts}")
```

检查要点：
- 原型污染：深合并/递归 merge 处理不可信 JSON
- 命令注入：child_process.exec/spawn 拼接用户输入
- 路径遍历：path.join(__dirname, userInput) 未规范化（.. 穿越）
- 不安全的反序列化：node-serialize、vm 模块
- 依赖漏洞与供应链：postinstall 脚本、浮动版本依赖
- 常见中间件配置错误：express.static 目录暴露、body 大小无限制

### 3.11 Laravel（PHP 后端）

搜索模式：
```
search_files(path="/workspace", regex="(APP_KEY|APP_DEBUG|unserialize|env\s*\(|DB_HOST)", file_pattern="*.{php,env}")
```

检查要点：
- .env 文件泄露（配置含数据库口令、APP_KEY、云凭证）
- APP_DEBUG=true 生产开启 → 异常页泄露环境变量
- APP_KEY 泄露/弱生成 → Laravel 反序列化 RCE（CVE-2018-15133 类）
- unserialize() 处理不可信数据
- 路由/中间件缺失：无 auth 中间件的路由可直达
- Mass Assignment：模型 $fillable 未限制批量赋值
- Blade 模板 {{ }} 与 {!! !!} 混用导致 XSS

### 3.12 Express（Node.js 后端）

搜索模式：
```
search_files(path="/workspace", regex="(cors\s*\(|res\.render|sendFile|express\.static|app\.use\s*\()", file_pattern="*.{js,ts}")
```

检查要点：
- CORS 配置：app.use(cors({origin:'*', credentials:true}))
- 模板注入：res.render 使用不可信数据/引擎配置不当
- 静态目录暴露：express.static 指向敏感目录、无白名单
- 路径遍历：sendFile/静态服务未规范化
- body-parser 限制缺失 → 资源耗尽；文件上传无大小/类型限制
- 会话中间件配置：cookie 无 Secure/HttpOnly、会话密钥弱

### 3.13 前端/后端交叉项（所有框架通用）

- 依赖组件漏洞（阶段 2 统一覆盖）
- 前端密钥与凭据硬编码（即使后端框架也检查前端目录）
- 跨框架数据流：前端输入的校验不能替代后端校验（双端校验一致）

## 阶段 4：不合规配置项核查（GB/T 39412 环境安全缺陷类）

**目标**：对照安全配置基线核查不合规配置项。

### 4.1 调试/开发模式配置

| 框架 | 不合规配置 |
|------|-----------|
| Spring Boot | spring.profiles.active=dev 上生产、management.endpoints.web.exposure.include=* |
| Django | DEBUG=True |
| Flask | app.run(debug=True) |
| Laravel | APP_DEBUG=true |
| FastAPI | 生产暴露 /docs、/redoc |
| 通用 | 错误处理返回完整堆栈（泄露内部实现与路径） |

### 4.2 敏感信息配置

- 硬编码密钥/口令：SECRET_KEY、APP_KEY、JWT_SECRET、数据库口令、云凭证
- 配置文件提交到仓库：.env、application-dev.yml、secrets 目录
- 日志配置：debug 级别日志打印敏感数据（口令、token、身份证号）
- Actuator/env 端点、/env 路由暴露环境变量

### 4.3 安全特性配置

- CORS：allow_origins=["*"] 且 allow_credentials=True / origin: '*' + credentials
- 会话/Cookie：无 Secure、无 HttpOnly、无 SameSite、超时过长
- TLS：生产未强制 HTTPS（无重定向）、证书配置错误
- 权限默认配置：admin 账号默认开启、默认口令未修改、默认密钥未更换

### 4.4 依赖与构建配置

- 依赖版本未固定（浮动版本 ^x.y.z 无锁定文件）
- 已知漏洞组件版本未升级（与阶段 2 联动）
- 测试/开发依赖进入生产构建

## 阶段 5：报告

1. 为每个确认的漏洞使用 `create_vulnerability_report` 创建报告
2. **框架漏洞报告必须标注**：框架名称、版本号、漏洞类型（框架自身漏洞 CVE / 框架特性误用 / 依赖组件漏洞 / 配置项不合规）、对应修复版本或配置修改建议
3. 依赖组件漏洞列出：组件名、当前版本、受影响区间、修复版本
4. 配置项不合规列出：配置键、当前值、合规要求值
5. 修复漏洞（在同一文件中修复）并测试补丁以确认漏洞已移除
6. 所有报告漏洞修复后再使用 `finish_scan` 完成

## 效率原则

- 优先使用 `search_files`（ripgrep）按框架特征文件分区扫描
- 依赖核查优先用 `python_action` 脚本解析依赖清单，批量比对版本
- 13 种框架可并行分派子 agent，每个 agent 专注一个框架/类别
- 使用 `think` 工具记录推理过程，特别是在版本 CVE 判定与配置链路分析场景
- 大型代码库：优先覆盖框架入口（配置类、启动类、路由注册）与鉴权相关代码

## 误报预防

**在报告任何漏洞之前，必须进行误报排除检查**。常见误报场景：

1. **版本已修复** — CVE 类发现必须先比对项目实际版本与修复版本，已修复的不是漏洞
2. **框架自带防护未关闭** — Spring Security 默认保护、Angular 默认消毒、Django CSRF 默认开启；确认防护被配置关闭后才算漏洞
3. **开发/测试环境配置不是产品漏洞** — 但生产构建配置（Dockerfile 中的 debug 模式）属于漏洞
4. **框架 API 的合法用法** — 参数化查询、消毒器默认调用等标准用法不是漏洞
5. **客户端校验缺失不等于漏洞** — 前端校验仅是体验层，须后端无防护才构成越权/注入漏洞
6. **配置文件默认值本身不是漏洞** — 需结合运行环境判断（默认允许 + 生产环境实际可达才是）
7. **依赖存在漏洞但未实际调用** — 可达性不可证明时降级为 INFO 或标注"需人工确认"
8. **需要组合其他尚未被证实的漏洞才能利用的发现不是独立漏洞**

## 技能加载树

创建子 agent 时，按以下技能映射表选择正确的技能：

如果你是根 agent 正在创建子 agent，必须遵守以下规则：

1. **必须通过 `skills` 参数为子 agent 加载专项技能** — 不传 skills 的子 agent 无法有效审计框架代码
2. **每个子 agent 只专注一个框架/类别** — 13 种框架并行分派的前提是任务边界清晰
3. **推荐技能映射**：
   | 审计任务 | 应加载的 skills |
   |---------|---------------|
   | 多语言国标合规审计（标准对标） | `gbt_compliance` |
   | 混合语言/片段代码/并行扫描 | `mixed_parallel_scan` |
   | FastAPI 专项 | `fastapi` |
   | Next.js/React 专项 | `nextjs` |
   | 依赖组件漏洞核查 | `dependency_rules` |
   | 配置项合规核查 | `config_rules` |
   | 认证与授权逻辑审计 | `authentication_jwt` |
   | 注入类漏洞核查 | `sql_injection` / `command_injection`（若模式白名单允许） |
   | 前端 XSS 核查 | `xss`（若模式白名单允许） |
   | 资源耗尽/会话驻留审计 | `resource_exhaustion` |
   | 误报排除与验证 | `false_positive_elimination` |
   | 反证思维验证 | `adversarial_verification` |
4. **如果子 agent 需要额外知识**，子 agent 自身可在运行时使用 `load_skill` 按需加载
5. **不要加载与当前审计框架无关的技能** — Java 框架项目不加载 Python 专属检查，前端 agent 不加载服务端扫描技能

## 明确不属于安全漏洞的情况

以下情况不构成安全漏洞，不得创建漏洞报告：

- 框架 API 的标准安全用法（参数化查询、默认消毒器）不是漏洞
- 已修复版本的 CVE 不是漏洞（版本比对后再确认）
- 开发/测试环境配置不是产品漏洞（生产构建配置才是）
- 配置项的默认值本身不是安全漏洞
- 需要管理员权限才能修改的配置项不是攻击向量
- 仅为测试目的存在的硬编码值不是漏洞
- 框架已提供完整防护的 API 调用不是漏洞（除非防护被配置关闭）
- 编译器警告不是漏洞
- 测试代码中的问题不构成产品漏洞
- 依赖存在漏洞但无法证明可达的不是确定漏洞，应标记"需人工确认"
- 需要组合其他尚未被证实的漏洞才能利用的发现不是独立漏洞
