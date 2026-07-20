---
name: c_crypto_audit
description: C 语言密码学安全审计指南（OpenSSL/GnuTLS API 误用、弱密码、密钥管理）
---

# C 密码学安全审计指南

本指南覆盖 C 语言项目中使用 OpenSSL/GnuTLS/mbedTLS 等密码库时常见的安全误区。

## 阶段 1：定位密码库使用

### 1.1 搜索密码库头文件

```
search_files(path="/workspace", regex="#include\s*<(openssl|gnutls|mbedtls)/", file_pattern="*.c")
search_files(path="/workspace", regex="#include\s*<(openssl|gnutls|mbedtls)/", file_pattern="*.h")
```

### 1.2 定位密码关键函数

```
search_files(path="/workspace", regex="(SSL_|TLS_|EVP_|EVP_CIPHER|EVP_MD|PKCS5_|PBKDF2_|BIO_|RAND_|RSA_|ECDSA_|ED25519_)", file_pattern="*.c")
search_files(path="/workspace", regex="(gnutls_|mbedtls_|wolfSSL_)", file_pattern="*.c")
```

## 阶段 2：SSL/TLS 配置审计

### 2.1 证书验证

搜索并检查证书验证是否被禁用：

```
search_files(path="/workspace", regex="SSL_VERIFY_NONE", file_pattern="*.c")
search_files(path="/workspace", regex="SSL_VERIFY_PEER", file_pattern="*.c")
```

**危险信号**：
- `SSL_CTX_set_verify(ctx, SSL_VERIFY_NONE, NULL)` — 完全跳过证书验证
- 自定义 verify callback 总是返回 1（允许所有证书）
- 未调用 `SSL_CTX_set_verify`（默认不验证）

### 2.2 不安全的协议版本

```
search_files(path="/workspace", regex="(TLSv1_method|TLSv1_server_method|TLSv1_client_method|SSLv23_method|SSLv3_method|SSLv2_method)", file_pattern="*.c")
search_files(path="/workspace", regex="(TLSv1_2_method|TLS_client_method|TLS_server_method)", file_pattern="*.c")
```

**危险信号**：
- 使用 `TLSv1_method`（TLS 1.0 已不安全）
- 使用 `SSLv3_method` 或 `SSLv23_method`（严重过时）
- 未调用 `SSL_CTX_set_min_proto_version`

### 2.3 主机名验证

搜索主机名验证相关代码：

```
search_files(path="/workspace", regex="(X509_verify_cert|SSL_get_verify_result|X509_check_host|X509_check_email|tls_check_subject)", file_pattern="*.c")
search_files(path="/workspace", regex="SSL_set_tlsext_host_name|SSL_set1_host", file_pattern="*.c")
```

**危险信号**：
- 调用 `SSL_get_verify_result` 后不检查返回值或忽略 `X509_V_ERR_HOSTNAME_MISMATCH`
- 使用 `SSL_set_verify(ctx, SSL_VERIFY_PEER, NULL)` 但不调用 `SSL_set1_host()`（OpenSSL 1.0.2+ 需要显式设置）
- 自定义验证回调中跳过主机名检查
- TLS SNI 未设置（`SSL_set_tlsext_host_name` 未调用），导致连接到错误主机

**OpenSSL 1.0.2+ 主机名验证正确用法**：
```c
SSL_CTX_set_verify(ctx, SSL_VERIFY_PEER, NULL);
// 必须显式设置要验证的主机名
SSL_set1_host(ssl, "expected.example.com");
// 或设置 SNI
SSL_set_tlsext_host_name(ssl, "expected.example.com");
```

**常见绕过模式**：
```c
// 危险：禁用主机名验证
X509_VERIFY_PARAM_set1_host(param, NULL, 0);  // 接受任意主机名
// 危险：仅检查证书链有效性，不检查主机名
if (SSL_get_verify_result(ssl) == X509_V_OK) {
    // 但未调用 X509_check_host()！
}
```

## 阶段 3：随机数生成审计

### 3.1 弱随机数

```
search_files(path="/workspace", regex="(rand\s*\(|random\s*\(|srand\s*\(|srandom\s*\()", file_pattern="*.c")
```

**危险信号**：
- `rand()` 用于生成密钥/IV/token — **可预测**
- `srand(time(NULL))` — 种子可预测

### 3.2 应使用的安全替代

- `RAND_bytes()`（OpenSSL 的 CSPRNG）
- `arc4random_buf()`（BSD 系统）
- `getrandom()`（Linux 内核接口）
- `/dev/urandom` 读取（不推荐，应使用 API）

### 3.3 搜索正确用法确认

```
search_files(path="/workspace", regex="(RAND_bytes|arc4random|getrandom)\s*\(", file_pattern="*.c")
```

如果 `RAND_bytes` 未被正确初始化（未调用 `RAND_poll` 或 `RAND_status`），初始调用可能不安全。

## 阶段 4：密钥管理审计

### 4.1 硬编码密钥

```
search_files(path="/workspace", regex="(secret|password|passwd|pwd|api_key|private_key)\s*=\s*\"[^\"]{4,}\"", file_pattern="*.c")
search_files(path="/workspace", regex="static\s+(const\s+)?char\s+\*\s*\w*k(ey|secret)\w*\s*=\s*\"", file_pattern="*.c")
search_files(path="/workspace", regex="unsigned\s+char\s+\w*k(ey|secret)\w*\s*\[\s*\]\s*=\s*\{", file_pattern="*.c")
```

### 4.2 私钥文件权限

```
terminal_execute(command="find /workspace -name '*.pem' -o -name '*.key' -o -name '*.p12' -o -name '*.pfx' -o -name '*.p8' -exec ls -la {} \;")
```

检查私钥文件是否具有过宽的权限（World-readable）。

### 4.3 密钥推导

- 是否使用 `PBKDF2` 而不是单次 MD5/SHA1 哈希？
- 迭代次数是否足够（>10000）？
- Salt 是否随机生成且唯一？

## 阶段 5：密码算法选择审计

### 5.1 弱哈希算法

```
search_files(path="/workspace", regex="(EVP_md5|EVP_sha1|MD5_|SHA1_)", file_pattern="*.c")
search_files(path="/workspace", regex="(SHA256_|SHA384_|SHA512_|EVP_sha256|EVP_sha384|EVP_sha512)", file_pattern="*.c")
```

**危险信号**：
- `SHA1_*` 用于数字签名或证书指纹
- `EVP_md5()` 用于任何安全场景
- 注释中有"仅校验"或"非安全用途"但实际用于安全场景

### 5.2 弱加密模式

```
search_files(path="/workspace", regex="EVP_aes_128_ecb|EVP_aes_256_ecb|EVP_des|EVP_rc4|EVP_3des", file_pattern="*.c")
```

**危险信号**：
- **ECB 模式**：`EVP_aes_*_ecb()` — 相同明文块产生相同密文块
- **DES/3DES**：密钥过短
- **RC4**：存在多种攻击
- **静态 IV**：所有加密使用相同 IV

### 5.3 应使用的推荐算法

- 对称加密：AES-256-GCM（认证加密）
- 哈希：SHA-256/SHA-384/SHA-512
- 密钥交换：ECDHE with X25519/P-256

## 阶段 6：报告

对每个确认的漏洞：
- 使用 `create_vulnerability_report` 创建报告
- 标注 CWE-327（弱加密算法）/ CWE-798（硬编码凭据）/ CWE-330（不安全的随机数）
- 提供受影响的代码行和修复建议
