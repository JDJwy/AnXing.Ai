---
name: format_string
description: C 语言格式化字符串漏洞检测与利用验证指南
---

# 格式化字符串审计指南

本指南覆盖 C 语言项目中的格式化字符串漏洞检测、利用方法和缓解措施检查。

## 阶段 1：定位所有格式化函数调用

### 1.1 printf 族函数搜索

```
search_files(path="/workspace", regex="(printf|fprintf|sprintf|snprintf|dprintf|vdprintf|vprintf|vfprintf|vsprintf|vsnprintf)\s*\(", file_pattern="*.c")
```

### 1.2 日志系统中的格式化函数

格式化字符串漏洞不仅限于 `printf` 族。日志系统同样危险：

```
search_files(path="/workspace", regex="(syslog|vsyslog|__syslog_chk)\s*\(", file_pattern="*.c")
search_files(path="/workspace", regex="(log_debug|log_info|log_warn|log_error|log_fatal)\s*\([^)]*\"", file_pattern="*.c")
search_files(path="/workspace", regex="(LOGD?|LOG_INFO|LOG_DEBUG|LOG_WARN|LOG_ERROR|LOG_FATAL)\s*\([^)]*%s", file_pattern="*.c")
```

### 1.3 自定义格式化包装器

```
search_files(path="/workspace", regex="(va_list|va_start|va_arg|va_end|va_copy)\s*\(", file_pattern="*.c")
search_files(path="/workspace", regex="void\s+\w+\([^)]*\.\.\.\s*\)", file_pattern="*.c")
```

自定义包装器会将格式字符串传播到深层调用，搜索变参函数可发现隐藏的格式字符串路径。

## 阶段 2：格式参数来源分析

### 2.1 格式参数可控性判断

对每个格式化函数调用，确认第一个参数（格式字符串）是否：

- 硬编码字符串字面量 — **安全**
- 来自变量，该变量来源于：
  - `getenv` 环境变量读取 — **危险**
  - `argv` 命令行参数 — **危险**
  - `recv`/`read` 网络输入 — **危险**
  - `fgets`/`scanf` 标准输入 — **危险**
  - 配置文件内容 — **危险**
  - 内部常量 — **安全**

### 2.2 用户可控格式参数的确认

```
# 格式参数不是字符串字面量（可疑）
search_files(path="/workspace", regex="printf\s*\(\s*(?!\")", file_pattern="*.c")

# 格式参数来自变量
search_files(path="/workspace", regex="printf\s*\(\s*\w+\s*[,)]", file_pattern="*.c")
search_files(path="/workspace", regex="fprintf\s*\([^,]+,\s*\w+\s*[,)]", file_pattern="*.c")

# syslog 的第一个参数（格式字符串）来自变量
search_files(path="/workspace", regex="syslog\s*\([^,]+,\s*(?!\")", file_pattern="*.c")
```

## 阶段 3：利用可能性评估

### 3.1 信息泄露（%x / %p / %s）

- `%x` / `%p` 可泄露栈内存内容 — 绕过 ASLR 的前提
- `%s` 可读取任意地址内存 — 需要栈上有可控地址
- 信息泄露严重度取决于泄露内容（返回地址 > 堆地址 > 栈地址 > 数据）

### 3.2 任意写入（%n）

- `%n` 写入已输出字符数到目标地址 — 需要栈上有可控地址
- GOT 表写入 — 需要绕过 RELRO（Full RELRO 不可写 GOT）
- `%hn` 分两次写入更可控，是更实际的利用方式

### 3.3 利用前提条件

- 格式参数必须在栈上（通常通过可变参数传递）
- 攻击者必须能多次调用格式化函数（单次难以精确利用）
- 64 位环境下利用更困难（前 6 个参数通过寄存器传递，非栈）

### 3.4 特殊场景：日志中的格式字符串

```c
// 危险：用户输入直接作为 syslog 格式参数
syslog(LOG_INFO, user_input);  // ← 如果 user_input = "%n%n%n%n" → 可能崩溃
// 安全：使用固定格式字符串
syslog(LOG_INFO, "%s", user_input);
```

## 阶段 4：缓解措施检查

### 4.1 搜索编译选项中的保护措施

```
search_files(path="/workspace", regex="(-Wformat|Wformat-security|Wno-format)", file_pattern="Makefile*")
search_files(path="/workspace", regex="(-Wformat|Wformat-security|Wno-format)", file_pattern="CMakeLists.txt")
search_files(path="/workspace", regex="(-Wl,-z,relro|-Wl,-z,now|FORTIFY_SOURCE)", file_pattern="Makefile*")
search_files(path="/workspace", regex="(-Wl,-z,relro|-Wl,-z,now|FORTIFY_SOURCE)", file_pattern="CMakeLists.txt")
```

### 4.2 检查保护状态

| 保护机制 | 编译选项 | 防御效果 |
|---------|---------|---------|
| 编译时警告 | `-Wformat -Wformat-security` | 阻止 `printf(user_input)` 编译通过 |
| 禁用格式警告 | `-Wno-format-security` | **危险信号** — 故意关闭保护 |
| FORTIFY_SOURCE | `-D_FORTIFY_SOURCE=2` | 运行时检查 %n 在只读内存中的使用 |
| Full RELRO | `-Wl,-z,relro,-z,now` | GOT 不可写，无法通过 %n 覆写 GOT |
| Partial RELRO | `-Wl,-z,relro`（无 `now`）| GOT 可写，%n 覆写可行 |
| ASLR + PIE | `-fPIE -pie` | 地址随机化，增加利用难度 |

**特别注意**：如果 Makefile 或 CMakeLists.txt 中存在 `-Wno-format-security`，说明开发者已知格式字符串问题但选择禁用警告 — 这是高危信号。

## 阶段 5：动态验证

### 5.1 编译运行

**需要执行编译构建和调试时，使用 `load_skill("build_verification")` 获取完整的编译指南。**

快速参考：
```bash
# 基础编译（无 FORTIFY 保护，便于验证漏洞）
gcc -g -o test_app *.c

# 带 FORTIFY_SOURCE 保护检查（验证保护是否生效）
gcc -D_FORTIFY_SOURCE=2 -O2 -g -o test_app *.c
```

### 5.2 信息泄露验证

```
terminal_execute(command="echo '%p.%p.%p.%p.%p.%p.%p.%p' | ./test_app")
terminal_execute(command="echo '%x.%x.%x.%x.%x.%x.%x.%x' | ./test_app")
terminal_execute(command="echo '%08x.'%08x.'%08x.'%08x.'%08x.'%08x.'%08x.'%08x | ./test_app")
```

- 观察输出的 hex 值，确认能否泄露栈内容
- 如果输出包含有效内存地址 → 信息泄露成功

### 5.3 %n 写入尝试

```
terminal_execute(command="python3 -c \"import struct, sys; sys.stdout.buffer.write(b'AAAA' + struct.pack('<I', 0x41414141) + b'%x.'*10 + b'%n')\" | ./test_app")
```

观察是否触发 SIGSEGV（写入到 0x41414141）。

### 5.4 动态验证不可行时的替代方案

- 追踪格式参数的数据来源
- 确认格式参数是否硬编码常量
- 记录证据链：格式参数来源 → 可控输入 → printf 调用
- 检查 `-Wno-format-security` 是否出现在编译选项中

## 阶段 6：报告

对每个确认的漏洞：
- 使用 `create_vulnerability_report` 创建报告
- 标注 CWE-134（格式字符串漏洞）
- 提供验证输入和输出证据