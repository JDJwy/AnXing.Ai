# Specter

Specter 是一个基于 LLM 的安全测试 / 代码审计 CLI 工具，支持对本地代码、Git 仓库、URL/域名/IP 进行多目标扫描，并通过 Docker 沙箱执行工具链与自动化测试。

## 主要特性
- 多目标输入：本地目录、Git 仓库、URL、域名、IP
- 三种扫描深度：`quick` / `standard` / `deep`
- LLM 代理驱动的分析与报告生成
- 自动落盘报告、漏洞明细与日志

## 环境要求
- Python 3.12+
- Docker
- Git（目标为仓库时需要）

## 安装
使用 Poetry：
```bash
poetry install
```

或使用虚拟环境：
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -U pip
pip install -r requirements-base.txt
```

说明：Docker 镜像内会安装 `requirements-sandbox.txt` 中的依赖与安全工具，默认不需要在本机安装该文件里的依赖。

## 配置
 LLM 配置：
```bash
export STRIX_LLM="openai/gpt-5"
export LLM_API_KEY="your-api-key"
export LLM_API_BASE="http://localhost:11434"
```

完整配置清单（环境变量）：

LLM 相关：
| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `STRIX_LLM` | 无 | 必填，LLM 模型名称 |
| `LLM_API_KEY` | 无 | 可选，云端模型 API Key |
| `LLM_API_BASE` | 无 | 可选，统一 Base URL 覆盖 |
| `OPENAI_API_BASE` | 无 | 可选，OpenAI Base URL 覆盖 |
| `LITELLM_BASE_URL` | 无 | 可选，LiteLLM Base URL 覆盖 |
| `OLLAMA_API_BASE` | 无 | 可选，Ollama Base URL 覆盖 |
| `STRIX_REASONING_EFFORT` | `high` | 推理强度：`none|minimal|low|medium|high|xhigh` |
| `STRIX_LLM_MAX_RETRIES` | `5` | LLM 调用最大重试次数 |
| `STRIX_MEMORY_COMPRESSOR_TIMEOUT` | `30` | 记忆压缩超时（秒） |
| `LLM_TIMEOUT` | `300` | LLM 请求超时（秒） |
| `STRIX_MOCK_LLM` | `false` | 设为 `true` 跳过 LLM 预热 |

日志相关：
| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `STRIX_LOG_LEVEL` | `INFO` | 控制台日志级别 |
| `STRIX_LOG_FILE_LEVEL` | `DEBUG` | 文件日志级别 |
| `STRIX_LLM_LOG_LEVEL` | `DEBUG` | LLM 日志级别 |
| `STRIX_LOG_DIR` | `specter_runs/logs` | 日志目录 |
| `STRIX_LOG_FILE` | `specter.log` | 主日志文件名 |
| `STRIX_LLM_LOG_FILE` | `llm.log` | LLM 日志文件名 |
| `STRIX_LOG_MAX_BYTES` | `10485760` | 单个日志最大字节数 |
| `STRIX_LOG_BACKUP_COUNT` | `5` | 日志轮转备份数量 |
| `STRIX_LLM_LOGGER_PREFIXES` | `core.llm` | LLM 日志前缀过滤 |
| `STRIX_DEBUG` | 无 | 工具 I/O 调试输出 |
| `STRIX_LOG_DEBUG` | 无 | `STRIX_DEBUG` 别名 |

沙箱与运行时：
| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `STRIX_IMAGE` | `strix-sandbox-ubuntu:latest` | 沙箱镜像名 |
| `STRIX_RUNTIME_BACKEND` | `docker` | 沙箱后端（当前仅支持 `docker`） |
| `STRIX_SANDBOX_EXECUTION_TIMEOUT` | `120` | 沙箱内工具执行超时（秒） |
| `STRIX_SANDBOX_CONNECT_TIMEOUT` | `10` | 沙箱连接超时（秒） |
| `STRIX_SANDBOX_MODE` | `false` | 预留字段，当前未使用 |
| `STRIX_NO_DOCKER` | `false` | 预留字段，当前未使用 |

其他：
| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `STRIX_DISABLE_BROWSER` | `false` | 预留字段，当前未使用 |
| `PERPLEXITY_API_KEY` | 无 | 可选，Perplexity API Key |
| `STRIX_TELEMETRY` | `1` | 预留字段，当前未使用 |

## 运行
运行前先进入 `cli` 目录：
```bash
cd cli
```

Poetry 方式（在 `cli` 目录执行）：
```bash
poetry -C .. run python3 cli/main.py --target ./my-project
poetry -C .. run python3 cli/main.py --target https://github.com/user/repo
poetry -C .. run python3 cli/main.py --target https://example.com
poetry -C .. run python3 cli/main.py --target example.com
```

普通方式（虚拟环境已激活）：
```bash
python3 main.py --target ./my-project
python3 main.py --target https://github.com/user/repo
python3 main.py --target https://example.com
python3 main.py --target example.com
```

多目标与扫描模式：
Poetry 方式同理，在命令前加 `poetry -C .. run`。
```bash
python3 main.py \
  --target ./my-project \
  --target https://staging.example.com \
  --scan-mode standard \
  --instruction "Focus on authentication vulnerabilities"
```

说明：首次运行会构建 Docker 镜像 `strix-sandbox-ubuntu:latest`，包含大量安全工具，耗时较长属正常现象。

## 输出与目录
- 日志：`specter_runs/<run_name>/logs/`
- 报告：`reports/<run_name>/penetration_test_report.md`
- 漏洞明细：`reports/<run_name>/vulnerabilities/` 与 `reports/<run_name>/vulnerabilities.csv`

`run_name` 由目标名 + 随机后缀组成。

## 项目结构
- `cli/`：CLI 入口与运行逻辑
- `app/`：Agent、Prompt 与技能体系
- `core/`：LLM 接入、工具注册、沙箱与报告落盘
- `docker/`：沙箱镜像构建与运行入口
