# Specter

Specter 是一个基于 LLM 的渗透测试/代码审计 CLI 工具。入口脚本在 `cli/main.py`，通过 `--target` 指定扫描目标（代码仓库、本地目录、域名、URL、IP）。

**运行步骤**

1. **准备环境**  
   Python 3.10+（代码使用 `|` 类型联合、`list[str]` 等语法）  
   可选：Docker（启用沙箱模式时需要）  
   可选：`tmux`（终端工具依赖）

2. **创建虚拟环境并安装依赖**
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -U pip
   pip install litellm docker rich pydantic fastapi uvicorn httpx jinja2 requests defusedxml cvss libtmux ipython
   ```

   可选依赖（仅在对应工具被调用时需要）：
   ```bash
   pip install openhands-aci
   ```

3. **配置环境变量（最少需要 STRIX_LLM）**
   ```bash
   export STRIX_LLM="openai/gpt-5"
   # 如果使用云端模型：
   export LLM_API_KEY="your-api-key"
   # 如果使用本地模型（如 Ollama/LMStudio）：
   export LLM_API_BASE="http://localhost:11434"
   # 可选：推理强度 none|minimal|low|medium|high|xhigh（默认 high）
   export STRIX_REASONING_EFFORT="high"
   ```

   与沙箱/运行相关的可选项：
   ```bash
   # 启用 Docker 沙箱（会拉取 ghcr.io/usestrix/strix-sandbox:0.1.11）
   export STRIX_SANDBOX_MODE=true
   # 不使用 Docker，强制本地执行工具
   export STRIX_NO_DOCKER=true
   # 跳过 LLM 预热（调试用）
   export STRIX_MOCK_LLM=true
   ```

4. **运行**
   ```bash
   # 扫描本地代码
   python3 cli/main.py --target ./my-project

   # 扫描仓库
   python3 cli/main.py --target https://github.com/user/repo

   # 扫描 Web 应用
   python3 cli/main.py --target https://example.com

   # 多目标 + 指定扫描模式 + 指令
   python3 cli/main.py \
     --target ./my-project \
     --target https://staging.example.com \
     --scan-mode deep \
     --instruction "Focus on authentication vulnerabilities"
   ```

**输出位置**

报告与漏洞详情会落盘到 `strix_runs/<run_name>/`，包括：
- `penetration_test_report.md`
- `vulnerabilities/` 目录与 `vulnerabilities.csv`

> 注意：CLI 完成信息里可能显示 `specter_runs/...`，但实际落盘目录以 `strix_runs/` 为准（见 `core/telemetry/tracer.py`）。
