---
name: file_operations
description: C 语言文件操作安全审计指南（文件权限/文件描述符泄漏/共享文件竞争/信号安全写入/文件元数据）
---

# 文件操作安全审计指南

本指南覆盖 C 语言项目中的文件系统层面安全漏洞，包括文件权限、文件描述符管理、文件锁竞争和信号安全。

> **与本目录其他 skill 的分工**：本 skill 专注**文件系统层面的安全缺陷**。路径遍历、TOCTOU、符号链接攻击、Zip Slip 等**路径作为攻击向量**的问题请使用 `path_traversal` skill。

## 核心攻击面

| 漏洞类型 | 典型场景 | 影响 |
|---------|---------|------|
| 文件权限过宽 | 创建的文件权限为 0777 | 信息泄露/越权访问 |
| 临时文件不安全 | 使用 `tmpnam()`/`mktemp()` | 符号链接劫持（TOCTOU） |
| 文件描述符泄漏 | 未关闭 fd 的子进程继承 | 资源耗尽/越权访问 |
| 共享文件竞争 | 多进程写同一文件 | 数据损坏/特权提升 |
| 文件锁定缺失 | 无 `flock()`/`fcntl()` 保护 | 竞态条件/数据不一致 |
| 文件描述符耗尽 | 不关闭 fd 的循环 | 资源耗尽/进程崩溃 |
| 信号中断不安全 | 写入时被信号打断 | 部分写入/数据损坏 |
| 文件元数据泄露 | 权限/属主/ACL 信息错误 | 信息收集/提权辅助 |

## 阶段 1：文件权限与创建安全

### 1.1 搜索文件创建函数

```
search_files(path="/workspace", regex="(open|creat|mkstemp|mkdtemp)\s*\([^)]*(O_CREAT|O_WRONLY)", file_pattern="*.c")
search_files(path="/workspace", regex="fopen\s*\([^)]*\"w\"", file_pattern="*.c")
search_files(path="/workspace", regex="fopen\s*\([^)]*\"a\"", file_pattern="*.c")
search_files(path="/workspace", regex="mkdir\s*\([^)]*07", file_pattern="*.c")
```

### 1.2 文件权限检查

**危险模式 1：显式设置过宽权限**

```c
// 危险：任何人都可读写
int fd = open(path, O_CREAT | O_WRONLY, 0777);
// 应使用：open(path, O_CREAT | O_WRONLY, 0640);
```

**危险模式 2：依赖 umask 但不验证**

```c
// 危险：umask(0) 会导致文件世界可读写
umask(0);  // ← 攻击者可以设置宽松的 umask
int fd = open(path, O_CREAT | O_WRONLY, 0666);
// 实际权限 = 0666 & ~umask = 0666（如果 umask 为 0）
```

**危险模式 3：创建后未显式设置权限**

```c
// 危险：依赖创建时的权限，但之后未验证
int fd = creat(path, 0666);
// 安全做法：创建后使用 fchmod(fd, 0640) 显式收紧权限
```

### 1.3 日志/配置文件的权限检查

```c
// 危险：日志文件权限过宽可能泄露敏感信息
FILE *log = fopen("/var/log/myapp.log", "a");
// ← 默认权限受 umask 影响，可能是 0666 → 任何用户可读
```

搜索模式：
```
search_files(path="/workspace", regex="fopen\s*\([^)]*\"/var/log", file_pattern="*.c")
search_files(path="/workspace", regex="fopen\s*\([^)]*\"/etc/", file_pattern="*.c")
```

## 阶段 2：临时文件安全

### 2.1 不安全的临时文件函数

**危险模式 1：使用 tmpnam/tempnam（TOCTOU 竞态）**

```c
// 危险：tmpnam 返回的路径可被预测
char tmp[L_tmpnam];
tmpnam(tmp);  // ← 攻击者可在该路径创建符号链接
FILE *f = fopen(tmp, "w");  // ← 跟随了攻击者的符号链接
```

**危险模式 2：使用 mktemp（仅创建路径，不创建文件）**

```c
// 危险：mktemp 存在竞态窗口
char template[] = "/tmp/myapp_XXXXXX";
mktemp(template);  // ← 仅生成路径名，不创建文件
// ← 攻击者在此时创建符号链接
int fd = open(template, O_CREAT | O_WRONLY);  // ← 跟随了符号链接
```

**安全替代**：
```c
// 安全：mkstemp 原子性地创建文件（不可预测）
char template[] = "/tmp/myapp_XXXXXX";
int fd = mkstemp(template);  // ← 原子创建 + 返回 fd，攻击者无法劫持
// 安全：mkostemp 带额外选项
int fd = mkostemp(template, O_CLOEXEC);
```

### 2.2 搜索模式

```
search_files(path="/workspace", regex="(tmpnam|tempnam|tmpfile|mktemp|mkstemp|mkdtemp)\s*\(", file_pattern="*.c")
search_files(path="/workspace", regex="tmpnam\s*\(", file_pattern="*.c")
search_files(path="/workspace", regex="mktemp\s*\(", file_pattern="*.c")
```

## 阶段 3：文件描述符泄漏

### 3.1 子进程继承 fd

```c
// 危险：子进程继承了不必要的 fd
int fd = open("secret.key", O_RDONLY);
pid_t pid = fork();
if (pid == 0) {
    // 子进程可以访问 secret.key 的 fd
    execl("/bin/untrusted_program", "untrusted_program", NULL);
    // ← untrusted_program 可以通过 /proc/self/fd/<n> 读取 secret.key
}
```

