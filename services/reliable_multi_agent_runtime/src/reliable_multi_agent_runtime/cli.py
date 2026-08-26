"""Small local CLI used for reproducible demonstrations and inspection."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from .contracts import canonical_json
from .errors import WorkflowNotFound
from .load_runner import add_load_arguments, run_from_arguments
from .langgraph_adapter import (
    LangGraphRuntimeAdapter,
    LangGraphWorkflowRequest,
)
from .observability import MetricRegistry, ReadinessProbe, build_health_server
from .runtime import ReliableMultiAgentRuntime


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reliable-multi-agent-runtime",
        description="Run the deterministic local multi-agent reliability kernel.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    demo = subparsers.add_parser("demo", help="run one complete local workflow")
    demo.add_argument("--db", type=Path, required=True)
    demo.add_argument("--task-id", default="local_demo_001")

    show = subparsers.add_parser("show", help="show the current checkpoint")
    show.add_argument("--db", type=Path, required=True)
    show.add_argument("--task-id", required=True)

    verify = subparsers.add_parser(
        "verify", help="replay events and compare them with the checkpoint"
    )
    verify.add_argument("--db", type=Path, required=True)
    verify.add_argument("--task-id", required=True)

    langgraph_start = subparsers.add_parser(
        "langgraph-start",
        help="start a durable LangGraph flow and stop at operator approval",
    )
    langgraph_start.add_argument("--db", type=Path, required=True)
    langgraph_start.add_argument("--checkpoint-db", type=Path, required=True)
    langgraph_start.add_argument("--task-id", required=True)

    langgraph_resume = subparsers.add_parser(
        "langgraph-resume",
        help="resume an interrupted LangGraph flow with an explicit decision",
    )
    langgraph_resume.add_argument("--db", type=Path, required=True)
    langgraph_resume.add_argument("--checkpoint-db", type=Path, required=True)
    langgraph_resume.add_argument("--task-id", required=True)
    langgraph_resume.add_argument("--approval-id", required=True)
    langgraph_resume.add_argument(
        "--decision", choices=("approve", "reject"), required=True
    )

    load_test = subparsers.add_parser(
        "load-test",
        help=(
            "run fixed 1/10/50/100-client local synthetic load steps and "
            "save raw JSON"
        ),
    )
    add_load_arguments(load_test)

    serve_health = subparsers.add_parser(
        "serve-health",
        help="serve local health, readiness, and Prometheus text endpoints",
    )
    serve_health.add_argument("--db", type=Path, required=True)
    serve_health.add_argument("--host", default="127.0.0.1")
    serve_health.add_argument("--port", type=int, default=8080)
    return parser


def _run_demo(runtime: ReliableMultiAgentRuntime, task_id: str) -> dict[str, object]:
    try:
        state = runtime.load_state(task_id)
        replayed = runtime.replay_and_verify(task_id)
        return {
            "mode": "existing_task_verified",
            "state": state.to_dict(),
            "replay_revision": replayed.revision,
        }
    except WorkflowNotFound:
        pass

    state = runtime.create_workflow(
        task_id,
        "Demonstrate local auditable multi-agent reliability controls",
    )
    state = runtime.build_plan(task_id, state.revision)
    state = runtime.research_parallel(
        task_id,
        state.revision,
        ["event_sourcing", "idempotency", "human_approval"],
        timeout_seconds=1.0,
    )
    state = runtime.request_approval(
        task_id,
        state.revision,
        "write_audit_record",
        {"record_key": "demo_result", "value": {"status": "local_only"}},
        "demo_write_001",
    )
    assert state.approval is not None
    approval_id = state.approval.approval_id
    state = runtime.grant_approval(task_id, state.revision, approval_id)
    outcome = runtime.execute_tool(
        task_id,
        state.revision,
        "write_audit_record",
        {"record_key": "demo_result", "value": {"status": "local_only"}},
        "demo_write_001",
        approval_id=approval_id,
    )
    state = runtime.review(task_id, outcome.state.revision)
    replayed = runtime.replay_and_verify(task_id)
    return {
        "mode": "new_task_completed",
        "state": state.to_dict(),
        "replay_revision": replayed.revision,
        "event_count": len(runtime.store.list_events(task_id)),
        "effect_count": runtime.store.count_effects(task_id),
        "demo_record_count": runtime.store.count_demo_records(task_id),
    }


def _serialize_langgraph_result(result: dict[str, object]) -> dict[str, object]:
    serialized = {key: value for key, value in result.items() if key != "__interrupt__"}
    interrupts = result.get("__interrupt__", ())
    serialized["interrupts"] = [
        {"id": item.id, "value": item.value} for item in interrupts  # type: ignore[union-attr]
    ]
    return serialized


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "load-test":
        result = run_from_arguments(args)
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        return 0

    if args.command == "serve-health":
        args.db.parent.mkdir(parents=True, exist_ok=True)
        runtime = ReliableMultiAgentRuntime(args.db)
        metrics = MetricRegistry()
        metrics.set_gauge("reliable_multi_agent_runtime_ready", 1)
        server = build_health_server(
            args.host,
            args.port,
            readiness_probe=ReadinessProbe(args.db),
            metrics=metrics,
        )
        print(
            json.dumps(
                {
                    "status": "serving_local_health",
                    "host": args.host,
                    "port": server.server_port,
                    "database": str(args.db),
                },
                ensure_ascii=False,
                sort_keys=True,
            ),
            flush=True,
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:  # pragma: no cover - interactive shutdown
            pass
        finally:
            server.server_close()
            del runtime
        return 0

    runtime = ReliableMultiAgentRuntime(args.db)

    if args.command == "demo":
        result = _run_demo(runtime, args.task_id)
    elif args.command == "langgraph-start":
        request = LangGraphWorkflowRequest(
            task_id=args.task_id,
            goal="Demonstrate durable framework orchestration with local truth",
            queries=("event_sourcing", "idempotency", "human_approval"),
            tool_name="write_audit_record",
            arguments={
                "record_key": "langgraph_demo",
                "value": {"status": "operator_gated_local_only"},
            },
            idempotency_key="langgraph_demo_write_001",
        )
        with LangGraphRuntimeAdapter(runtime, args.checkpoint_db) as adapter:
            result = _serialize_langgraph_result(adapter.start(request))
    elif args.command == "langgraph-resume":
        with LangGraphRuntimeAdapter(runtime, args.checkpoint_db) as adapter:
            result = _serialize_langgraph_result(
                adapter.resume_with_operator_decision(
                    args.task_id,
                    args.approval_id,
                    args.decision == "approve",
                )
            )
    elif args.command == "show":
        result = {"state": runtime.load_state(args.task_id).to_dict()}
    elif args.command == "verify":
        state = runtime.replay_and_verify(args.task_id)
        result = {
            "verified": True,
            "task_id": state.task_id,
            "revision": state.revision,
            "state_hash_input": json.loads(canonical_json(state.to_dict())),
        }
    else:  # pragma: no cover - argparse rejects this path
        raise AssertionError(args.command)

    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
