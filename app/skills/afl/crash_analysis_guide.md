---
description: AFL 崩溃分析指南
---

# AFL 崩溃分析指南

## 崩溃分类

AFL 报告的崩溃信号及其含义：

| 信号 | 含义 | 常见原因 |
|------|------|----------|
| SIGSEGV (11) | 段错误 | 缓冲区溢出、空指针解引用、释放后使用 |
| SIGABRT (6) | 进程中止 | 断言失败、检测到内部错误 |
| SIGFPE (8) | 浮点异常 | 除以零、算术溢出 |
| SIGBUS (10) | 总线错误 | 未对齐内存访问 |
| SIGILL (4) | 非法指令 | 代码损坏或不兼容 |

## 崩溃分析方法

### 1. 使用 AFL 工具分析

```bash
# 查看崩溃详情
afl-analyze -i crash_file -o analysis_dir -- ./target @@

# 最小化崩溃输入
afl-tmin -i crash_file -o minimized_crash -- ./target @@
```

### 2. GDB 深度分析

```bash
# 运行 GDB 定位崩溃位置
gdb -batch \
  -ex "run < crash_file" \
  -ex "bt" \
  -ex "info registers" \
  -ex "x/20x \$rsp" \
  ./target 2>&1
```

### 3. 使用 AddressSanitizer

```bash
# 重新编译带 ASAN
afl-clang-fast -o target_asan <source.c> -g -fsanitize=address

# 运行崩溃
./target_asan < crash_file
```

## 漏洞分类标准

### 缓冲区溢出（高危）

- **特征**：有意义的偏移访问（如访问或修改返回地址）
- **验证**：检查崩溃地址是否在栈/堆缓冲区范围外
- **影响**：可能导致代码执行

### 空指针解引用（中危）

- **特征**：访问地址为 0x0 或很小的地址
- **验证**：检查是否因无效输入触发，是否可被攻击者利用
- **影响**：通常导致拒绝服务

### 释放后使用（高危）

- **特征**：访问已释放的内存区域
- **验证**：跟踪指针生命周期，确认 double-free 或 use-after-free
- **影响**：可能导致代码执行

## 报告模板

每个漏洞报告应包含：
1. 崩溃类型和触发方式
2. 导致崩溃的输入文件
3. 崩溃地址和调用栈
4. 漏洞分类和影响评估
5. 修复建议