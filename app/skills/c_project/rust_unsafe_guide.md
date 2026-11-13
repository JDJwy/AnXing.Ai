---
name: rust_unsafe
description: Rust unsafe/裸指针内存安全审计指南（越界读写、UAF、FFI 边界与 CWE-125 判定）
---

# Rust unsafe 内存安全审计指南

本指南用于审计 Rust 项目中绕过借用检查的 `unsafe` 代码、裸指针运算、FFI 边界与不安全切片构造。Rust 安全子集的内存安全由编译器保证，不属于本指南的漏洞范围。

## 适用目标

- 文件扩展名 `*.rs`，或项目根存在 `Cargo.toml` / `Cargo.lock`。
- 重点位置：`unsafe { ... }` 块、`extern "C"`、`#[no_mangle]`、`from_raw_parts`、`transmute`、`set_len`、`as_ptr` / `as_mut_ptr`、`get_unchecked`。

## 检测通道

优先用 `search_files` 对 `*.rs` 做确定性搜索；每个正则单独调用一次：

```
search_files(path="/workspace", regex="(unsafe\s*\{|from_raw_parts|transmute|as_ptr|as_mut_ptr|set_len|get_unchecked)", file_pattern="*.rs")
search_files(path="/workspace", regex="(\.add\(|\.offset\(|\.sub\(|wrapping_add|wrapping_sub)", file_pattern="*.rs")
search_files(path="/workspace", regex="(extern\s+\"C\"|#\[no_mangle\]|Command::new)", file_pattern="*.rs")
```

再使用 `str_replace_editor view` 阅读 `unsafe` 块前后的边界检查、生命周期与所有权注释。

## 判定规则

### 1. 裸指针越界读取（CWE-125）

- 模式：外部可控的长度或索引进入 `unsafe` 的 `ptr.add(len)`、`ptr.offset(len)`、`from_raw_parts(ptr, len)` 或 `get_unchecked(index)`，且没有 `len <= allocation_size` 的校验。
- `len - 1`、`len + 1`、`index - 1` 在边界值（如 `len = 0`）下会发生整数下溢/上溢，是常见触发路径。
- 只有一次解引用读取、没有写入时，主分类必须是 **CWE-125 越界读取**；不要报成 CWE-787（越界写入）或 CWE-120（经典缓冲区溢出）。
- `ptr` 可能为空或悬空是加重条件，但不能用 CWE-476（空指针解引用）替代主分类；可在 `technical_analysis` 中作为触发条件说明。

### 2. 裸指针越界写入（CWE-787）

- 存在 `*ptr.add(offset) = value`、`ptr::write`、`copy_nonoverlapping` 且目标容量未校验时，按 CWE-787 报告，并在影响中说明可写内存破坏。

### 3. 释放后使用 / 双重释放（CWE-416）

- `Box::from_raw`、`Vec::from_raw_parts`、`drop` 后继续使用裸指针；`set_len` 放大长度后读取未初始化内存（CWE-457）也应单独判定。

### 4. 安全子集误报

- 没有 `unsafe`、没有 FFI、只用安全切片索引或 `get` 的 Rust 代码，越界会 panic 或被编译器拒绝，不是缓冲区溢出，不得报告。
- `unwrap()` / `expect()` 在外层输入上的 panic 只能作为低危 DoS 候选，不能套用内存破坏评分。

## CWE 与 CVSS 基线

| 场景 | CWE | 默认评分 |
|------|-----|---------|
| 外部输入导致的越界读取 | CWE-125 | `finding_class="memory_read"`，7.5 High（AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N） |
| 越界写入 | CWE-787 | 按实际指标评分（通常 I:H，建议 8.8–9.8） |
| 释放后使用 | CWE-416 | 按实际指标评分 |
| 仅本地调用链、无外部输入 | CWE-125 | 显式 `finding_class="exploit"`，AV:L，按实际指标（通常 6.2 Medium） |

`finding_class` 省略时，CWE-125 会自动按 `memory_read` 套用 7.5 基线；若证据表明只能本地触发或影响更低，显式传 `finding_class="exploit"` 并在 `technical_analysis` 说明理由。

## 报告要求

- `cwe`：越界读取 `CWE-125`；越界写入 `CWE-787`；UAF `CWE-416`。
- `code_locations`：至少包含 `unsafe` 块与长度来源两处 `file` / `start_line` / `end_line`；snippet 逐字复制。
- `poc_script_code`：提供最小 Rust 复现片段；能编译时给出 `rustc` 命令，不能编译时给出静态证据命令并标注限制。
- `validation`：无动态验证时 `methods=["static_analysis"]`，不得声称已执行未执行的 PoC。
- 去重：同一 CWE 只报告一次；多个 unsafe 位置合并到同一报告的 `code_locations`。

## 最小复现示例

```rust
fn dangerous(ptr: *const u8, len: usize) -> u8 {
    unsafe { *(ptr.add(len - 1)) }
}

fn main() {
    let data = vec![1u8, 2, 3];
    let len = data.len() + 8; // 外部可控长度未校验
    let _ = dangerous(data.as_ptr(), len); // 越界读取
}
```

编译验证（镜像未预装 Rust 时先安装，安装失败则只做静态分析）：

```
sudo apt-get update && sudo apt-get install -y rustc
rustc --edition 2021 -O poc.rs -o /tmp/rust_poc && /tmp/rust_poc
```

## 误报排除

1. 长度在进入 `unsafe` 前已用 `assert!` 或 `if len > buf.len() { return }` 校验。
2. 指针来自 `Vec::as_ptr()` 且长度与切片长度一致，生命周期覆盖整个使用区间。
3. `from_raw_parts` 的指针与长度由同一分配器在同一生命周期内产生。
4. 只有 `unsafe` 代码但输入完全由内部常量控制、攻击者不可达——降级为质量建议，不报高危。
