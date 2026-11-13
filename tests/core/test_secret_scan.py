from __future__ import annotations

import importlib
import json
import os
import sys
import types

import pytest


os.environ.setdefault("SPECTER_SANDBOX_MODE", "false")


def _register_filesystem_actions():
    from core.capability_hub.capability_registry import get_tool_names
    from core.capability_hub.execution.filesystem import filesystem_actions

    if "scan_secrets" not in get_tool_names():
        importlib.reload(filesystem_actions)
    return filesystem_actions


def _rg_match(path, line_number: int, text: str) -> str:
    return json.dumps(
        {
            "type": "match",
            "data": {
                "path": {"text": str(path)},
                "lines": {"text": text + "\n"},
                "line_number": line_number,
                "absolute_offset": 0,
                "submatches": [],
            },
        }
    )


def _install_fake_runner(
    monkeypatch: pytest.MonkeyPatch,
    stdout: str,
    exit_code: int = 0,
    stderr: str = "",
) -> None:
    shell = types.ModuleType("openhands_aci.utils.shell")
    shell.run_shell_cmd = lambda cmd: (exit_code, stdout, stderr)
    utils = types.ModuleType("openhands_aci.utils")
    utils.shell = shell
    package = types.ModuleType("openhands_aci")
    package.utils = utils
    package.__path__ = []
    monkeypatch.setitem(sys.modules, "openhands_aci", package)
    monkeypatch.setitem(sys.modules, "openhands_aci.utils", utils)
    monkeypatch.setitem(sys.modules, "openhands_aci.utils.shell", shell)


def test_scan_secrets_is_registered_with_optional_max_results() -> None:
    _register_filesystem_actions()
    from core.capability_hub.capability_registry import (
        get_openai_tools_format,
        get_tool_param_schema,
    )

    schema = get_tool_param_schema("scan_secrets")
    assert schema["params"] == {"path", "max_results"}
    assert schema["required"] == {"path"}

    tool = next(
        item
        for item in get_openai_tools_format()
        if item["function"]["name"] == "scan_secrets"
    )
    properties = tool["function"]["parameters"]["properties"]
    assert properties["max_results"]["type"] == "integer"
    assert tool["function"]["parameters"]["required"] == ["path"]


def test_classify_php_and_config_samples() -> None:
    filesystem_actions = _register_filesystem_actions()

    assert filesystem_actions._classify_secret_match(
        "define('DB_PASS', 'Pr0d@mysql_2026');"
    ) == ("php_define_secret", "DB_PASS", "Pr0d@mysql_2026")
    assert filesystem_actions._classify_secret_match(
        "$db_pass = 'Pr0d@mysql_2026';"
    ) == ("quoted_secret_assignment", "db_pass", "Pr0d@mysql_2026")
    assert filesystem_actions._classify_secret_match(
        "spring.datasource.password=Pr0d@mysql_2026"
    ) == ("config_secret_assignment", "spring.datasource.password", "Pr0d@mysql_2026")
    assert filesystem_actions._classify_secret_match("password: ${DB_PASS}") == (
        "config_secret_assignment",
        "password",
        "${DB_PASS}",
    )
    assert filesystem_actions._classify_secret_match("key = 'utf8'") is None


def test_placeholder_filter_and_masking() -> None:
    filesystem_actions = _register_filesystem_actions()

    for value in ("changeme", "${DB_PASS}", "getenv('TOKEN')", "utf8", "true", "xxxxxx"):
        assert filesystem_actions._is_placeholder_secret(value) is True

    assert filesystem_actions._is_placeholder_secret("Pr0d@mysql_2026") is False

    masked = filesystem_actions._mask_secret_value("Pr0d@mysql_2026", "php_define_secret")
    assert "Pr0d@mysql_2026" not in masked
    assert masked.startswith("Pr0")
    assert masked.endswith("26")

    masked_connection = filesystem_actions._mask_secret_value(
        "mysql://root:Pr0d@mysql_2026@10.0.0.5:3306/app", "connection_string"
    )
    assert "Pr0d" not in masked_connection
    assert "mysql_2026" not in masked_connection
    assert "10.0.0.5:3306/app" in masked_connection


def test_parse_rg_json_handles_colon_paths_and_clipped_output() -> None:
    filesystem_actions = _register_filesystem_actions()

    stdout = "\n".join(
        [
            _rg_match("/workspace/a:b.php", 12, "define('DB_PASS', 'Pr0d@mysql_2026');"),
            '{"type":"match","data":{"path":{"text":"/workspace/b.php"},'
            '"lines":{"text":"x"},"line_number":"bad"}}',
            '{"type":"match","data":["unexpected"]}',
            "<response clipped>",
            "not-json",
        ]
    )
    matches, clipped = filesystem_actions._parse_rg_json_matches(stdout)

    assert matches == [
        {
            "file": "/workspace/a:b.php",
            "line": 12,
            "text": "define('DB_PASS', 'Pr0d@mysql_2026');",
        }
    ]
    assert clipped is True


def test_scan_secrets_returns_masked_candidates(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    filesystem_actions = _register_filesystem_actions()
    target = tmp_path / "config.php"
    target.write_text("<?php\ndefine('DB_PASS', 'Pr0d@mysql_2026');\n", encoding="utf-8")

    stdout = "\n".join(
        [
            _rg_match(str(target), 2, "define('DB_PASS', 'Pr0d@mysql_2026');"),
            _rg_match(str(target), 3, "password = 'changeme';"),
        ]
    )
    _install_fake_runner(monkeypatch, stdout)

    result = filesystem_actions.scan_secrets(path=str(tmp_path))

    assert "error" not in result
    assert result["total_matches"] == 1
    assert result["returned"] == 1
    assert result["truncated"] is False
    assert result["results"][0]["name"] == "DB_PASS"
    assert result["results"][0]["line"] == 2
    assert "Pr0d@mysql_2026" not in json.dumps(result, ensure_ascii=False)


def test_scan_secrets_truncates_results(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    filesystem_actions = _register_filesystem_actions()
    stdout = "\n".join(
        _rg_match(
            str(tmp_path / f"config{index}.php"),
            index + 1,
            f"define('DB_PASS{index}', 'secretValue{index}');",
        )
        for index in range(3)
    )
    _install_fake_runner(monkeypatch, stdout)

    result = filesystem_actions.scan_secrets(path=str(tmp_path), max_results=2)

    assert result["total_matches"] == 3
    assert result["returned"] == 2
    assert result["truncated"] is True


def test_scan_secrets_reports_partial_and_fatal_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    filesystem_actions = _register_filesystem_actions()
    stdout = _rg_match(
        str(tmp_path / "config.php"), 2, "define('DB_PASS', 'Pr0d@mysql_2026');"
    )

    _install_fake_runner(monkeypatch, stdout, exit_code=2, stderr="permission denied")
    partial = filesystem_actions.scan_secrets(path=str(tmp_path))
    assert "error" not in partial
    assert partial["warnings"]
    assert partial["total_matches"] == 1

    _install_fake_runner(monkeypatch, "", exit_code=127, stderr="rg: not found")
    fatal = filesystem_actions.scan_secrets(path=str(tmp_path))
    assert "error" in fatal


def test_scan_secrets_returns_empty_on_no_match(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    filesystem_actions = _register_filesystem_actions()
    _install_fake_runner(monkeypatch, "", exit_code=1)

    result = filesystem_actions.scan_secrets(path=str(tmp_path))

    assert result["results"] == []
    assert result["total_matches"] == 0
    assert "error" not in result
