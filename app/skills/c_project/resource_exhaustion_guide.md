---
name: resource_exhaustion
description: C 语言资源耗尽漏洞审计指南（无界内存增长/会话驻留/连接池耗尽/无配额限制）
---

# 资源耗尽漏洞审计指南

本指南覆盖 C 语言项目中的资源耗尽类漏洞，包括无界内存增长、会话/连接永久驻留、缺少配额限制、定时器/队列无限增长等场景。这类漏洞属于 **CWE-400: Uncontrolled Resource Consumption**。

## 核心特征识别

资源耗尽漏洞的典型模式：

| 漏洞模式 | 代码特征 | 攻击向量 |
|---------|---------|---------|
| 无界资源驻留 | 断开后 context 未释放 + 无过期清理机制 | 客户端反复连接/断开加速资源泄漏 |
| 无配额限制 | 资源分配无上限检查 | 批量创建资源耗尽内存 |
| 无界队列增长 | 队列/链表只增不减 | 持续入队不消费 |
| 定时器堆积 | 每请求创建定时器 + 无统一清理 | 频繁触发定时器创建 |
| 缓存无上限 | 缓存只添加不淘汰 | 填充缓存至 OOM |
| 外部可控生命周期 | 客户端可指定资源存活时间且服务端无上限 | 声明永不过期 |

## 阶段 1：资源生命周期追踪

### 1.1 定位资源分配入口

搜索动态资源分配点：

```
search_files(path="/workspace", regex="(malloc|calloc|realloc|new_context|new_session|create_.*|add_.*)\s*\(", file_pattern="*.c")
```

重点关注：
- 会话/连接上下文创建（`context_new`、`session_create`、`client_alloc`）
- 动态数组/哈希表插入（`hash_add`、`list_append`、`array_push`）
- 定时器注册（`timer_add`、`schedule_`、`set_timer`）
- 缓存条目添加（`cache_put`、`store_add`）

### 1.2 追踪资源释放路径

对每个分配入口，追踪对应的释放：

```
search_files(path="/workspace", regex="(free|destroy|delete|remove|expire|cleanup|purge|disconnect|close)\s*\(", file_pattern="*.c")
```

检查要点：
- **释放条件是否可达？** 是否存在"永不触发释放"的代码路径？
- **释放是否依赖外部输入？** 客户端能否控制资源存活时间？
- **是否有强制过期机制？** 即使客户端要求"永久保留"，服务端是否有兜底清理？

## 阶段 2：过期/清理机制审计

### 2.1 定位过期处理函数

```
search_files(path="/workspace", regex="(expire|expiry|expiration|timeout|ttl|lifetime|max_age)\s*", file_pattern="*.c")
search_files(path="/workspace", regex="(session_expiry|connection_timeout|client_expiration)\s*", file_pattern="*.c")
```

### 2.2 检查过期逻辑缺陷

**模式 1：永不过期分支 — 特殊值触发跳过清理**

```c
// 危险模式：特殊值（如 -1、0、UINT_MAX）表示"永不过期"，服务端无条件接受
void register_context(context_t *ctx, uint32_t expiry_value) {
    if (expiry_value == 0 || expiry_value == UINT32_MAX) {
        return;  // ← 漏洞点：资源永不加入过期检查链表
    }
    expiry_list_add(ctx, expiry_value);
}
```

检查要点：
- 客户端能否设置特殊值（如 `0`、`-1`、`UINT_MAX`）来绕过过期清理？
- 全局默认配置是否安全？`expiry_default = 0` 是否表示"不限制"？
- 服务端是否无条件接受客户端指定的生命周期？

**模式 2：过期链表缺失 — 某些资源类型被排除**

```c
// 危险模式：特定类型的资源不加入过期检查
void add_to_expiry_list(context_t *ctx) {
    if (ctx->flags & CTX_PERSISTENT) {
        // 持久化类型不加入链表，永不检查
        return;
    }
    list_add(expiry_list, ctx);
}
```

**模式 3：惰性清理 — 仅在触发时才清理**

