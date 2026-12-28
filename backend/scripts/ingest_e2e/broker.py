"""Celery over kombu's filesystem transport, shared by the driver and its workers."""

from __future__ import annotations

from typing import Any

from scripts.ingest_e2e.config import BenchConfig


def use_filesystem_broker(app: Any, config: BenchConfig) -> None:
    folder = str(config.broker)
    app.conf.update(
        broker_url="filesystem://",
        broker_read_url="filesystem://",
        broker_write_url="filesystem://",
        broker_transport_options={
            "data_folder_in": folder,
            "data_folder_out": folder,
            "control_folder": f"{folder}-control",
            "polling_interval": config.broker_poll_ms / 1000,
        },
        result_backend=None,
        task_ignore_result=True,
        worker_enable_remote_control=False,
        worker_send_task_events=False,
    )
