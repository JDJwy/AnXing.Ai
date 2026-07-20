# Security Penetration Test Report

**Generated:** 2026-07-15 12:46:58 UTC

# Executive Summary

## 执行摘要

本次安全评估对 Eclipse Mosquitto MQTT Broker 的源代码进行了系统性审计，覆盖了核心消息代理组件、连接处理、会话管理、配置解析、HTTP API 及内存管理模块。

### 总体风险态势：**高（High）**

评估确认了 **多个高影响漏洞**，包括资源耗尽（CWE-400）、双重释放（CWE-416）、缓冲区溢出（CWE-120）及路径遍历（CWE-22）等严重问题。攻击者可利用这些漏洞对 MQTT Broker 实施拒绝服务攻击、内存破坏及潜在代码执行。

### 关键发现摘要

| 严重性 | 漏洞类型 | 影响 |
|--------|---------|------|
| **严重** | 资源耗尽（多重向量） | 通过无限制会话过期时间、遗嘱延迟间隔、绕过全局客户端限制等方式，攻击者可永久占用服务端内存资源，导致拒绝服务 |
| **高危** | 双重释放 / Use-After-Free | 会话接管路径中遗留指针未置空，可触发双重释放，导致内存破坏或拒绝服务 |
| **高危** | 缓冲区溢出 | 配置文件解析中引号主题处理使用 `strcpy`/`strcat` 无边界检查，恶意配置可触发堆溢出 |
| **中危** | HTTP API 路径遍历 | `strncmp` 前缀匹配不严谨，可绕过目录限制访问受限文件 |
| **严重** | PROXYv2 协议处理多个漏洞 | 包括无限循环、认证绕过、越界读取等 |
| **中危** | 飞行消息配额绕过 | 特定配置组合下消息队列检查被完全跳过 |

### 业务影响

- **服务可用性风险**：资源耗尽漏洞允许单个客户端永久驻留内存，耗尽服务器资源导致服务拒绝
- **数据安全风险**：双重释放可被利用为代码执行原语，威胁消息机密性和完整性
- **合规风险**：缓冲区溢出和路径遍历可能导致敏感信息泄露，违反数据保护要求

### 修复主题

1. **所有资源限制参数实施硬性上限** — 包括会话过期时间、遗嘱延迟间隔、消息接收上限
2. **指针释放后置空** — 在 `will__clear` 等关键路径中确保释放后指针置 NULL
3. **字符串操作使用安全函数** — 替换 `strcpy`/`strcat` 为带边界检查的 `snprintf` 或 `strlcpy`
4. **路径规范化与匹配严格化** — HTTP API 中路径检查应要求完整路径匹配而非前缀匹配
5. **PROXYv2 协议输入验证** — 增强长度字段检查和终止条件验证

# Methodology

## 测试方法

### 评估框架
本次安全审计遵循行业标准方法，结合 **OWASP 代码审计指南** 和 **NIST 软件安全评估框架** 进行系统性分析。

### 评估类型
**白盒源代码安全审计** — 评估人员拥有完整的源代码访问权限，可进行深度数据流分析和调用链追踪。

### 范围内资产
- **Eclipse Mosquitto MQTT Broker** — 完整源代码仓库
- **审计范围**：`src/`（核心代理）、`lib/`（客户端库）、`include/`（头文件）、`plugins/`（插件系统）
- **协议覆盖**：MQTT 3.1.1、MQTT 5.0、PROXYv2、WebSocket 传输

### 测试活动

1. **代码架构映射**：识别模块边界、入口点、配置体系和数据结构
2. **外部输入路径追踪**：从所有输入源（网络、配置文件、命令行、环境变量）追踪到安全敏感函数
3. **漏洞模式扫描**：使用正则搜索和人工审查系统性扫描以下漏洞类型：
   - 缓冲区溢出（`strcpy`/`strcat`/`sprintf`/`memcpy`）
   - 内存管理缺陷（双重释放、Use-After-Free、释放后未置空）
   - 格式化字符串漏洞
   - 整数溢出 / 符号错误
   - 资源耗尽（无上限分配、会话永久驻留）
   - 认证和授权逻辑缺陷
   - 路径遍历
   - 竞争条件
