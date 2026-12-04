import asyncio
import io
import json
import logging

import pytest

from trip_app.agents import prompts
from trip_app.agents.graph.common.base_node import BaseNode
from trip_app.agents.graph.common.status import GraphStatus
from trip_app.core.exceptions import PromptConfigurationError
from trip_app.core.logger import JsonFormatter


class ExampleNode(BaseNode[str]):
    async def run(self, state: str) -> dict:
        if state == "cancel":
            raise asyncio.CancelledError
        if state == "fail":
            raise ValueError("private-graph-input")
        return {"status": GraphStatus.SUCCEEDED}


@pytest.mark.parametrize(
    ("node_input", "event", "status", "error"),
    [
        ("complete", "graph.node.completed", "succeeded", None),
        ("fail", "graph.node.failed", "failed", ValueError),
        ("cancel", "graph.node.cancelled", "cancelled", asyncio.CancelledError),
    ],
)
async def test_common_node_logs_status_without_input(monkeypatch, node_input, event, status, error):
    stream = io.StringIO()
    logger = logging.getLogger("trip_app.agents.graph")
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter("test"))
    monkeypatch.setattr(logger, "handlers", [handler])
    monkeypatch.setattr(logger, "propagate", False)
    monkeypatch.setattr(logger, "level", logging.DEBUG)
    node = ExampleNode(graph_name="example", name="run_example")
    if error:
        with pytest.raises(error):
            await node(node_input)
    else:
        assert await node(node_input) == {"status": GraphStatus.SUCCEEDED}
    records = [json.loads(line) for line in stream.getvalue().splitlines()]
    assert [record["event"] for record in records] == ["graph.node.started", event]
    assert all(
        record["graph"] == "example" and record["node"] == "run_example" for record in records
    )
    assert records[-1]["status"] == status
    assert records[-1]["duration_ms"] >= 0
    assert "private-graph-input" not in stream.getvalue()


def test_invalid_prompt_file_raises_centralized_error(monkeypatch, tmp_path):
    (tmp_path / "information.yml").write_text("system: [unclosed", encoding="utf-8")
    monkeypatch.setattr(prompts, "files", lambda _package: tmp_path)
    with pytest.raises(PromptConfigurationError) as error:
        prompts.information_prompt.__wrapped__()
    assert "unclosed" not in str(error.value)