**安全替代**：
```c
// 安全：使用 O_CLOEXEC 防止子进程继承
int fd = open("secret.key", O_RDONLY | O_CLOEXEC);
// 或创建后设置
fcntl(fd, F_SETFD, FD_CLOEXEC);
```

### 3.2 未关闭的 fd 泄漏

每个 `open()`/`fopen()` 调用都需要对应 `close()`/`fclose()`。重点检查：

- 错误处理路径中是否遗漏了 `close()`？
- 循环中是否持续打开文件但未关闭？
- `dup()`/`dup2()` 创建的 fd 是否也被关闭？

搜索模式：
```
search_files(path="/workspace", regex="O_CLOEXEC", file_pattern="*.c")
search_files(path="/workspace", regex="FD_CLOEXEC", file_pattern="*.c")
search_files(path="/workspace", regex="fork\s*\(", file_pattern="*.c")
```

## 阶段 4：共享文件竞争

### 4.1 多进程无锁写入同一文件

```c
// 危险：多进程无锁写入同一文件
FILE *log = fopen("/var/log/myapp.log", "a");
fprintf(log, "event: %s\n", event);  // ← 多进程同时写入会交错
fclose(log);                          // ← fclose 不提供任何同步机制
```

**安全替代**：
```c
// 安全：使用文件锁
int fd = open("/var/log/myapp.log", O_WRONLY | O_APPEND | O_CREAT, 0644);
struct flock fl = { .l_type = F_WRLCK, .l_whence = SEEK_SET, .l_start = 0, .l_len = 0 };
fcntl(fd, F_SETLKW, &fl);  // 阻塞等待排他锁
write(fd, buffer, len);
fl.l_type = F_UNLCK;
fcntl(fd, F_SETLK, &fl);   // 释放锁
close(fd);
```

### 4.2 搜索模式

```
search_files(path="/workspace", regex="(flock|fcntl|lockf|LockFileEx)\s*\(", file_pattern="*.c")
search_files(path="/workspace", regex="(flock|fcntl)\s*\([^)]*LOCK_EX", file_pattern="*.c")
```

检查要点：
- 共享写入文件的代码是否有锁保护？
- 锁的粒度是否合适？（进程级 vs 线程级）
- 是否在所有错误路径上都释放了锁？

## 阶段 5：信号安全写入

### 5.1 信号中断导致部分写入

```c
// 危险：信号可能中断 write 调用
write(fd, buffer, 10000);  // ← 信号 SIGINT/SIGTERM 可能中断
// 实际写入可能少于 10000 字节，且不保证原子性
```

**安全替代**：
```c
// 安全：循环确保完整写入
ssize_t remaining = 10000;
char *p = buffer;
while (remaining > 0) {
    ssize_t n = write(fd, p, remaining);
    if (n < 0) {
        if (errno == EINTR) continue;  // 信号中断，重试
        return ERROR;                   // 真正的 IO 错误
    }
    remaining -= n;
    p += n;
}
```

### 5.2 搜索模式

```
search_files(path="/workspace", regex="(signal|sigaction)\s*\(", file_pattern="*.c")
search_files(path="/workspace", regex="errno\s*==\s*EINTR", file_pattern="*.c")
```

## 阶段 6：文件元数据安全

### 6.1 安全意识检查

```
search_files(path="/workspace", regex="(chown|fchown|lchown)\s*\(", file_pattern="*.c")
search_files(path="/workspace", regex="(chmod|fchmod)\s*\(", file_pattern="*.c")
search_files(path="/workspace", regex="(setfacl|getfacl|acl_)\s*\(", file_pattern="*.c")
```

检查要点：
- 创建的文件是否设置了正确的属主？
- 日志文件是否仅限 root 或特定用户读取？
- 配置文件是否包含敏感信息且权限过宽？
- `chown` 操作是否检查了返回值？（可能因 capabilities 限制而静默失败）

### 6.2 文件系统遍历安全

```
search_files(path="/workspace", regex="(nftw|ftw|scandir|glob)\s*\(", file_pattern="*.c")
search_files(path="/workspace", regex="(opendir|readdir)\s*\(", file_pattern="*.c")
```

## 阶段 7：动态验证

### 7.1 文件权限检查

```
terminal_execute(command="cd /workspace && find . -type f -perm -004 -exec ls -la {} \;")
terminal_execute(command="cd /workspace && stat -c '%a %n' /var/log/myapp.log 2>/dev/null")
```

### 7.2 临时文件劫持测试

```
terminal_execute(command="cd /workspace && python3 -c \"
import os
os.symlink('/etc/passwd', '/tmp/mypredicted_log')
# 如果程序打开 /tmp/mypredicted_log 进行写操作，/etc/passwd 会被覆盖
\"")
```

### 7.3 文件描述符泄漏检测

```
terminal_execute(command="ls -la /proc/$(pgrep myapp)/fd/ 2>/dev/null | wc -l")
```

如果数量异常大（如 >>100），可能存在 fd 泄漏。

### 7.4 动态验证不可行时的替代方案

- 追踪每个 `open()`/`fopen()` 调用，确认对应的 `close()`/`fclose()` 和锁释放
- 检查错误处理路径中是否遗漏了文件关闭
- 确认临时文件是否使用 `mkstemp()` 而非 `tmpnam()`/`mktemp()`
- 检查 `fork()` 调用前后是否有 `O_CLOEXEC` 设置

## 阶段 8：报告

对每个确认的漏洞：
- 使用 `create_vulnerability_report` 创建报告
- 标注 CWE-377（不安全临时文件）/ CWE-403（文件描述符泄漏）/ CWE-362（共享文件竞争）/ CWE-732（权限配置错误）
- 提供受影响的函数调用链和 exploit 步骤
