---
name: buffer_overflow
description: C 语言缓冲区溢出漏洞检测与验证指南（栈溢出/堆溢出/全局溢出）
---

# 缓冲区溢出审计指南

本指南覆盖 C 语言项目中的缓冲区溢出漏洞检测、利用验证和缓解措施检查。

## 阶段 1：栈溢出分析

### 1.1 不安全函数搜索

使用 `search_files` 定位所有潜在的不安全函数调用：

```
search_files(path="/workspace", regex="(gets|strcpy|strcat|sprintf|vsprintf|scanf|sscanf)\s*\(", file_pattern="*.c")
```

搜索时只覆盖源码目录；排除 `build/`、`CMakeFiles/`、`autom4te.cache/`、对象文件和生成代码。危险函数命中仅用于建立候选清单，不能单独作为漏洞证据。

### 1.2 栈缓冲区大小追踪

对每个不安全函数调用，确认目标缓冲区的容量：

- **局部变量数组**：检查声明大小，如 `char buf[256]` → 容量 256 字节
- **固定长度结构体字段**：检查结构体定义中的数组成员大小
- **追踪数据来源**：源数据是否来自外部输入（命令行参数/网络输入/配置文件/标准输入/环境变量）

### 1.3 边界检查评估

- 调用前是否检查了源数据长度？
- `strncpy` 是否正确处理了 null-termination？（`strncpy` 不保证 null-terminate）
- `snprintf` 的 size 参数是否正确？
- `memcpy`/`memmove` 的 size 是否受用户控制？

### 1.4 强制验证顺序

对每个候选按固定顺序验证，不得跳过中间环节：

1. **输入可控性**：数据是否来自网络、文件、命令行、配置、环境变量或 IPC；
2. **容量事实**：目标是栈、堆还是全局缓冲区，容量是多少；
3. **长度事实**：源数据和长度参数的最大值、单位和符号类型；
4. **防护可达性**：上游长度检查、协议限制、截断逻辑和错误分支是否覆盖该调用路径；
5. **越界结论**：证明最坏写入长度大于目标容量，或将其标记为未证实；
6. **复现或反证**：优先使用 ASAN/受控输入；不能运行时，记录完整静态调用链和未验证边界。

报告中必须同时给出调用位置、输入路径、目标容量、最大写入长度和已检查的防护；缺少其中任意一项时，只能报告为候选项。

### 1.4 栈保护检查

search_files 定位编译配置中的保护选项：

```
search_files(path="/workspace", regex="(-fno-stack-protector|-z execstack|no-stack-protector)", file_pattern="Makefile*")
search_files(path="/workspace", regex="(-fno-stack-protector|-z execstack|no-stack-protector)", file_pattern="CMakeLists.txt")
```

确认以下保护是否缺失：
- **Stack Canary**：`-fstack-protector-strong` 是否启用
- **NX/DEP**：`-z execstack` 不应存在
- **PIE**：`-fPIE -pie` 是否启用
- **RELRO**：`-Wl,-z,relro,-z,now` 是否启用
- **Fortify**：`-D_FORTIFY_SOURCE=2` 是否启用

## 阶段 2：堆溢出分析

### 2.1 堆分配搜索

```
search_files(path="/workspace", regex="(malloc|calloc|realloc)\s*\(", file_pattern="*.c")
```

### 2.2 堆溢出检查要点

- **写入越界**：分配的大小是否覆盖实际写入的字节数？
- **偏移计算**：偏移计算是否存在整数溢出？
- **realloc 误用**：realloc 的 size 是否被用户控制？
- **多次释放**：同一指针是否在不同条件下被释放？

## 阶段 3：全局/BSS 溢出分析

- 全局数组作为缓冲区的场景
- 函数指针是否存储在可被溢出的全局缓冲区附近
- GOT 表是否为写入目标（需要先绕过 RELRO）

## 阶段 4：动态验证

### 4.1 编译启用 ASAN

**需要执行 ASAN 编译构建时，使用 `load_skill("build_verification")` 获取完整的编译指南。**

快速参考（CMake ASAN 构建）：
```bash
mkdir -p build-asan && cd build-asan
cmake .. -DCMAKE_C_COMPILER=clang \
    -DCMAKE_C_FLAGS="-O0 -g -fsanitize=address,undefined -fno-omit-frame-pointer" \
    -DCMAKE_EXE_LINKER_FLAGS="-fsanitize=address,undefined" \
    -DWITH_DOCS=OFF -DWITH_TESTS=OFF -DCMAKE_BUILD_TYPE=Debug
make -j$(nproc)
```
运行前必须设置：`export ASAN_OPTIONS=detect_odr_violation=0`