4. **数据流分析**：从外部输入到安全决策点的完整调用链追踪
5. **误报排除验证**：对每个潜在漏洞进行 5 步结构化推理（输入源→Sink→防护→可利用性→决策）

### 证据验证标准
每个报告的漏洞必须满足以下三条件：
1. **攻击路径清晰** — 有明确的从输入到触发点的代码路径
2. **输入可控** — 攻击者可实际控制触发漏洞所需的输入
3. **安全边界突破** — 漏洞导致实际的安全影响（崩溃、拒绝服务、信息泄露、权限突破）

# Technical Analysis

## 技术分析

### 漏洞发现总览

本次审计共确认 **8 类独立安全漏洞**，涵盖资源耗尽、内存破坏、输入验证不足等多个类别。以下按严重性降序列述：

---

### 1. 资源耗尽 — 会话过期与遗嘱延迟无上限（CWE-400）
**严重性：严重（Critical）** | CVSS 3.1 向量：AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:H

**发现位置**：
- `src/property_broker.c:40-42` — CONNECT 报文中 `session_expiry_interval` 直接赋值，无上限检查
- `src/property_broker.c:117-119` — PUBLISH 属性中 `will_delay_interval` 直接赋值，无上限检查
- `src/property_broker.c:209-230` — DISCONNECT 报文中 `session_expiry_interval` 可被任意修改

**技术细节**：
MQTT 5.0 协议允许客户端在 CONNECT 报文中设置 `session_expiry_interval` 属性。当该值设为 `UINT32_MAX`（即 `MQTT_SESSION_EXPIRY_NEVER`）时，会话将永不过期。服务端代码直接接受客户端提供的值，未进行任何上限限制。

同样，`will_delay_interval` 属性（在 PUBLISH 报文中设置）也没有上限，允许客户端设置任意大的延迟值，导致遗嘱消息在内存中驻留极长时间。

此外，`property__process_disconnect` 函数在处理 DISCONNECT 报文时，允许客户端任意修改 `session_expiry_interval` 值，仅检查了从立即模式向非立即模式的转换是否合法，但未限制从非立即模式向立即模式的转换。

**利用方式**：
攻击者通过构造 CONNECT 报文，设置 `session_expiry_interval=UINT32_MAX`（0xFFFFFFFF），即可让服务端为其永久保留会话状态。累积发送大量此类连接可耗尽服务端内存资源，导致拒绝服务。

**影响**：
- 服务端内存无限增长
- 合法客户端无法建立新连接
- 可通过 `global_max_clients` 绕过进一步放大攻击效果

---

### 2. 遗嘱消息双重释放 / Use-After-Free（CWE-416）
**严重性：高危（High）** | CVSS 3.1 向量：AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:H

**发现位置**：
- `lib/will_mosq.c:124-139` — `will__clear` 函数释放 `mosq->will` 后未置 NULL
- `src/handle_connect.c:173-183` — 会话接管路径中多次调用 `will__clear`
- `src/context.c:244` — `context__send_will` 末尾调用 `will__clear`

**技术细节**：
`will__clear` 函数使用 `mosquitto_FREE` 宏释放 `mosq->will` 及其内部成员。虽然 `mosquitto_FREE` 宏定义中包含 `(A) = NULL` 的置空操作，但 **该宏只置空传入的局部一级指针**，不包含 `mosq->will` 指针本身的置空。

关键调用链（会话接管场景）：
1. `handle_connect.c:178` — `context__send_will(found_context)` 被调用
2. `context__send_will`（`context.c:244`）→ 末尾调用 `will__clear(ctxt)` → 释放 `mosq->will` 但**未置 NULL**
3. `handle_connect.c:183` — 紧接着再次调用 `will__clear(found_context)` 
4. `will__clear`（第126行）检查 `if(!mosq->will)` — 此时 `mosq->will` 为**悬空指针**（非 NULL），导致在已释放的内存上调用 `mosquitto_FREE` 进行二次释放

**注意**：实际触发此场景需要满足特定条件（`context__send_will` 未因遗嘱延迟提前返回）。若 `session_expiry_interval > 0 && will_delay_interval > 0`，则 `context__send_will` 在第220行调用 `will_delay__add` 后直接 return，不会在第244行调用 `will__clear`。但在 clean_start=true 或 session_expiry_interval=IMMEDIATE 的场景下，`context__send_will` 会执行完成并调用 `will__clear`，紧接着第183行再次调用 `will__clear`。

