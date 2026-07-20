---
name: integer_overflow
description: C 语言整数溢出与符号错误漏洞检测指南
---

# 整数溢出审计指南

本指南覆盖 C 语言项目中的整数溢出、符号错误和类型转换截断漏洞。

## 阶段 1：定位算术运算 + 内存分配的关联合

使用 `search_files` 定位包含乘法/加法的内存分配：

```
search_files(path="/workspace", regex="(malloc|calloc|realloc)\s*\(.*(\\*|\\+)\s*\w+", file_pattern="*.c")
search_files(path="/workspace", regex="(malloc|calloc|realloc)\s*\(.*\*", file_pattern="*.c")
```

## 阶段 2：溢出点分析

### 2.1 乘法溢出

```c
// 危险：如果 count 来自用户输入，count * sizeof(struct xxx) 可能溢出
ptr = malloc(count * sizeof(struct config));
```

检查要点：
- `count` 是否来自用户输入？
- `sizeof(struct)` 是否大于 1？
- `count * sizeof` 的结果是否可能在 wrap 后得到小值？

### 2.2 加法溢出

```c
// 危险：offset + len 可能溢出
char *buf = malloc(offset + len);
```

### 2.3 类型转换截断

- `int → short` / `int → char`：高位丢失
- `unsigned int → int`：大于 INT_MAX 的值变为负数

### 2.4 符号混淆

```c
// 危险：neg 为负数时，作为 malloc 的 size_t 参数会变成巨大正数
int neg = get_user_value();
char *buf = malloc(neg);  // neg 被隐式转换为 size_t（无符号）
```

检查要点：
- `malloc`/`memcpy`/`calloc` 的 size 参数是否来自有符号类型？

## 阶段 3：搜索模式

### 3.1 数组索引中的整数运算

```
search_files(path="/workspace", regex="\[.*\+(?!\s*0\b)", file_pattern="*.c")
search_files(path="/workspace", regex="\[.*\*(?!\s*1\b)", file_pattern="*.c")
```

### 3.2 类型转换场景

```
search_files(path="/workspace", regex="\(size_t\)\s*\(int\)", file_pattern="*.c")
search_files(path="/workspace", regex="\(unsigned\s+int\)\s*\(int\)", file_pattern="*.c")
search_files(path="/workspace", regex="\(unsigned\s+long\)\s*\(long\)", file_pattern="*.c")
```

### 3.3 memcpy/calloc 大小计算

```
search_files(path="/workspace", regex="(memcpy|memmove|calloc|realloc)\s*\([^,]+,\s*\w+\s*\*\s*\w+", file_pattern="*.c")
```

## 阶段 4：代码审查清单

对每个潜在的整数溢出点，逐项检查：

1. **值域验证**：用户提供的值是否有合理的上限检查？
2. **类型安全性**：算术运算的类型是否足够大？（`int` vs `size_t` vs `long long`）
3. **使用前检查**：在 `malloc(size)` 之前是否检查了 `size == 0` 或 `size > MAX_LIMIT`？
4. **溢出检查宏**：是否使用了 `__builtin_add_overflow` / `__builtin_mul_overflow` 等编译器内建函数？

## 阶段 5：动态验证

### 5.1 编译启用 UBSan

**需要执行 UBSan 编译构建时，使用 `load_skill("build_verification")` 获取完整的编译指南和 UBSan 输出解读。**

快速参考：
```bash
# 单文件 UBSan 编译
gcc -fsanitize=undefined -g -O1 -o test_app *.c
```

UBSan 可检测：
- 有符号整数溢出：`signed-integer-overflow`
- 负数移位：`shift-out-of-bounds`
- 类型转换截断：`implicit-conversion`

### 5.2 构造触发输入

- 提供极大值触发乘法/加法 wrap
- 提供负数触发符号混淆
- 观察 UBSan 输出和程序行为

### 5.3 验证示例

```
terminal_execute(command="cd /workspace && ./test_app 2147483647")  # INT_MAX
terminal_execute(command="cd /workspace && ./test_app -1")            # 测试负数处理
```

### 5.4 动态验证不可行时的替代方案

