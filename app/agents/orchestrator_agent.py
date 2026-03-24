from typing import Any

from app.agents.base_agent import BaseAgent
from app.agents.skill_policy import derive_root_skills
from core.ai_gateway.config import LLMConfig


class SpecterAgent(BaseAgent):
    max_iterations = 300

    def __init__(self, config: dict[str, Any]):
        default_skills = []

        state = config.get("state")
        if state is None or (hasattr(state, "parent_id") and state.parent_id is None):
            # Backward-compatible fallback for callers that do not pass llm_config.
            # Primary root-skill selection is handled by startup entrypoints.
            default_skills = derive_root_skills(config.get("scan_targets"))

        self.default_llm_config = LLMConfig(skills=default_skills)

        super().__init__(config)

    async def execute_scan(self, scan_config: dict[str, Any]) -> dict[str, Any]:  # noqa: PLR0912
        user_instructions = scan_config.get("user_instructions", "")
        targets = scan_config.get("targets", [])
        rag_summary = scan_config.get("rag_summary") or {}

        repositories = []
        local_code = []
        urls = []
        ip_addresses = []

        for target in targets:
            target_type = target["type"]
            details = target["details"]
            workspace_subdir = details.get("workspace_subdir")
            workspace_path = f"/workspace/{workspace_subdir}" if workspace_subdir else "/workspace"

            if target_type == "repository":
                repo_url = details["target_repo"]
                cloned_path = details.get("cloned_repo_path")
                repositories.append(
                    {
                        "url": repo_url,
                        "workspace_path": workspace_path if cloned_path else None,
                    }
                )

            elif target_type == "local_code":
                original_path = details.get("target_path", "unknown")
                local_code.append(
                    {
                        "path": original_path,
                        "workspace_path": workspace_path,
                    }
                )

            elif target_type == "web_application":
                urls.append(details["target_url"])
            elif target_type == "ip_address":
                ip_addresses.append(details["target_ip"])

        task_parts = []

        if repositories:
            task_parts.append("\n\nRepositories:")
            for repo in repositories:
                if repo["workspace_path"]:
                    task_parts.append(f"- {repo['url']} (available at: {repo['workspace_path']})")
                else:
                    task_parts.append(f"- {repo['url']}")

        if local_code:
            task_parts.append("\n\nLocal Codebases:")
            task_parts.extend(
                f"- {code['path']} (available at: {code['workspace_path']})" for code in local_code
            )

        if urls:
            task_parts.append("\n\nURLs:")
            task_parts.extend(f"- {url}" for url in urls)

        if ip_addresses:
            task_parts.append("\n\nIP Addresses:")
            task_parts.extend(f"- {ip}" for ip in ip_addresses)

        task_description = " ".join(task_parts)

        if rag_summary.get("enabled"):
            workspace_roots = rag_summary.get("workspace_roots", [])
            roots_text = ", ".join(workspace_roots) if workspace_roots else "/workspace"
            rag_status = rag_summary.get("rag_health_status", "unknown")
            rag_policy = rag_summary.get("rag_policy", "unknown")
            rag_health = rag_summary.get("rag_health", {})
            task_description += (
                "\n\nAST-RAG Knowledge Base:"
                f"\n- Collection: {rag_summary.get('collection_name')}"
                f"\n- Indexed files: {rag_summary.get('indexed_files')}"
                f"\n- Indexed chunks: {rag_summary.get('indexed_chunks')}"
                f"\n- Workspace roots: {roots_text}"
                f"\n- RAG health status: {rag_status}"
                f"\n- RAG policy: {rag_policy}"
                f"\n- RAG health metrics: {rag_health}"
            )
            if rag_status == "healthy":
                task_description += (
                    "\n- Priority workflow (ENFORCED): create a specialized white-box code-recon subagent first, "
                    "use rag_query/security_search/route_to_handler_search/function_context/"
                    "sink_reachability_search to map routes, handlers, auth, dangerous sinks, and "
                    "memory-unsafe code paths, then spawn validation/reporting/fixing agents."
                    "\n- You MUST use AST-RAG tools before terminal keyword grep."
                )
            elif rag_status in {"degraded", "pending_smoke"}:
                task_description += (
                    "\n- Priority workflow: start with AST-RAG, but cross-check key results with read_file/grep."
                    "\n- If RAG results are consistently worse than direct tool lookups, stop using RAG tools and continue with direct code navigation."
                )
            else:
                task_description += (
                    "\n- AST-RAG is not reliable for this scan. Do not rely on rag_query/security_search/function_context."
                    "\n- Use read_file/grep/terminal-first workflow."
                )
        elif targets:
            task_description += (
                "\n\nRAG Status:"
                f"\n- {rag_summary.get('message', 'No AST-RAG knowledge base is available for this scan.')}"
            )

        if user_instructions:
            task_description += f"\n\nSpecial instructions: {user_instructions}"

        return await self.agent_loop(task=task_description)