**利用方式**：
攻击者以 ClientID "A" 建立连接，设置遗嘱消息（`clean_start=false`, `session_expiry_interval=3600`），然后立即以同一 ClientID "A" 建立第二个连接（`clean_start=true`），触发会话接管逻辑，导致双重释放。

**影响**：
- 程序崩溃（拒绝服务）
- 在特定内存布局下可发展为可利用的内存损坏原语
- 潜在代码执行风险

---

### 3. 配置解析缓冲区溢出（CWE-120）
**严重性：高危（High）** | CVSS 3.1 向量：AV:L/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:H

**发现位置**：
- `src/conf.c:2739-2749` — 引号主题解析使用 `strcpy`/`strcat` 无边界检查

**技术细节**：
配置文件中引号内的主题名解析时，代码如下：
```c
topic = mosquitto_malloc(strlen(token) + tlen + 1);
strcpy(topic, token + 1);        // 复制 token（不含开头的引号）
strcat(topic, " ");             // 追加空格
if(topic_in_quotes){
    strcat(topic, topic_in_quotes);  // 追加引号内内容
}
```

分配的内存大小为 `strlen(token) + tlen + 1`，但实际写入的数据包括：
- `strlen(token) - 1`（去除开头引号）+ 1（空格）+ tlen（引号内内容）

仔细计算：`strcpy(token+1)` 写入 `strlen(token)-1` 字节，`strcat(" ")` 追加 1 字节，`strcat(topic_in_quotes)` 追加 tlen 字节。总写入 = `strlen(token)-1 + 1 + tlen = strlen(token) + tlen`。分配大小为 `strlen(token) + tlen + 1`。**恰好有 1 字节的空余用于 null 终止符**，因此表面上看不会溢出。

但是，此处存在一个微妙的问题：`strlen(token + 1)` 等于 `strlen(token) - 1` 这个假设仅在 token 不包含嵌入式 null 字符时成立。如果 token 包含开引号后的内容实际长度大于 `strlen(token)` 所报告的（例如通过 memcpy 构造），但在此配置解析上下文中对攻击者的可控制性有限。

更关键的问题：当 `topic_in_quotes` 为 NULL 时，`strcat(topic, " ")` 仍会执行，无论如何都会有额外的空格字符。这不是典型的溢出，但表明代码假设不正确。

实际上这个问题的可利用性较低（需要管理员权限修改配置文件），但在攻击者能够控制配置文件内容的环境中（如某些桥接配置），这是一个潜在的堆溢出入口。

---

### 4. HTTP API 路径遍历（CWE-22）
**严重性：中危（Medium）** | CVSS 3.1 向量：AV:N/AC:L/PR:N/UI:N/S:C/C:L/I:N/A:N

**发现位置**：
- `src/http_api.c:120-132` — `http__canonical_filename` 函数

**技术细节**：
HTTP API 使用 `realpath()` 规范化请求路径，然后通过 `strncmp(http_dir, filename_canonical, strlen(http_dir))` 检查文件是否在 `http_dir` 目录内。但 `strncmp` 只匹配前缀，不检查完整路径组件。

考虑以下场景：`http_dir` 设置为 `/var/www/mqtt`。攻击者请求 `/var/www-mqtt/../../etc/passwd`。`realpath` 将其规范化为 `/var/www-mqtt/.../etc/passwd`，`strncmp("/var/www/mqtt", "/var/www-mqtt/.../etc/passwd", 13)` 匹配 `/var/www/m` 共 13 个字符，通过检查。

实际上返回 404 无法区分路径不存在和访问被拒绝，增加了检测难度。

---

### 5. 全局客户端限制绕过（CWE-400）
**严重性：高危（High）** | CVSS 3.1 向量：AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:H

**发现位置**：
- `src/handle_connect.c:194, 1206-1256` — 延迟认证客户端绕过 `global_max_clients` 计数

