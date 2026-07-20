---
name: memory_safety
description: C 语言内存安全审计指南（UAF/双重释放/内存泄漏/空指针解引用）
---

# 内存安全审计指南

本指南覆盖 C 语言项目中的内存管理安全漏洞，包括 Use-After-Free、双重释放、内存泄漏和空指针解引用。

## 阶段 1：Use-After-Free（UAF）分析

### 1.1 定位所有 free 调用

```
search_files(path="/workspace", regex="free\s*\(", file_pattern="*.c")
```

### 1.2 UAF 检查要点

- **释放后指针置 NULL**：free 后指针是否立即设为 NULL？
- **多路径释放**：同一指针在不同条件分支下释放后，是否在所有路径都置 NULL？
- **realloc 返回值处理**：realloc 的返回值是否正确赋值回原变量？
- **引用计数**：复杂的引用计数管理是否存在缺陷？
- **别名指针**：是否存在指向同一内存的多个指针，其中一个被释放后另一个被使用？

### 1.3 搜索模式

定位 free 后可能的引用使用：

```
search_files(path="/workspace", regex="free\s*\([^)]+\).*\n.*\1", file_pattern="*.c")
```

## 阶段 2：双重释放分析

- 同一指针是否在错误处理路径中被重复释放？
- 复杂清理逻辑中是否存在多次释放？
- 释放函数调用链中是否隐含重复释放？

## 阶段 3：内存泄漏分析

### 3.1 分配未释放路径

- 确认所有 `malloc`/`calloc`/`realloc` 对应的 `free` 路径
- 错误返回路径是否跳过了释放逻辑？
- 循环中持续分配是否伴随释放？

### 3.2 搜索模式

```
search_files(path="/workspace", regex="(malloc|calloc|realloc)\s*\([^)]+\)", file_pattern="*.c")
```

## 阶段 4：空指针解引用分析

- `malloc`/`calloc` 返回值是否被检查？
- `strchr`/`strstr`/`strtok` 等返回 NULL 的函数，返回值是否被检查？
- 函数指针是否为 NULL 时被调用？
- 结构体成员通过指针访问时，指针是否为 NULL？

### 搜索模式

```
search_files(path="/workspace", regex="->\w+", file_pattern="*.c")
```

## 阶段 5：动态验证

### 5.1 使用 ASAN 编译运行

**需要执行 ASAN 编译构建时，使用 `load_skill("build_verification")` 获取完整的编译指南和 ASAN 输出解读。**

快速参考：
```bash
# 单文件快速编译
cd /workspace && gcc -fsanitize=address -g -O1 -o test_app *.c

# 运行并观察输出
./test_app
```

完整构建（含 UBSan）和 ASAN 输出解读请参阅 `build_verification` 指南。

### 5.2 UAF 触发

- 构造特定的操作序列：先触发释放，再触发访问
- 观察 ASAN 输出：`heap-use-after-free`

### 5.3 内存泄漏检测

使用 Valgrind 或 ASAN 的 LSan：

```
terminal_execute(command="cd /workspace && gcc -fsanitize=leak -g -o test_app *.c && ./test_app")
```

### 5.4 动态验证不可行时的替代方案

- 追踪完整的指针生命周期（分配→使用→释放→使用）
- 记录所有可达路径上的 free 调用
- 用代码审查替代编译验证

## 阶段 6：常见误判及纠正（必读）

**在报告内存安全漏洞之前，必须逐一排除以下误判模式：**

### 误判 1：看到 free 后未置 NULL 即判 UAF，但指针作用域即将结束

❌ 错误示例：
```c
void process_packet() {
    char *data = malloc(1024);
    // ... 使用 data ...
    free(data);
    // ← 判定：free 后未置 NULL，UAF 漏洞！
    return;  // 函数返回后 data 超出作用域
}
```

✅ 正确做法：检查 free 后到指针超出作用域之间是否还有其他引用。

