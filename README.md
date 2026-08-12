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
- Poetry

## 安装
使用虚拟环境：
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -U pip
pip install poetry
```

安装项目依赖（开发机本地运行）：
```bash
poetry install
```

安装沙箱依赖（仅在需要本地复现沙箱依赖时）：
```bash
poetry install --without dev --extras sandbox
```

## 配置
 LLM 配置：
```bash
export SPECTER_LLM="openai/gpt-5"
export LLM_API_KEY="your-api-key"
export LLM_API_BASE="http://localhost:11434"
```

完整配置清单（环境变量）：

LLM 相关：
| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `SPECTER_LLM` | 无 | 必填，LLM 模型名称 |
| `LLM_API_KEY` | 无 | 可选，云端模型 API Key |
| `LLM_API_BASE` | 无 | 可选，统一 Base URL 覆盖 |
| `OPENAI_API_BASE` | 无 | 可选，OpenAI Base URL 覆盖 |
| `LITELLM_BASE_URL` | 无 | 可选，LiteLLM Base URL 覆盖 |
| `OLLAMA_API_BASE` | 无 | 可选，Ollama Base URL 覆盖 |
| `SPECTER_REASONING_EFFORT` | `high` | 推理强度：`none|minimal|low|medium|high|xhigh` |
| `SPECTER_LLM_MAX_RETRIES` | `5` | LLM 调用最大重试次数 |
| `SPECTER_MEMORY_COMPRESSOR_TIMEOUT` | `30` | 记忆压缩超时（秒） |
| `LLM_TIMEOUT` | `300` | LLM 请求超时（秒） |
| `SPECTER_MOCK_LLM` | `false` | 设为 `true` 跳过 LLM 预热 |

日志相关：
| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `SPECTER_LOG_LEVEL` | `INFO` | 控制台日志级别 |
| `SPECTER_LOG_FILE_LEVEL` | `DEBUG` | 文件日志级别 |
| `SPECTER_LLM_LOG_LEVEL` | `DEBUG` | LLM 日志级别 |
| `SPECTER_LOG_DIR` | `specter_runs/logs` | 日志目录 |
| `SPECTER_LOG_FILE` | `specter.log` | 主日志文件名 |
| `SPECTER_LLM_LOG_FILE` | `llm.log` | LLM 日志文件名 |
| `SPECTER_LOG_MAX_BYTES` | `10485760` | 单个日志最大字节数 |
| `SPECTER_LOG_BACKUP_COUNT` | `5` | 日志轮转备份数量 |
| `SPECTER_LLM_LOGGER_PREFIXES` | `core.llm` | LLM 日志前缀过滤 |
| `SPECTER_DEBUG` | 无 | 工具 I/O 调试输出 |
| `SPECTER_LOG_DEBUG` | 无 | `SPECTER_DEBUG` 别名 |

沙箱与运行时：
| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `SPECTER_IMAGE` | `specter-sandbox-ubuntu:latest` | 沙箱镜像名 |
| `SPECTER_RUNTIME_BACKEND` | `docker` | 沙箱后端（当前仅支持 `docker`） |
| `SPECTER_SANDBOX_EXECUTION_TIMEOUT` | `120` | 沙箱内工具执行超时（秒） |
| `SPECTER_SANDBOX_CONNECT_TIMEOUT` | `10` | 沙箱连接超时（秒） |
| `SPECTER_SANDBOX_MODE` | `false` | 预留字段，当前未使用 |
| `SPECTER_NO_DOCKER` | `false` | 预留字段，当前未使用 |

其他：
| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `SPECTER_DISABLE_BROWSER` | `false` | 预留字段，当前未使用 |
| `PERPLEXITY_API_KEY` | 无 | 可选，Perplexity API Key |
| `SPECTER_TELEMETRY` | `1` | 预留字段，当前未使用 |

## 运行
运行前先进入 `cli` 目录：
```bash
cd cli
```

虚拟环境已激活后：
```bash
python3 main.py --target ./my-project
python3 main.py --target https://github.com/user/repo
python3 main.py --target https://example.com
python3 main.py --target example.com
```

多目标与扫描模式：
```bash
python3 main.py \
  --target ./my-project \
  --target https://staging.example.com \
  --scan-mode standard \
  --instruction "Focus on authentication vulnerabilities"
```

说明：首次运行会构建 Docker 镜像 `specter-sandbox-ubuntu:latest`，包含大量安全工具，耗时较长属正常现象。

## Control-Plane Bridge
如果需要把当前引擎接入 Specter control-plane，请使用应用层 bridge 入口，不要复用 CLI/TUI：

```bash
vim app/specter_sourcecode_engine/config.yaml
poetry run python -m app.specter_sourcecode_engine.bootstrap
```

默认约定配置文件路径：

- `./app/specter_sourcecode_engine/config.yaml`
- `./app/specter_sourcecode_engine/config.yml`
- `./.specter_cp_bridge/config.yaml`
- `./.specter_cp_bridge/config.yml`

其中仓库已经内置了 `app/specter_sourcecode_engine/config.yaml`，通常只需要按环境修改 RabbitMQ 地址和 `workdir`。源码与渗透测试可分别启动为两个常驻进程：

```bash
# 源代码扫描：只消费 source_archive 任务。
poetry run python -m app.specter_sourcecode_engine.bootstrap

# 渗透测试：只消费 network_targets 任务。
poetry run python -m app.specter_pentest_engine.bootstrap
```

两者使用独立队列、取消/控制队列与工作目录，因此可以同时各执行一条扫描任务。

用于本地联调的任务投递命令：

```bash
# 源代码压缩包任务（download-url 必须是引擎可访问的预签名地址）。
poetry run python -m app.specter_sourcecode_engine.submit \
  --download-url 'https://storage.example.com/source.zip?...' \
  --model-name 'openai/gpt-5'

# 渗透测试任务（二选一：--url 或 --ip）。
poetry run python -m app.specter_pentest_engine.submit \
  --url 'https://example.com' \
  --model-name 'openai/gpt-5'
```

默认 canonical 队列与路由键已对齐为：

- `engine.task.specter_sourcecode_agent_engine`
- `task.scan.specter_sourcecode_agent_engine`
- `engine.task.cancel.specter_sourcecode_agent_engine`
- `task.cancel.specter_sourcecode_agent_engine`

渗透测试引擎的默认约定为：

- `engine.task.specter_pentest_agent_engine`
- `task.scan.specter_pentest_agent_engine`
- `engine.task.cancel.specter_pentest_agent_engine`
- `task.cancel.specter_pentest_agent_engine`

健康检查命令：

```bash
poetry run python -m app.specter_sourcecode_engine.health --json
poetry run python -m app.specter_sourcecode_engine.health --check-rabbitmq
```

镜像构建日志模式（默认 `both`）：
```bash
export SPECTER_DOCKER_BUILD_LOG_MODE=both   # raw | structured | both
export SPECTER_DOCKER_BUILD_TAIL_LINES=200  # 构建失败时回显的原始日志尾部行数
python3 main.py --target ~/work/vulnerability_discovery/pcl
```

## 本地/CI 检查
```bash
bash scripts/check_no_legacy_requirements.sh
```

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