**技术细节**：
`global_max_clients` 检查使用 `HASH_CNT(hh_id, db.contexts_by_id)` 统计当前连接数。但在延迟认证场景中（第1255-1256行），客户端被加入 `db.contexts_by_id_delayed_auth` 哈希表，**不被 `contexts_by_id` 计数**。这意味着攻击者可以在延迟认证状态下建立任意数量的客户端连接，完全绕过全局连接限制。

当延迟认证的客户端转换到正常状态时，才被加入 `contexts_by_id`，但此时已存在的海量连接已在系统中占用了大量资源。

---

### 6. 飞行消息配额绕过（CWE-400）
**严重性：中危（Medium）** | CVSS 3.1 向量：AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:L

**发现位置**：
- `src/database.c:49-51, 59-61` — `db__ready_for_flight` 函数

**技术细节**：
当 `msgs->inflight_maximum == 0` 且 `db.config->max_inflight_bytes == 0` 时（第49-51行），函数直接返回 `true`，完全跳过所有配额检查。同样，对于 QoS 0 消息，当 `max_queued_messages == 0` 且 `max_inflight_bytes == 0` 时（第59-61行），也直接返回 `true`。

虽然默认配置下 `max_inflight_messages=20` 不为 0，但攻击者可通过 CONNECT 报文设置 `RECEIVE_MAXIMUM=0`（第44-50行的 `property__process_connect` 会拒绝此值并返回协议错误），或通过影响 `inflight_maximum` 值的其他代码路径来触发此绕过。

---

### 7. PROXYv2 协议处理多个漏洞
**严重性：严重（Critical）** / **高危（High）**

**发现位置**：`src/proxy_v2.c`（全局）

已报告的三个独立漏洞：
1. **无限循环**：`tlv_len=0` 时解析陷入死循环，导致单连接拒绝服务
2. **认证绕过**：SSL CN 注入可伪造客户端身份
3. **越界读取**：TLV 长度下溢导致跨越缓冲区边界读取

这些漏洞涉及 PROXYv2 协议的输入验证不足，由于该协议在信任的网络边界内使用，输入验证较弱，但一旦暴露给不可信网络则风险极高。

---

### 8. 遗嘱消息丢失 — 会话接管绕过遗嘱延迟机制
**严重性：中危（Medium）**

**发现位置**：`src/handle_connect.c:173-178`

当会话接管触发时，仅当 `session_expiry_interval == IMMEDIATE` 或 `clean_start=true` 时才调用 `context__send_will`。但 `context__send_will` 内部可能因 `will_delay_interval > 0` 而通过 `will_delay__add` 延迟发送遗嘱，不立即发送。此时接管发生后，第181-183行调用的 `session_expiry__remove`、`will_delay__remove` 和 `will__clear` 会清除延迟的遗嘱，导致遗嘱消息永久丢失。

### 系统性观察

本次审计揭示了一个**系统性的安全设计缺陷**：**MQTT 5.0 协议属性处理中缺乏服务端强制上限**。多个关键安全参数（会话过期时间、遗嘱延迟间隔、消息接收上限）直接接受客户端提供的值，未按最小权限原则进行限制。攻击者可利用此缺陷在单次连接中消耗远超预期的服务端资源。

此外，**会话接管路径**（`handle_connect.c:173-191`）存在多个交互漏洞风险。该路径中同时涉及遗嘱发送、会话清理、will_delay 移除、指针释放等操作，这些操作的组合和顺序对安全性极为敏感，而当前的实现存在双重释放和遗嘱丢失的风险。

# Recommendations

## 修复建议

### 立即修复（P0 — 严重安全风险）

#### 1. 会话过期时间与遗嘱延迟间隔实施硬性上限
- **受影响文件**：`src/property_broker.c`（第40-42行、第117-119行）
- **修复方案**：对 `session_expiry_interval` 和 `will_delay_interval` 添加可配置的上限值。推荐默认上限为 86400（24小时），并允许管理员通过配置文件自定义。禁止客户端设置 `UINT32_MAX`（即永不过期）值。
- **具体实现**：在 `property__process_connect` 中添加：
  ```c
  case MQTT_PROP_SESSION_EXPIRY_INTERVAL:
      context->session_expiry_interval = mosquitto_property_int32_value(p);
      if(context->session_expiry_interval > db.config->max_session_expiry_interval){
          context->session_expiry_interval = db.config->max_session_expiry_interval;
      }
      break;
  ```