```c
// 危险：只在有新连接时才清理，无连接时资源永远驻留
void maybe_cleanup() {
    if (active_connections == 0) {
        return;  // ← 没有活跃连接时不执行清理
    }
    clean_expired_sessions();
}
```

### 2.3 搜索定时器/清理函数调用点

```
search_files(path="/workspace", regex="(check_expiry|cleanup_expired|purge_old|gc|collect)\s*\(", file_pattern="*.c")
```

确认：
- 过期检查是否定期执行？
- 检查函数是否覆盖所有资源类型？
- 是否有资源被排除在检查范围之外？

## 阶段 3：配额/上限检查审计

### 3.1 定位配额配置项

```
search_files(path="/workspace", regex="(max_.*|limit|quota|cap|threshold)\s*=", file_pattern="*.c")
search_files(path="/workspace", regex="(max_sessions|max_connections|max_clients|max_entries|pool_size)\s*", file_pattern="*.c")
```

### 3.2 检查配额缺失

**危险模式：无配额检查的资源分配**

```c
// 危险：没有检查是否超过上限
context_t *ctx = malloc(sizeof(context_t));
hash_add(contexts_by_id, client_id, ctx);
// ← 缺少：if (hash_size(contexts_by_id) >= MAX_SESSIONS) { free(ctx); return ERROR; }
```

检查要点：
- 每种资源类型是否都有独立的最大上限？
- 上限检查是否在分配前进行？（先检查再分配，不是先分配再检查）
- 计数器是否考虑了所有状态（活跃 + 半开 + 等待清理）？

### 3.3 区分活跃资源 vs 持久化资源

```
search_files(path="/workspace", regex="(persistent|durable|stored|cached|retain)\s*", file_pattern="*.c")
```

关键问题：
- `max_connections` 是否限制持久化资源？（通常不限制，导致漏洞）
- 是否有独立的 `max_persistent_sessions` / `max_cached_entries`？

## 阶段 4：外部可控参数审计

### 4.1 定位外部输入驱动的资源参数

```
search_files(path="/workspace", regex="(expiry|keep_alive|timeout|interval|lifetime|ttl|duration)\s*=\s*(input|recv|argv|getenv|config)", file_pattern="*.c")
search_files(path="/workspace", regex="(expiry|timeout|interval|lifetime)\s*=\s*\w+->", file_pattern="*.c")
```

### 4.2 检查参数范围校验

**危险模式：无上限校验的外部参数**

```c
// 危险：直接接受客户端/配置文件中设置的值，无服务端上限
case OPT_TIMEOUT:
    context->timeout_ms = option_value;  // ← 缺少：if (option_value > MAX_TIMEOUT) cap_to_max();
    break;
```

检查要点：
- 协议属性中的资源生命周期参数（如心跳间隔、会话超时）是否有服务端上限？
- 配置文件参数是否可被非管理员用户修改？
- 参数范围检查是否考虑了边界值（`0`、`-1`、`UINT_MAX`）？

### 4.3 搜索特殊值处理

```
search_files(path="/workspace", regex="(NEVER|INFINITE|UINT_MAX|INT_MAX|0xFFFFFFFF|ULONG_MAX|~0)\s*", file_pattern="*.c")
search_files(path="/workspace", regex="==\s*0\s*\|\|\s*==\s*-1", file_pattern="*.c")
```

确认：
- `0` 是否表示"无限"或"禁用"？（常见设计失误）
- `-1` / `UINT_MAX` 是否表示"永不过期"？
- 这些特殊值是否触发了"跳过清理"逻辑？

## 阶段 5：哈希表/索引结构审计

### 5.1 定位资源索引结构

```
search_files(path="/workspace", regex="(hash|htable|dict|map|index|table|store)\s*(.*by_id|.*by_name|.*by_key)", file_pattern="*.c")
```

重点关注：
- `contexts_by_id`（会话索引）
- `clients_by_name`（客户端索引）
- `sessions_by_key`（会话存储）
- `cache_by_identifier`（缓存索引）

### 5.2 检查索引清理逻辑