### 4.2 构造触发输入

- **栈溢出**：提供超过缓冲区大小的输入，如 `python3 -c "print('A'*300)" | ./test_app`
- **观察 ASAN 输出**：确认是否触发 `heap-buffer-overflow` 或 `stack-buffer-overflow`
- **记录 PoC**：将触发崩溃的精确输入记录为 PoC

### 4.3 编译运行失败时的替代方案

如果无法编译运行（缺少依赖等），执行详尽的静态分析：
- 追踪完整调用链，从输入到不安全函数
- 确认源数据大小是否大于目标缓冲区
- 记录证据链：代码位置、输入路径、缓冲区大小对比

## 阶段 5：常见误判及纠正（必读）

**在报告缓冲区溢出漏洞之前，必须逐一排除以下误判模式：**

### 误判 1：看到 strcpy 即判溢出，未检查上游防护

❌ 错误示例：
```c
// 局部代码
char buf[64];
strcpy(buf, input);  // ← 立刻判定：缓冲区溢出漏洞！
```

✅ 正确做法：先追溯调用链上游是否已有长度检查。

```c
// 调用者代码（上游）
if (strlen(input) >= 64) {       // ← 上游已检查！
    return ERROR_INVALID_INPUT;
}
process_input(input);  // 进入有 strcpy 的函数

// 函数内部
void process_input(char *input) {
    char buf[64];
    strcpy(buf, input);  // ← 这里到达时 input 长度已被上游确保安全
}
```

**验证方法**：从危险函数调用处向调用链上游逐一追溯，搜索所有边界检查。如果上游有完整且不可绕过的检查 → 误报。

### 误判 2：看到 memcpy 即判溢出，未考虑协议/配置的天然约束

❌ 错误示例：
```c
// 协议解析中
uint16_t data_len = read_u16();
uint8_t buf[1500];
memcpy(buf, packet_data, data_len);  // ← 立刻判定：data_len 可能是 65535，溢出！
```

✅ 正确做法：检查协议的天然约束和上游过滤器。

```c
// 协议解析前
uint16_t data_len = read_u16();
if (data_len > 1500) {            // ← 协议/MTU 约束
    return ERROR_INVALID_LENGTH;
}
// 或：data_len 是 IP 分片重组后的长度，max 为 1500（以太网 MTU）
uint8_t buf[1500];
memcpy(buf, packet_data, data_len);  // ← data_len 已被约束在 [0, 1500]
```

**验证方法**：查找变量值的协议约束/配置上限/类型限制；在最坏情况下计算是否真的超出目标缓冲区。

### 误判 3：strncpy/snprintf 误用但不会导致内存损坏

❌ 错误示例：
```c
char buf[64];
strncpy(buf, src, sizeof(buf));  // ← 判定：未 null-terminate 可能导致信息泄露
```

✅ 正确评估：strncpy 不 null-terminate 确实是代码质量问题，但如果 buf 下一条语句就是 `buf[63] = '\0'`，或者 `sizeof(buf)` 精确且 buf 已初始化为 0，则实际风险极低。

**正确评级**：如果确实存在未 null-terminate 但无法触发越界读 → 标记 MEDIUM（信息泄露风险），不得标记 HIGH。

### 误判 4：缓冲区溢出需要相关漏洞才能触发

❌ 错误示例：
```c
// 需要整数溢出 + 缓冲区溢出的组合
int size = user_size + header_size;  // ← 先整数溢出
char *buf = malloc(size);            // ← 小分配
memcpy(buf, data, user_size);       // ← 缓冲区溢出
```

这种情况下，如果整数溢出本身未被证实（如 user_size 有配置上限），则缓冲区溢出也不是独立漏洞。

### 误判 5：编译阶段已通过 _FORTIFY_SOURCE 保护

❌ 错误示例：对启用了 `-D_FORTIFY_SOURCE=2` 的项目，在目标函数调用处（如 `__strcpy_chk`）仍报告栈溢出。

✅ 正确做法：检查编译选项中的保护措施。如果 FORTIFY_SOURCE=2 已生效，编译器会自动插入边界检查，strcpy 会被替换为 `__strcpy_chk`，运行时检测到溢出会调用 `__chk_fail` 终止程序。这种情况下标记 LOW 或无漏洞（DoS 被缓解为程序终止）。

## 阶段 6：报告

对每个确认的漏洞：
- 使用 `create_vulnerability_report` 创建报告
- 提供 PoC 输入和 ASAN 输出
- 标注 CWE-119（内存损坏）/ CWE-120（缓冲区溢出）/ CWE-121（栈溢出）
- 报告中必须说明：为什么它不是上面 5 种误判中的任何一种
