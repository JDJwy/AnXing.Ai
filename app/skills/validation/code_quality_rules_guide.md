---
name: code_quality_rules
description: Code quality checklist derived from DeepAudit system rule set
---


# Code Quality Source Audit Rules

These rules target maintainability, readability, and defect-prone patterns that reduce auditability and increase security risk over time.

Usage mode:
- Use as a focused checklist for a dedicated subagent.
- Report only issues with concrete code evidence.

## CQ001 函数过长
- Category: maintainability
- Severity: medium
- Description: 函数超过50行，建议拆分

### Detection Checklist
- 检查函数是否过长（超过50行）
- 是否应该拆分为更小的函数

### Fix Guidance
- 将大函数拆分为多个小函数
- 每个函数只做一件事

## CQ002 重复代码
- Category: maintainability
- Severity: medium
- Description: 检测重复的代码块

### Detection Checklist
- 检查是否存在重复的代码块
- 可以提取为公共函数或类

### Fix Guidance
- 提取重复代码为公共函数
- 类或模块

## CQ003 嵌套过深
- Category: maintainability
- Severity: low
- Description: 代码嵌套层级超过4层

### Detection Checklist
- 检查代码嵌套是否过深（超过4层）
- 影响可读性

### Fix Guidance
- 使用早返回
- 提取函数等方式减少嵌套

## CQ004 魔法数字
- Category: style
- Severity: low
- Description: 代码中使用未命名的常量

### Detection Checklist
- 检查是否存在魔法数字或魔法字符串
- 应该定义为常量

### Fix Guidance
- 将魔法数字定义为有意义的常量

## CQ005 缺少错误处理
- Category: bug
- Severity: high
- Description: 缺少异常捕获或错误处理

### Detection Checklist
- 检查是否缺少必要的错误处理
- 可能导致程序崩溃

### Fix Guidance
- 添加适当的try-catch或错误检查

## CQ006 未使用的变量
- Category: style
- Severity: low
- Description: 声明但未使用的变量

### Detection Checklist
- 检查是否存在声明但未使用的变量

### Fix Guidance
- 删除未使用的变量或使用它们

## CQ007 命名不规范
- Category: style
- Severity: low
- Description: 变量、函数、类命名不符合规范

### Detection Checklist
- 检查命名是否符合语言规范和最佳实践

### Fix Guidance
- 使用有意义的
- 符合规范的命名

## CQ008 注释缺失
- Category: maintainability
- Severity: low
- Description: 复杂逻辑缺少必要注释

### Detection Checklist
- 检查复杂逻辑是否缺少必要的注释说明

### Fix Guidance
- 为复杂逻辑添加清晰的注释

## PERF001 N+1查询
- Category: performance
- Severity: high
- Description: 检测数据库N+1查询问题

### Detection Checklist
- 检查是否存在N+1查询问题
- 在循环中执行数据库查询

### Fix Guidance
- 使用JOIN查询或批量查询替代循环查询

## PERF002 内存泄漏
- Category: performance
- Severity: critical
- Description: 检测潜在的内存泄漏

### Detection Checklist
- 检查是否存在内存泄漏：未关闭的资源
- 循环引用
- 大对象未释放

### Fix Guidance
- 使用try-finally或with语句确保资源释放

## PERF003 低效算法
- Category: performance
- Severity: medium
- Description: 检测时间复杂度过高的算法

### Detection Checklist
- 检查是否存在低效算法
- 如O(n²)可优化为O(n)或O(nlogn)

### Fix Guidance
- 使用更高效的算法或数据结构

## PERF004 不必要的对象创建
- Category: performance
- Severity: medium
- Description: 在循环中创建不必要的对象

### Detection Checklist
- 检查是否在循环中创建不必要的对象
- 应该移到循环外

### Fix Guidance
- 将对象创建移到循环外部
- 或使用对象池

## PERF005 同步阻塞
- Category: performance
- Severity: medium
- Description: 检测同步阻塞操作

### Detection Checklist
- 检查是否存在同步阻塞操作
- 应该使用异步方式

### Fix Guidance
- 使用异步I/O或多线程处理

## Reporting Notes
- Prioritize high/critical first.
- Avoid duplicate findings across related rules.
