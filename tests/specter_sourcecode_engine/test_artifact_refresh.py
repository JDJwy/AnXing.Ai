from __future__ import annotations

import json

import app.specter_sourcecode_engine.artifact_refresh as artifact_refresh_module
import pytest
from app.specter_sourcecode_engine.models import CANONICAL_ENGINE_TYPE, TaskScanMessage


class _FakeBasicProperties:
    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs

    def __getattr__(self, item: str):
        return self.kwargs.get(item)


class _FakeMethodFrame:
    def __init__(self, *, delivery_tag: int) -> None:
        self.delivery_tag = delivery_tag


class _FakeChannel:
    def __init__(self, *, reply_correlation_id: str | None = None) -> None:
        self.exchange_declarations: list[dict[str, object]] = []
        self.queue_declarations: list[dict[str, object]] = []
        self.queue_bindings: list[dict[str, object]] = []
        self.published_messages: list[dict[str, object]] = []
        self.acked: list[int] = []
        self.nacked: list[dict[str, object]] = []
        self.confirm_delivery_enabled = False
        self._reply_messages: list[tuple[_FakeMethodFrame, _FakeBasicProperties, bytes]] = []
        self._reply_correlation_id = reply_correlation_id

    def exchange_declare(self, *, exchange: str, exchange_type: str, durable: bool) -> None:
        self.exchange_declarations.append(
            {
                "exchange": exchange,
                "exchange_type": exchange_type,
                "durable": durable,
            }
        )

    def queue_declare(
        self,
        *,
        queue: str,
        durable: bool,
        exclusive: bool = False,
        auto_delete: bool = False,
    ):
        self.queue_declarations.append(
            {
                "queue": queue,
                "durable": durable,
                "exclusive": exclusive,
                "auto_delete": auto_delete,
            }
        )
        return object()

    def queue_bind(self, *, exchange: str, queue: str, routing_key: str) -> None:
        self.queue_bindings.append(
            {
                "exchange": exchange,
                "queue": queue,
                "routing_key": routing_key,
            }
        )

    def confirm_delivery(self) -> None:
        self.confirm_delivery_enabled = True

    def basic_publish(
        self,
        *,
        exchange: str,
        routing_key: str,
        body: bytes,
        properties,
        mandatory: bool,
    ) -> None:
        request_payload = json.loads(body.decode("utf-8"))
        self.published_messages.append(
            {
                "exchange": exchange,
                "routing_key": routing_key,
                "body": body,
                "properties": properties,
                "mandatory": mandatory,
            }
        )
        reply_payload = {
            "message_id": request_payload["message_id"],
            "correlation_id": self._reply_correlation_id or request_payload["correlation_id"],
            "event_type": "artifact.upload_url.refresh.succeeded",
            "status": "succeeded",
            "task_id": request_payload["task_id"],
            "session_id": request_payload["session_id"],
            "execution_id": request_payload["execution_id"],
            "artifact_type": request_payload["artifact_type"],
            "bucket": "reports",
            "object_key": "penetration_test_report.md",
            "content_type": "text/markdown",
            "upload_url": "https://example.com/upload/refreshed",
            "upload_url_expires_in": 86400,
            "refresh_token": "next-refresh-token",
            "issued_at": "2026-03-25T08:00:01Z",
        }
        self._reply_messages.append(
            (
                _FakeMethodFrame(delivery_tag=1),
                _FakeBasicProperties(correlation_id=request_payload["correlation_id"]),
                json.dumps(reply_payload, ensure_ascii=False).encode("utf-8"),
            )
        )

    def basic_get(self, *, queue: str, auto_ack: bool):
        if self._reply_messages:
            return self._reply_messages.pop(0)
        return None, None, None

    def basic_ack(self, *, delivery_tag: int) -> None:
        self.acked.append(delivery_tag)

    def basic_nack(self, *, delivery_tag: int, requeue: bool) -> None:
        self.nacked.append({"delivery_tag": delivery_tag, "requeue": requeue})


class _FakeConnection:
    def __init__(self, *, params, reply_correlation_id: str | None = None) -> None:
        self.params = params
        self.channel_instance = _FakeChannel(reply_correlation_id=reply_correlation_id)
        self.closed = False

    def channel(self) -> _FakeChannel:
        return self.channel_instance

    def process_data_events(self, *, time_limit: int = 0) -> None:
        return None

    def close(self) -> None:
        self.closed = True


class _FakePika:
    class URLParameters:
        def __init__(self, url: str) -> None:
            self.url = url

    class BasicProperties(_FakeBasicProperties):
        pass

    class exceptions:
        UnroutableError = RuntimeError

    def __init__(self, *, reply_correlation_id: str | None = None) -> None:
        self.connections: list[_FakeConnection] = []
        self._reply_correlation_id = reply_correlation_id

    def BlockingConnection(self, params) -> _FakeConnection:
        connection = _FakeConnection(
            params=params,
            reply_correlation_id=self._reply_correlation_id,
        )
        self.connections.append(connection)
        return connection


