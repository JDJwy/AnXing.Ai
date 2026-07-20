---
name: path_traversal
description: C 语言文件路径处理安全审计指南（路径遍历/TOCTOU/符号链接/Zip Slip/路径规范化差异）
---

# 文件路径处理安全审计指南

本指南覆盖 C 语言项目中路径遍历、TOCTOU 竞态条件、符号链接攻击和压缩解压路径注入。

> **与本目录其他 skill 的分工**：本 skill 专注**路径作为攻击向量的安全问题**。文件描述符泄漏、文件权限配置、共享文件竞争等**文件系统层面的安全缺陷**请使用 `file_operations` skill。

## 核心攻击面

| 操作类型 | 典型函数 | 风险 |
|---------|---------|------|
| 路径构造 | `snprintf`/`sprintf`/`strcat` 拼接路径 | 路径遍历读取/写入任意文件 |
| 文件打开 | `fopen`/`open`/`openat` | 跟随符号链接、../ 目录穿越 |
| 文件属性检查 | `stat`/`access`/`euidaccess` | TOCTOU 竞态条件 |
| 动态库加载 | `dlopen`/`dlsym` | 加载恶意 .so 文件 |
| 压缩解压 | `unzip`/`tar`/`libarchive` 等 | Zip Slip 攻击 |
| 路径规范化 | `realpath`/`readlink`/`basename`/`dirname` | 规范化逻辑缺陷 |

## 阶段 1：定位路径操作入口

### 1.1 搜索文件操作函数

```
search_files(path="/workspace", regex="(fopen|open|creat|openat)\s*\(", file_pattern="*.c")
search_files(path="/workspace", regex="(stat|lstat|fstat|access|euidaccess)\s*\(", file_pattern="*.c")
search_files(path="/workspace", regex="(fread|read|fgets|fwrite|write|fprintf)\s*\(", file_pattern="*.c")
```

### 1.2 定位动态库加载

```
search_files(path="/workspace", regex="(dlopen|dlsym|LoadLibrary)\s*\(", file_pattern="*.c")
```

### 1.3 定位路径构造逻辑

```
search_files(path="/workspace", regex="(snprintf|sprintf|strcat|strncat)\s*\([^)]*path", file_pattern="*.c")
search_files(path="/workspace", regex="(basename|dirname|realpath|readlink)\s*\(", file_pattern="*.c")
```

## 阶段 2：路径遍历分析

### 2.1 输入来源追踪

对每个文件路径参数，追踪其来源：

- **命令行参数**（`argv`）：直接可控
- **配置文件**：文件内容可控则间接可控
- **网络输入**（`recv`/`read` socket）：完全可控
- **环境变量**（`getenv`）：用户可控
- **标准输入**（`scanf`/`fgets`/`gets`）：直接可控

### 2.2 路径遍历漏洞模式

**模式 1：直接拼接外部输入**

```c
// 危险：用户可控输入直接拼接到路径
char path[PATH_MAX];
snprintf(path, sizeof(path), "/var/data/%s", user_filename);
FILE *f = fopen(path, "r");
// ← 如果 user_filename = "../../../etc/shadow"，则读取任意文件
```

检查要点：
- 用户输入是否经过了路径规范化（`realpath`）？
- 是否检查了 `..` 目录穿越字符？
- 是否使用白名单限制允许的目录前缀？

**模式 2：不完整的过滤可被绕过**

```c
// 危险：简单过滤可被绕过
str_replace(filename, "../", "");  // 绕过：....// 、..././ 
// 绕过："..%2f"（URL 编码）、"..\\"（反斜杠）、"..%5c"
// 绕过："..\x00"（NULL 字节截断，截断后的前段是安全路径）
```

**模式 3：符号链接跟随**

```c
// 危险：open 默认跟随符号链接
int fd = open(user_path, O_RDONLY);  // ← 如果 user_path 指向 /etc/passwd 的符号链接
// 应使用：open(user_path, O_RDONLY | O_NOFOLLOW);
```

### 2.3 搜索模式

```
# 定位直接拼接路径的代码
search_files(path="/workspace", regex="(fopen|open)\s*\([^)]*\+(?!\s*0\b)", file_pattern="*.c")
search_files(path="/workspace", regex="snprintf\s*\([^)]*\"%s\"[^)]*path", file_pattern="*.c")

# 定位缺少 O_NOFOLLOW 的 open 调用
search_files(path="/workspace", regex="open\s*\(", file_pattern="*.c")

# 定位 access 后直接 open（TOCTOU 信号）
search_files(path="/workspace", regex="access\s*\([^)]+\)", file_pattern="*.c")

# 定位路径穿越防护（通常是简单过滤）
search_files(path="/workspace", regex="(strstr|str_replace).*\.\.", file_pattern="*.c")
search_files(path="/workspace", regex="realpath\s*\(", file_pattern="*.c")
```

