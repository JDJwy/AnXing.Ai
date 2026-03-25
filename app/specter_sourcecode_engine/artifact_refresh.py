from __future__ import annotations

import json
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from app.specter_sourcecode_engine.models import (
    ARTIFACT_UPLOAD_REFRESH_PROTOCOL_MQ_REQUEST_REPLY_V1,
    ArtifactUploadTarget,
    TaskScanMessage,
)
from app.specter_sourcecode_engine.publisher import import_pika


logger = logging.getLogger(__name__)

_REPLY_POLL_INTERVAL_SEC = 0.2


def request_artifact_upload_refresh(
    *,
    rabbitmq_url: str,
    reply_queue: str,
    task_message: TaskScanMessage,
    artifact_target: ArtifactUploadTarget,
) -> dict[str, Any]:
    """通过 MQ request/reply 刷新结果对象上传地址。"""
    refresh_config = artifact_target.upload_url_refresh
    if refresh_config is None:
        raise ValueError("结果对象缺少 upload_url_refresh 配置。")
    if (
        refresh_config.protocol != ARTIFACT_UPLOAD_REFRESH_PROTOCOL_MQ_REQUEST_REPLY_V1
        or refresh_config.request is None
        or refresh_config.reply is None
    ):
        raise ValueError("结果对象 upload_url_refresh 未提供有效的 MQ request/reply 配置。")

    pika = import_pika()
    correlation_id = f"corr_{uuid.uuid4().hex}"
    message_id = f"msg_{uuid.uuid4().hex}"
    request_payload = _build_request_payload(
        message_id=message_id,
        correlation_id=correlation_id,
        task_message=task_message,
        artifact_target=artifact_target,
    )
    connection = pika.BlockingConnection(pika.URLParameters(rabbitmq_url))
    try:
        channel = connection.channel()
        _declare_refresh_topology(
            channel=channel,
            request_exchange=refresh_config.request.exchange,
            reply_exchange=refresh_config.reply.exchange,
            reply_queue=reply_queue,
            reply_routing_key=refresh_config.reply.routing_key,
        )
        _enable_publish_confirm_if_supported(channel=channel)
        body = json.dumps(request_payload, ensure_ascii=False).encode("utf-8")
        properties = pika.BasicProperties(
            content_type="application/json",
            delivery_mode=2,
            message_id=message_id,
            correlation_id=correlation_id,
        )
        channel.basic_publish(
            exchange=refresh_config.request.exchange,
            routing_key=refresh_config.request.routing_key,
            body=body,
            properties=properties,
            mandatory=True,
        )
        logger.info(
            "已发送结果对象上传地址刷新请求。execution_id=%s artifact_type=%s correlation_id=%s request_exchange=%s request_routing_key=%s reply_queue=%s",
            task_message.execution_id,
            artifact_target.artifact_type,
            correlation_id,
            refresh_config.request.exchange,
            refresh_config.request.routing_key,
            reply_queue,
        )
        reply_payload = _wait_for_refresh_reply(
            connection=connection,
            channel=channel,
            reply_queue=reply_queue,
            correlation_id=correlation_id,
            timeout_sec=refresh_config.request.timeout_sec,
        )
        logger.info(
            "已接收结果对象上传地址刷新回包。execution_id=%s artifact_type=%s correlation_id=%s event_type=%s",
            task_message.execution_id,
            artifact_target.artifact_type,
            correlation_id,
            str(reply_payload.get("event_type", "")).strip(),
        )
        return reply_payload
    finally:
        try:
            connection.close()
        except Exception:
            logger.debug("关闭结果对象上传地址刷新连接时出现异常，已忽略。", exc_info=True)


def _build_request_payload(
    *,
    message_id: str,
    correlation_id: str,
    task_message: TaskScanMessage,
    artifact_target: ArtifactUploadTarget,
) -> dict[str, Any]:
    refresh_config = artifact_target.upload_url_refresh
    assert refresh_config is not None
    assert refresh_config.request is not None
    assert refresh_config.reply is not None
    return {
        "message_id": message_id,
        "correlation_id": correlation_id,
        "event_type": refresh_config.request.event_type,
        "task_id": task_message.task_id,
        "session_id": task_message.session_id,
        "execution_id": task_message.execution_id,
        "artifact_type": artifact_target.artifact_type,
        "refresh_token": refresh_config.refresh_token,
        "requested_at": _format_timestamp(datetime.now(timezone.utc)),
        "reply_to": {
            "exchange": refresh_config.reply.exchange,
            "routing_key": refresh_config.reply.routing_key,
        },
    }


def _declare_refresh_topology(
    *,
    channel,
    request_exchange: str,
    reply_exchange: str,
    reply_queue: str,
    reply_routing_key: str,
) -> None:
    channel.exchange_declare(
        exchange=request_exchange,
        exchange_type="topic",
        durable=True,
    )
    channel.exchange_declare(
        exchange=reply_exchange,
        exchange_type="topic",
        durable=True,
    )
    channel.queue_declare(queue=reply_queue, durable=True)
    channel.queue_bind(
        exchange=reply_exchange,
        queue=reply_queue,
        routing_key=reply_routing_key,
    )


def _enable_publish_confirm_if_supported(*, channel) -> None:
    confirm_delivery = getattr(channel, "confirm_delivery", None)
    if callable(confirm_delivery):
        confirm_delivery()


def _wait_for_refresh_reply(
    *,
    connection,
    channel,
    reply_queue: str,
    correlation_id: str,
    timeout_sec: int,
) -> dict[str, Any]:
    deadline = time.monotonic() + max(timeout_sec, 1)
    while time.monotonic() < deadline:
        process_data_events = getattr(connection, "process_data_events", None)
        if callable(process_data_events):
            process_data_events(time_limit=0)
        method_frame, properties, body = channel.basic_get(
            queue=reply_queue,
            auto_ack=False,
        )
        if method_frame is None:
            time.sleep(min(_REPLY_POLL_INTERVAL_SEC, max(deadline - time.monotonic(), 0)))
            continue
        payload = _decode_reply_payload(
            channel=channel,
            method_frame=method_frame,
            body=body,
        )
        payload_correlation_id = _extract_payload_correlation_id(
            payload=payload,
            properties=properties,
        )
        if payload_correlation_id != correlation_id:
            channel.basic_nack(
                delivery_tag=method_frame.delivery_tag,
                requeue=True,
            )
            time.sleep(min(_REPLY_POLL_INTERVAL_SEC, max(deadline - time.monotonic(), 0)))
            continue
        channel.basic_ack(delivery_tag=method_frame.delivery_tag)
        return payload
    raise TimeoutError("等待结果对象上传地址刷新回包超时。")


def _decode_reply_payload(*, channel, method_frame, body: bytes) -> dict[str, Any]:
    try:
        payload = json.loads(body.decode("utf-8"))
    except Exception as exc:
        channel.basic_ack(delivery_tag=method_frame.delivery_tag)
        raise ValueError("结果对象上传地址刷新回包不是合法 JSON。") from exc
    if not isinstance(payload, dict):
        channel.basic_ack(delivery_tag=method_frame.delivery_tag)
        raise ValueError("结果对象上传地址刷新回包必须为对象。")
    return payload


def _extract_payload_correlation_id(*, payload: dict[str, Any], properties: Any | None) -> str:
    correlation_id = str(payload.get("correlation_id", "")).strip()
    if correlation_id:
        return correlation_id
    return str(getattr(properties, "correlation_id", "")).strip()


def _format_timestamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