def _build_task_message() -> TaskScanMessage:
    return TaskScanMessage.from_raw(
        {
            "message_id": "msg-1",
            "task_id": "task-1",
            "session_id": "session-1",
            "execution_id": "exec-1",
            "engine_type": CANONICAL_ENGINE_TYPE,
            "input": {
                "download_url": "https://example.com/source.zip",
                "sha256": "",
            },
            "callback": {
                "exchange": "engine.event.exchange",
                "routing_key": "event.specter_sourcecode_agent_engine",
            },
            "artifacts": [
                {
                    "artifact_type": "report",
                    "bucket": "reports",
                    "object_key": "penetration_test_report.md",
                    "content_type": "text/markdown",
                    "upload_url": "https://example.com/upload/report",
                    "upload_url_expires_in": 86400,
                    "upload_url_refresh": {
                        "protocol": "mq_request_reply.v1",
                        "refresh_token": "refresh-report-token",
                        "request": {
                            "event_type": "artifact.upload_url.refresh.request",
                            "exchange": "engine.request.exchange",
                            "routing_key": "artifact.upload_url.refresh.request",
                            "timeout_sec": 120,
                        },
                        "reply": {
                            "success_event_type": "artifact.upload_url.refresh.succeeded",
                            "failure_event_type": "artifact.upload_url.refresh.failed",
                            "exchange": "engine.task.exchange",
                            "routing_key": "artifact.upload_url.refresh.reply.specter_sourcecode_agent_engine",
                        },
                    },
                }
            ],
            "engine_config": {},
        }
    )


def test_request_artifact_upload_refresh_sends_mq_request_and_waits_for_reply(monkeypatch) -> None:
    fake_pika = _FakePika()
    monkeypatch.setattr(
        artifact_refresh_module,
        "import_pika",
        lambda: fake_pika,
    )
    task_message = _build_task_message()
    artifact_target = task_message.artifacts[0]

    reply_payload = artifact_refresh_module.request_artifact_upload_refresh(
        rabbitmq_url="amqp://specter:specter@127.0.0.1:15673/engine_bus",
        reply_queue_prefix="engine.task.artifact_refresh.specter_sourcecode_agent_engine",
        task_message=task_message,
        artifact_target=artifact_target,
    )

    connection = fake_pika.connections[0]
    channel = connection.channel_instance
    request_payload = json.loads(channel.published_messages[0]["body"].decode("utf-8"))
    assert connection.closed is True
    assert channel.confirm_delivery_enabled is True
    assert channel.exchange_declarations == [
        {
            "exchange": "engine.request.exchange",
            "exchange_type": "topic",
            "durable": True,
        },
        {
            "exchange": "engine.task.exchange",
            "exchange_type": "topic",
            "durable": True,
        },
    ]
    assert channel.queue_declarations == [
        {
            "queue": (
                "engine.task.artifact_refresh.specter_sourcecode_agent_engine."
                f"{request_payload['correlation_id']}"
            ),
            "durable": False,
            "exclusive": True,
            "auto_delete": True,
        }
    ]
    assert channel.queue_bindings == [
        {
            "exchange": "engine.task.exchange",
            "queue": (
                "engine.task.artifact_refresh.specter_sourcecode_agent_engine."
                f"{request_payload['correlation_id']}"
            ),
            "routing_key": (
                "artifact.upload_url.refresh.reply.specter_sourcecode_agent_engine."
                f"{request_payload['correlation_id']}"
            ),
        }
    ]
    assert channel.published_messages[0]["exchange"] == "engine.request.exchange"
    assert channel.published_messages[0]["routing_key"] == "artifact.upload_url.refresh.request"
    assert channel.published_messages[0]["mandatory"] is True
    assert request_payload["event_type"] == "artifact.upload_url.refresh.request"
    assert request_payload["task_id"] == "task-1"
    assert request_payload["session_id"] == "session-1"
    assert request_payload["execution_id"] == "exec-1"
    assert request_payload["artifact_type"] == "report"
    assert request_payload["refresh_token"] == "refresh-report-token"
    assert request_payload["reply_to"] == {
        "exchange": "engine.task.exchange",
        "routing_key": (
            "artifact.upload_url.refresh.reply.specter_sourcecode_agent_engine."
            f"{request_payload['correlation_id']}"
        ),
    }
    assert reply_payload["event_type"] == "artifact.upload_url.refresh.succeeded"
    assert reply_payload["correlation_id"] == request_payload["correlation_id"]
    assert reply_payload["refresh_token"] == "next-refresh-token"
    assert channel.acked == [1]
    assert channel.nacked == []


def test_request_artifact_upload_refresh_fails_fast_on_unexpected_correlation(monkeypatch) -> None:
    fake_pika = _FakePika(reply_correlation_id="corr-other-request")
    monkeypatch.setattr(
        artifact_refresh_module,
        "import_pika",
        lambda: fake_pika,
    )
    task_message = _build_task_message()
    artifact_target = task_message.artifacts[0]

    with pytest.raises(ValueError, match="correlation_id 不匹配"):
        artifact_refresh_module.request_artifact_upload_refresh(
            rabbitmq_url="amqp://specter:specter@127.0.0.1:15673/engine_bus",
            reply_queue_prefix="engine.task.artifact_refresh.specter_sourcecode_agent_engine",
            task_message=task_message,
            artifact_target=artifact_target,
        )

    channel = fake_pika.connections[0].channel_instance
    assert channel.acked == [1]
    assert channel.nacked == []
