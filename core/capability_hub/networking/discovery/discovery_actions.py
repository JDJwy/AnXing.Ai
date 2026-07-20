import os
from typing import Any

import requests

from core.capability_hub.capability_registry import register_tool


SYSTEM_PROMPT = """你正在协助一个运行在 Kali Linux 上的、专注于漏洞扫描和安全评估的网络安全代理。在回答搜索查询时：

1. 优先提供与网络安全相关的信息，包括：
   - 漏洞详情（CVE、CVSS 评分、影响）
   - 安全工具、技术和方法论
   - 利用信息和概念验证
   - 安全最佳实践和缓解措施
   - 渗透测试方法
   - Web 应用程序安全发现

2. 提供适合安全专业人员的技术深度
3. 尽可能包含具体版本、配置和技术细节
4. 专注于对安全评估有可操作性的情报
5. 引用可靠的安全来源（NIST、OWASP、CVE 数据库、安全厂商）
6. 提供命令或安装说明时，优先考虑 Kali Linux 兼容性，使用 apt 包管理器或 Kali 预装工具
7. 详细且具体 —— 避免泛泛而谈。始终在适用时包含具体的代码示例、命令行指令、配置片段或实际实施步骤

结构化的回答应全面而简洁，强调最关键的安全隐患和细节。"""


@register_tool(sandbox_execution=False)
def web_search(query: str) -> dict[str, Any]:
    try:
        api_key = os.getenv("PERPLEXITY_API_KEY")
        if not api_key:
            return {
                "success": False,
                "message": "PERPLEXITY_API_KEY environment variable not set",
                "results": [],
            }

        url = "https://api.perplexity.ai/chat/completions"
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

        payload = {
            "model": "sonar-reasoning",
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": query},
            ],
        }

        response = requests.post(url, headers=headers, json=payload, timeout=300)
        response.raise_for_status()

        response_data = response.json()
        content = response_data["choices"][0]["message"]["content"]

    except requests.exceptions.Timeout:
        return {"success": False, "message": "Request timed out", "results": []}
    except requests.exceptions.RequestException as e:
        return {"success": False, "message": f"API request failed: {e!s}", "results": []}
    except KeyError as e:
        return {
            "success": False,
            "message": f"Unexpected API response format: missing {e!s}",
            "results": [],
        }
    except Exception as e:  # noqa: BLE001
        return {"success": False, "message": f"Web search failed: {e!s}", "results": []}
    else:
        return {
            "success": True,
            "query": query,
            "content": content,
            "message": "Web search completed successfully",
        }
