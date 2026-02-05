import os


class Config:
    """Configuration Manager for Strix."""

    # LLM Configuration
    strix_llm = None  # 必填：模型名称
    llm_api_key = None  # 可选：API Key
    llm_api_base = None  # 可选：API Base 覆盖
    openai_api_base = None  # 可选：OpenAI Base 覆盖
    litellm_base_url = None  # 可选：LiteLLM Base 覆盖
    ollama_api_base = None  # 可选：Ollama Base 覆盖
    strix_reasoning_effort = "high"  # 推理强度
    strix_llm_max_retries = "5"  # LLM 调用最大重试次数
    strix_memory_compressor_timeout = "30"  # 记忆压缩超时（秒）
    llm_timeout = "300"  # LLM 请求超时（秒）
    strix_mock_llm = "false"  # 为 true 时跳过 LLM 预热

    # Tool & Feature Configuration
    strix_disable_browser = "false"  # 当前未使用
    perplexity_api_key = None  # 可选：Perplexity API Key
    strix_sandbox_mode = "false"  # 为 true 时启用沙箱模式
    strix_no_docker = "false"  # 为 true 时强制本地执行工具

    # Logging & Debug Configuration
    strix_log_level = "INFO"  # 控制台日志级别
    strix_log_file_level = "DEBUG"  # 文件日志级别
    strix_llm_log_level = "DEBUG"  # LLM 日志级别
    strix_log_dir = "specter_runs/logs"  # 日志目录
    strix_log_file = "specter.log"  # 主日志文件名
    strix_llm_log_file = "llm.log"  # LLM 日志文件名
    strix_log_max_bytes = "10485760"  # 轮转最大大小（字节）
    strix_log_backup_count = "5"  # 轮转备份数量
    strix_llm_logger_prefixes = "core.llm"  # LLM 日志前缀
    strix_debug = None  # 启用工具 I/O 调试输出
    strix_log_debug = None  # 工具 I/O 调试输出别名

    # Runtime Configuration
    strix_image = "ghcr.io/usestrix/strix-sandbox:0.1.11"  # 沙箱镜像
    strix_runtime_backend = "docker"  # 运行时后端
    strix_sandbox_execution_timeout = "120"  # 沙箱执行超时（秒）
    strix_sandbox_connect_timeout = "10"  # 沙箱连接超时（秒）
    docker_host = ""  # Docker Host 覆盖

    # Telemetry
    strix_telemetry = "1"  # 当前未使用

    @classmethod
    def get(cls, name: str) -> str | None:
        env_name = name.upper()
        default = getattr(cls, name, None)
        return os.getenv(env_name, default)