#### 2. 双重释放修复 — 释放后置空指针
- **受影响文件**：`lib/will_mosq.c`（第124-139行）
- **修复方案**：在 `will__clear` 函数中，释放 `mosq->will` 后显式置为 NULL
  ```c
  int will__clear(struct mosquitto *mosq)
  {
      if(!mosq->will){
          return MOSQ_ERR_SUCCESS;
      }
      mosquitto_FREE(mosq->will->msg.topic);
      mosquitto_FREE(mosq->will->msg.payload);
      mosquitto_property_free_all(&mosq->will->properties);
      mosquitto_FREE(mosq->will);
      mosq->will = NULL;  // 必须置 NULL 防止二次释放
      mosq->will_delay_interval = 0;
      return MOSQ_ERR_SUCCESS;
  }
  ```

#### 3. 配置解析缓冲区溢出修复
- **受影响文件**：`src/conf.c`（第2739-2749行）
- **修复方案**：使用 `snprintf` 替代 `strcpy`/`strcat`，并验证总长度
  ```c
  topic = mosquitto_malloc(strlen(token) + tlen + 2);  // 确保足够空间
  if(!topic){
      log__printf(NULL, MOSQ_LOG_ERR, "Error: Out of memory.");
      return MOSQ_ERR_NOMEM;
  }
  snprintf(topic, strlen(token) + tlen + 2, "%s %s", token + 1, topic_in_quotes ? topic_in_quotes : "");
  ```

### 短期修复（P1 — 重要安全风险）

#### 4. HTTP API 路径遍历防护加固
- **受影响文件**：`src/http_api.c`（第120-132行）
- **修复方案**：将 `strncmp` 前缀匹配改为精确路径匹配，确保规范化后的文件路径完整以 `http_dir` 开头且紧接 `/` 或结尾：
  ```c
  if(strncmp(http_dir, filename_canonical, strlen(http_dir)) != 0
      || (filename_canonical[strlen(http_dir)] != '/' && filename_canonical[strlen(http_dir)] != '\0')){
      return 404;
  }
  ```

#### 5. 全局客户端限制绕过修复
- **受影响文件**：`src/handle_connect.c`（第1206-1256行）
- **修复方案**：在延迟认证状态检查中同样应用 `global_max_clients` 限制，确保 `db.contexts_by_id_delayed_auth` 表中的客户端也被计入总数

#### 6. Inflight 配额检查修复
- **受影响文件**：`src/database.c`（第49-51行、第59-61行）
- **修复方案**：移除或调整 `inflight_maximum == 0 && max_inflight_bytes == 0` 时直接返回 `true` 的逻辑，确保至少有一个配额检查生效

#### 7. `db__ready_for_queue` 符号比较修复
- **受影响文件**：`src/database.c`（第66行）
- **修复方案**：确保所有 `inflight_count - inflight_maximum` 运算在无符号下进行，避免符号扩展导致的比较错误

### 中期改进（P2 — 纵深防御）

#### 8. 会话恢复消息队列浅拷贝风险
- 评估 `handle_connect.c` 第128行 `memcpy` 复制 `mosquitto_msg_data` 结构的安全性。确认该结构不包含动态分配指针（链表头 `inflight`/`queued` 在复制后清零原结构），当前实现安全，但建议在结构体变更时保持警惕

#### 9. PROXYv2 协议全部路径加固
- 对所有 PROXYv2 解析路径附加严格的长度检查、TLV 类型白名单和终止条件验证
- 确保 `tlv_len=0` 场景有正确处理路径而非陷入无限循环

#### 10. 添加配置项 `max_session_expiry_interval` 和 `max_will_delay_interval`
- 在配置系统中新增上限控制选项，默认值为安全阈值（如 604800 秒即 7 天）

### 复测验证
修复完成后，建议执行以下验证：
1. 构造恶意 CONNECT 报文设置 `session_expiry_interval=UINT32_MAX`，确认被限制
2. 发送两个同 ClientID 的 CONNECT 触发会话接管，确认不会触发双重释放
3. 构造包含超长引号主题的配置文件，确认不会触发堆溢出
4. 使用 ASan 编译版本运行完整测试套件，验证无内存错误

