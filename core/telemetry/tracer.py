from __future__ import annotations

import time
import uuid
from typing import Any


_GLOBAL_TRACER: "Tracer | None" = None


def set_global_tracer(tracer: "Tracer | None") -> None:
    global _GLOBAL_TRACER
    _GLOBAL_TRACER = tracer


def get_global_tracer() -> "Tracer | None":
    return _GLOBAL_TRACER


class Tracer:
    def __init__(self, run_name: str) -> None:
        self.run_name = run_name
        self.scan_config: dict[str, Any] = {}
        self.scan_results: dict[str, Any] = {}
        self.final_scan_result: str | None = None
        self.vulnerability_reports: list[dict[str, Any]] = []
        self.vulnerability_found_callback: Any | None = None
        self.agents: dict[str, dict[str, Any]] = {}
        self.tool_executions: dict[str, dict[str, Any]] = {}
        self.streaming_content: dict[str, str] = {}
        self.last_llm_tool_calls: Any | None = None
        self.last_tool_results: list[Any] = []
        self._llm_stats: dict[str, Any] = {
            "input_tokens": 0,
            "output_tokens": 0,
            "cached_tokens": 0,
            "cost": 0.0,
            "requests": 0,
        }
        self._tool_count = 0

    def set_scan_config(self, scan_config: dict[str, Any]) -> None:
        self.scan_config = dict(scan_config)

    def log_agent_creation(
        self, agent_id: str, name: str, task: str | None, parent_id: str | None
    ) -> None:
        self.agents[agent_id] = {
            "name": name,
            "task": task,
            "parent_id": parent_id,
            "status": "running",
            "created_at": time.time(),
        }

    def update_agent_status(self, agent_id: str, status: str, error: str | None = None) -> None:
        agent = self.agents.setdefault(agent_id, {})
        agent["status"] = status
        if error is not None:
            agent["error"] = error

    def log_tool_execution_start(
        self, agent_id: str, tool_name: str, args: dict[str, Any]
    ) -> str:
        execution_id = uuid.uuid4().hex
        self.tool_executions[execution_id] = {
            "agent_id": agent_id,
            "tool_name": tool_name,
            "args": args,
            "status": "running",
            "started_at": time.time(),
        }
        self._tool_count += 1
        return execution_id

    def update_tool_execution(self, execution_id: str, status: str, result: Any) -> None:
        execution = self.tool_executions.setdefault(execution_id, {})
        execution.update({"status": status, "result": result, "finished_at": time.time()})

    def update_streaming_content(self, agent_id: str, content: str) -> None:
        self.streaming_content[agent_id] = content

    def clear_streaming_content(self, agent_id: str) -> None:
        self.streaming_content.pop(agent_id, None)

    def log_chat_message(
        self, agent_id: str, role: str, content: Any, timestamp: float | None = None
    ) -> None:
        agent = self.agents.setdefault(agent_id, {})
        messages = agent.setdefault("messages", [])
        messages.append({
            "role": role,
            "content": content,
            "timestamp": timestamp or time.time(),
        })

    def record_tool_result(self, observation_xml: Any) -> None:
        self.last_tool_results.append(observation_xml)

    def get_existing_vulnerabilities(self) -> list[dict[str, Any]]:
        return list(self.vulnerability_reports)

    def add_vulnerability_report(self, **kwargs: Any) -> str:
        report_id = uuid.uuid4().hex
        report = {"id": report_id, **kwargs}
        self.vulnerability_reports.append(report)
        if self.vulnerability_found_callback:
            try:
                self.vulnerability_found_callback(report)
            except Exception:
                pass
        return report_id

    def update_scan_final_fields(
        self,
        final_report: str | None,
        scan_completed: bool,
        error: str | None = None,
    ) -> None:
        self.scan_results.update(
            {
                "scan_completed": scan_completed,
                "error": error,
                "final_report": final_report,
            }
        )
        if final_report:
            self.final_scan_result = final_report

    def get_real_tool_count(self) -> int:
        return self._tool_count

    def get_total_llm_stats(self) -> dict[str, Any]:
        return dict(self._llm_stats)

    def cleanup(self) -> None:
        pass