```c
// 危险模式：断开连接后资源仍在索引中
void disconnect(context_t *ctx) {
    close(ctx->socket);
    // ← 缺少：hash_remove(contexts_by_id, ctx->client_id);
    if (ctx->persistent) {
        return;  // 持久化资源不删除
    }
    free(ctx);
}
```

检查要点：
- 断开连接时，非持久化资源是否从索引中移除？
- 持久化资源是否有独立的清理时机和数量上限？
- 索引是否持续增长无边界？

## 阶段 6：队列/缓冲区堆积审计

### 6.1 搜索生产-消费模式

```
search_files(path="/workspace", regex="(enqueue|dequeue|push_back|pop_front|ring_buffer|circular_buffer)\s*\(", file_pattern="*.c")
search_files(path="/workspace", regex="(msg_queue|event_queue|task_queue|work_queue)\s*", file_pattern="*.c")
```

检查要点：
- 入队速率是否受外部控制？
- 出队是否有速率限制或阻塞机制？
- 队列是否有最大容量限制？
- 队列满时是丢弃还是无限增长？

## 阶段 7：动态验证

### 7.1 构造资源耗尽攻击

根据项目接口构造触发输入：
- 循环创建资源后立即断开（测试资源是否释放）
- 声明资源永不过期（测试服务端上限）
- 高速率入队不出队（测试队列上界）
- 持续写入缓存不读取（测试缓存淘汰机制）

### 7.2 执行压力测试

```bash
# 循环创建资源并断开
for i in $(seq 1 10000); do
    ./client_tool --name "stress_$i" --keep-alive 0xFFFFFFFF --disconnect
done
```

观察：
- 进程内存是否持续增长（`ps aux` / `top` / `/proc/<pid>/status`）
- 是否达到 OOM（进程被 kill）
- 资源计数是否无上限（服务端日志/统计）
- 断开后内存是否回落

### 7.3 内存分析

使用 Valgrind massif 或 ASAN/LSan：

```
terminal_execute(command="cd /workspace && valgrind --tool=massif --massif-out-file=massif.out ./server_app")
terminal_execute(command="ms_print massif.out")
```

检查：
- 内存峰值是否随请求线性增长
- 是否存在"只增不减"的内存区域

### 7.4 动态验证不可行时的替代方案

- 绘制资源生命周期图（创建 → 入索引 → 断开 → 清理路径）
- 标记"永不清理"的代码分支
- 计算单个资源内存占用 × 最大并发数 → 理论内存上限
- 确认是否存在"理论无上限"场景

## 阶段 8：报告

对每个确认的漏洞：
- 使用 `create_vulnerability_report` 创建报告
- 标注 CWE-400（资源耗尽）/ CWE-770（无配额资源分配）
- 提供攻击路径：外部参数 → 缺失校验 → 资源驻留 → 内存耗尽
- 量化影响：单个资源大小 × 可创建数量上限（如无上限则为 ∞）

## 常见危险模式速查表

| 代码模式 | 漏洞类型 | 检查方法 |
|---------|---------|---------|
| `expiry == UINT_MAX → return` | 永不过期 | 搜索特殊值分支 |
| `max_connections` 仅限活跃连接 | 持久化资源无上限 | 检查是否有独立持久化资源上限 |
| `expiry_default = 0` | 默认不限制 | 检查默认配置值语义 |
| `property_value 直接赋值` | 缺少参数校验 | 检查外部输入到资源参数的数据流 |
| `hash_add 后无 size 检查` | 无配额限制 | 检查索引操作是否有上限判断 |
| `disconnect 后 hash 未 remove` | 索引泄漏 | 检查断开连接时的清理逻辑 |
| `persistent_ 跳过清理链表` | 资源排除 | 检查过期链表添加条件 |
| 队列 `push` 无 `size` 上限检查 | 无界队列增长 | 搜索队列操作，检查容量限制 |
| 缓存 `put` 无淘汰策略 | 缓存无上限 | 搜索缓存操作，检查 LRU/TTL 策略 |