## 阶段 3：TOCTOU 竞态条件

### 3.1 检查→使用模式

```c
// 危险：access 和 open 之间存在竞态窗口
if (access(filename, R_OK) == 0) {
    fd = open(filename, O_RDONLY);  // ← 文件名可能在此之间被替换
}
```

检查要点：
- `access()`/`stat()` 后是否有对应的 `open()`/`fopen()`？
- 是否使用了 `fstat()`（基于 fd）替代 `stat()`（基于路径）？
- 是否在检查文件属性和使用文件之间存在系统调用可控的延迟？

**安全替代**：
```c
// 安全：先打开文件，再用 fstat 基于 fd 检查属性
int fd = open(filename, O_RDONLY | O_NOFOLLOW);
if (fd < 0) return ERROR;
struct stat st;
if (fstat(fd, &st) == 0 && st.st_uid == expected_uid) {
    // 基于 fd 操作是安全的
}
```

## 阶段 4：动态库加载审计

### 4.1 路径可控的 dlopen

```c
// 危险：用户可控的库路径
void *handle = dlopen(user_provided_path, RTLD_LAZY);
// ← 攻击者可加载恶意 .so 文件，执行任意代码
```

检查要点：
- `dlopen` 的路径是否来自外部输入？
- 是否使用了绝对路径还是相对路径？
- 相对路径是否受 `LD_LIBRARY_PATH` 影响？

### 4.2 搜索模式

```
search_files(path="/workspace", regex="dlopen\s*\([^)]*argv", file_pattern="*.c")
search_files(path="/workspace", regex="dlopen\s*\([^)]*getenv", file_pattern="*.c")
search_files(path="/workspace", regex="dlopen\s*\([^)]*recv", file_pattern="*.c")
search_files(path="/workspace", regex="dlopen\s*\([^)]*[^\"][^)]*\)", file_pattern="*.c")
```

## 阶段 5：压缩解压安全（Zip Slip）

### 5.1 Zip Slip 攻击

```c
// 危险：解压时未检查路径是否在目标目录内
char extract_path[PATH_MAX];
snprintf(extract_path, sizeof(extract_path), "%s/%s", dest_dir, entry_name);
// ← 如果 entry_name = "../../../etc/cron.d/backdoor"，则写入任意路径
```

**安全做法**：
```c
char resolved[PATH_MAX];
char target[PATH_MAX];
snprintf(target, sizeof(target), "%s/%s", dest_dir, entry_name);
if (!realpath(target, resolved)) { /* 文件不存在则先规范化目标目录 */ }
// 检查 resolved 是否以 dest_dir 为前缀
if (strncmp(resolved, dest_dir, strlen(dest_dir)) != 0) {
    return ERROR_PATH_TRAVERSAL;
}
```

### 5.2 搜索模式

```
search_files(path="/workspace", regex="(unzip|tar|gzip|bzip2|xz|7z|minizip|libarchive)\s*", file_pattern="*.c")
search_files(path="/workspace", regex="(extract_entry|extract_file|archive_read|uncompress)\s*\(", file_pattern="*.c")
```

## 阶段 6：动态验证

### 6.1 构造路径遍历 payload

```
terminal_execute(command="cd /workspace && ./test_app --file '../../../etc/passwd'")
terminal_execute(command="cd /workspace && ./test_app --file '....//....//etc/passwd'")
terminal_execute(command="cd /workspace && ./test_app --file '..%2f..%2fetc%2fpasswd'")
```

### 6.2 符号链接攻击验证

```
terminal_execute(command="ln -sf /etc/passwd /tmp/symlink_test && ./test_app --file '/tmp/symlink_test'")
```

### 6.3 TOCTOU 验证

使用竞态脚本在 access 和 open 之间替换文件：

```
terminal_execute(command="cd /workspace && python3 -c \"
import subprocess, threading, time, os
def race():
    while True:
        try: os.unlink('/tmp/target'); os.symlink('/etc/passwd', '/tmp/target')
        except: pass
threading.Thread(target=race, daemon=True).start()
for i in range(100): subprocess.run(['./test_app', '--file', '/tmp/target'])
\"")
```

### 6.4 动态验证不可行时的替代方案

- 手动追踪从外部输入到文件操作函数的完整路径
- 确认路径构造逻辑中的过滤是否可被绕过
- 标记所有 `access()`+`open()` 配对为潜在 TOCTOU 漏洞
- 检查 `O_NOFOLLOW` 的使用情况

## 阶段 7：报告

对每个确认的漏洞：
- 使用 `create_vulnerability_report` 创建报告
- 标注 CWE-22（路径遍历）/ CWE-367（TOCTOU）/ CWE-59（符号链接）/ CWE-114（动态库加载）
- 提供触发路径和 payload