- 手动计算溢出边界值
- 追踪算术运算的输入来源和类型
- 确认是否存在 SIZE_MAX 的 wrap-to-0 导致的小分配 + 大写入

## 阶段 6：常见误判及纠正（必读）

**在报告整数溢出漏洞之前，必须逐一排除以下误判模式：**

### 误判 1：协议约束下的「溢出」— 值域已在协议层被约束

❌ 错误示例：
```c
// 协议 TLV 字段解析
uint32_t value = 0;
do {
    value += (byte & 0x7F) * multiplier;  // ← 立刻判定：可能溢出！
    multiplier *= 128;
} while (byte & 0x80);
```

✅ 正确做法：检查协议规范对值域的限制。

**事实**：许多协议使用可变长度编码（如 VLQ、varint），规范通常规定了最大字节数。例如：一个 4 字节 varint 最大编码值 = 127 + 127×128 + 127×16384 + 127×2097152 = **268435455**，约为 2^28，远低于 `uint32_t` 的 2^32 上限。

**验证方法**：查找相关协议的 RFC/规范，计算协议规定的值域上限，确认上限是否远低于类型上限。

### 误判 2：调用链上游已有安全检查

❌ 错误示例：
```c
// 函数内部
*len = (*len) - 2 - slen1;  // ← 判定：slen1 可能是 0xFFFF，导致下溢！
```

✅ 正确做法：追溯调用链上是否有边界检查。

```c
// 但在调用此函数之前：
if (packet->pos + slen > packet->remaining_length) {  // ← 上游已检查！
    return ERROR_MALFORMED_PACKET;
}
// 能到达减法的 slen 值已被限制在 [0, remaining_length - pos]
```

**验证方法**：从漏洞点向调用链上游逐一追溯，寻找所有边界检查。如果上游有完整检查覆盖当前路径 → 误报。

### 误判 3：「有符号转无符号」是设计行为，非漏洞

❌ 错误示例：
```c
int count = get_user_count();
size_t total = count * sizeof(int);  // ← 判定：count 可能为负，转换后变成巨大正数！
```

✅ 正确做法：检查 count 的来源和调用链上的约束。

```c
// 如果调用链上：
int count = get_user_count();
if (count < 0 || count > 1000) {    // ← count 已被约束为 [0, 1000]
    return ERROR_INVALID_ARG;
}
size_t total = count * sizeof(int);  // ← count 安全，不会溢出或变负数
```

**验证方法**：检查有符号变量的来源路径上是否有非负约束或范围检查。

### 误判 4：uint32_t 加法不会溢出到影响安全

❌ 错误示例：
```c
// 在配置解析中
uint32_t total_size = header_size + payload_size;
```

✅ 正确做法：检查溢出后的结果是否被用于安全敏感操作（如内存分配大小）。

```c
// 安全情况：total_size 只是用于日志或统计，不用于分配
uint32_t total_size = header_size + payload_size;
log_stats("total", total_size);  // ← 只用于日志，不用于内存分配或边界判断

// 危险情况：溢出用于分配，导致小分配 + 大写入
uint32_t total_size = header_size + payload_size;
char *buf = malloc(total_size);      // ← 溢出导致小分配
memcpy(buf, data, payload_size);    // ← 堆溢出
```

**验证方法**：确认溢出结果是否流向安全敏感函数（malloc、memcpy、数组索引、边界检查的判断条件）。

### 误判 5：有符号溢出是未定义行为，但不一定可利用

✅ 正确评估：
```c
int diff = a - b;  // 有符号溢出（UB）
```

- 虽然 UB 在理论上"什么都可以发生"，但实际可利用性取决于上下文
- 如果 diff 仅用于比较、非指针计算，影响有限
- 如果 diff 用于数组索引、内存大小计算 → 确实可能被利用

**正确评级**：依据溢出结果的实际流向定级，非所有 UB 都是 HIGH 漏洞。

## 阶段 7：报告

对每个确认的漏洞：
- 使用 `create_vulnerability_report` 创建报告
- 标注 CWE-190（整数溢出）/ CWE-191（整数下溢）/ CWE-681（数值类型转换错误）
- 报告中必须说明：为什么它不是上面 5 种误判中的任何一种