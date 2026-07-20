---
description: AFL 模糊测试指南
---

# AFL 模糊测试指南

## 概述

AFL（American Fuzzy Lop）是一款强大的模糊测试工具，通过编译时插桩或 QEMU 模式自动生成测试输入，触发目标程序的执行路径覆盖，从而发现潜在的崩溃和安全漏洞。

## 源码 Fuzz 流程

### 1. 环境准备

```bash
# AFL 工具集已预装
afl-gcc --version
afl-fuzz --version
```

### 2. 编译插桩

```bash
# 使用 afl-gcc 编译 C 程序
afl-gcc -o <output> <source.c> -g -O0

# 使用 afl-clang-fast 编译
afl-clang-fast -o <output> <source.c> -g -O0
```

### 3. 编写 Harness

典型的 fuzz harness 模板：

```c
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(int argc, char **argv) {
    FILE *f = fopen(argv[1], "rb");
    if (!f) return 1;
    fseek(f, 0, SEEK_END);
    long size = ftell(f);
    rewind(f);
    unsigned char *data = malloc(size);
    fread(data, 1, size, f);
    fclose(f);
    
    // 调用目标函数
    target_function(data, size);
    
    free(data);
    return 0;
}
```

### 4. 种子准备

```bash
# 创建种子目录
mkdir -p seeds
# 准备初始输入（简单有效输入）
echo "test" > seeds/seed1.txt
# 更复杂的种子需要根据目标输入格式准备
```

### 5. 启动 Fuzz

```bash
# 启动 AFL
afl-fuzz -i seeds -o afl_output -m 500 -t 1000 -- ./target @@
```

## 二进制 Fuzz 流程（QEMU 模式）

```bash
# 使用 QEMU 模式
afl-fuzz -Q -i seeds -o afl_output -m 500 -t 2000 -- ./target_binary @@
```

## 崩溃分析

### 查看崩溃

```bash
# 列出发现的崩溃
ls afl_output/crashes/
# 复现崩溃
./target < afl_output/crashes/id:*
```

### 分类漏洞

分析崩溃类型：
- **SIGSEGV**：可能为缓冲区溢出或空指针解引用
- **SIGABRT**：可能为断言失败或检测到内部错误
- **SIGFPE**：算术运算错误（如除以零）

### 使用 GDB 分析

```bash
# GDB 调试
gdb -batch -ex "run < crash_file" -ex "bt" ./target 2>&1
# 使用 Valgrind
valgrind ./target < crash_file
```

## 性能优化

- 使用 `-x` 指定字典文件，提高路径覆盖率
- 使用并行 fuzz：`afl-fuzz -i seeds -o afl_output -M main` 和多个 `-S slave`
- 使用 `afl-cmin` 最小化种子集
- 使用 `afl-tmin` 最小化崩溃输入