```c
void process_packet() {
    char *data = malloc(1024);
    if (data) {
        // ... 使用 data ...
    }
    free(data);
    // data 只在局部函数作用域内，函数返回后不再可访问
    return;  // ← 这里置 NULL 不是必须的
}
```

**验证方法**：确认 free 语句到指针生命周期结束之间，是否存在任何可能的指针访问路径。如果不存在 → 不是 UAF 漏洞，但可以建议置 NULL 作为纵深防御。

### 误判 2：双重释放只在非正常路径上触发

❌ 错误示例：
```c
void cleanup(config_t *cfg) {
    free(cfg->buffer);
    free(cfg->name);
    // 以下错误路径中重复释放
    if (cfg->cleanup_flag) {     // ← 正常路径下此 flag 已设为 0
        free(cfg->buffer);       // ← 判定：双重释放漏洞！
    }
}
```

✅ 正确做法：检查双重释放的路径是否实际可达。

```c
void cleanup(config_t *cfg) {
    free(cfg->buffer);
    cfg->buffer = NULL;          // ← 安全模式：释放后置 NULL
    free(cfg->name);
    cfg->name = NULL;
    // 即使后续有 free(cfg->buffer)，对 NULL 指针的 free 是安全的
}
```

**验证方法**：跟踪 free 被调用的所有执行路径，确认是否在同一指针生命周期内可达。

### 误判 3：把正常的内存增长判为泄漏

❌ 错误示例：
```c
// 服务器主循环
while (running) {
    session_t *s = session_new();     // ← 判定：每次循环分配但未释放，内存泄漏！
    process_session(s);
    // 注意：session_pool 是全局缓存，非泄漏
}
```

✅ 正确做法：区分「内存泄漏」和「内存池/缓存」。

```c
// 正确的内存池模式
session_pool_t *pool = session_pool_new(MAX_SESSIONS);
while (running) {
    session_t *s = session_pool_acquire(pool);  // ← 从池中取
    process_session(s);
    session_pool_release(pool, s);              // ← 归还到池
}
// 应用结束时：session_pool_free(pool);          // ← 统一释放
```

**验证方法**：确认程序生命周期内内存是否无限增长。如果存在上限（池大小限制、配置上限），不是泄漏。

### 误判 4：空指针解引用在调用链上游已被防护

❌ 错误示例：
```c
void do_work(struct config *cfg) {
    // cfg 在调用者中已确保非 NULL
    if (cfg->enabled) {           // ← 判定：cfg 可能为 NULL！
        start_service(cfg);
    }
}
```

✅ 正确做法：检查调用者是否已保证指针非 NULL。

```c
// 调用者代码
void main_loop() {
    struct config *cfg = config_load();
    if (!cfg) {
        log_error("config load failed");
        exit(1);                  // ← 此处 cfg==NULL 已处理
    }
    do_work(cfg);                 // ← cfg 保证非 NULL
}
```

**验证方法**：向上追溯调用链，确认 NULL 检查是否在调用者中已完成。

### 误判 5：realloc 返回 NULL 导致泄漏，但泄漏量有限

```c
// 注意区分
char *tmp = realloc(buf, new_size);
if (!tmp) {
    // buf 仍然有效，但程序通常会在此处退出
    return ERROR_OOM;  // ← 程序继续运行，但 buf 未释放 → 泄漏
}
buf = tmp;
```

这种情况是真正的内存泄漏，但如果 OOM 路径会触发进程终止或泄漏发生在有限次数的循环中，严重度应降级为 LOW。

## 阶段 7：报告

对每个确认的漏洞：
- 使用 `create_vulnerability_report` 创建报告
- 标注 CWE-416（Use-After-Free）/ CWE-415（双重释放）/ CWE-401（内存泄漏）/ CWE-476（空指针解引用）
- 报告中必须说明：为什么它不是上面 5 种误判中的任何一种
