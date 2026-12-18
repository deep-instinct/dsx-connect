#!/usr/bin/env python3
"""Gateway-upload benchmark for DSX-Connect v2.

Generates a deterministic corpus, uploads it through the file-gateway
scan-only path (POST /api/v1/files/transfers), polls job progress, and
reports throughput/latency evidence in the same shape as
benchmark_v2_job.py so runs can be compared across worker configurations.

Requires the target deployment to have gateway.uploadCache enabled with a
volume shared between the API and scan workers.

Example (perf namespace):
    kubectl -n dsx-connect-perf port-forward svc/dsx-connect-api 8091:8091 &
    .venv/bin/python scripts/perf_gateway_benchmark.py \
        --api-base-url http://localhost:8091/api/v1 \
        --files 300 --min-size-kb 32 --max-size-kb 2048 \
        --label baseline-1x1x1 --output-json /tmp/perf-baseline.json
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

TERMINAL_STATES = {"completed", "failed", "cancelled"}
EICAR = (
    b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
)
LATENCY_KEYS = (
    "reader_elapsed_ms",
    "stream_read_elapsed_ms",
    "scanner_response_wait_elapsed_ms",
    "scanner_engine_elapsed_ms",
    "dsxa_elapsed_ms",
    "request_elapsed_ms",
    "scan_stage_ms",
    "queue_wait_ms",
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def generate_corpus(files: int, min_kb: int, max_kb: int, seed: int, eicar_count: int) -> list[tuple[str, bytes]]:
    rng = random.Random(seed)
    corpus: list[tuple[str, bytes]] = []
    extensions = ["bin", "txt", "dat", "pdf", "zip"]
    for i in range(files):
        if i < eicar_count:
            name = f"eicar-{i:04d}.txt"
            corpus.append((name, EICAR))
            continue
        size = rng.randint(min_kb, max_kb) * 1024
        # Deterministic per-file content so reruns upload identical bytes.
        content = random.Random(f"{seed}:{i}").randbytes(size)
        ext = extensions[i % len(extensions)]
        corpus.append((f"perf-{i:05d}.{ext}", content))
    return corpus


def upload_corpus(client: httpx.Client, base_url: str, corpus: list[tuple[str, bytes]]) -> dict[str, Any]:
    files = [
        ("files", (name, content, "application/octet-stream"))
        for name, content in corpus
    ]
    data = {"destination_id": "", "destination_path": "", "metadata": json.dumps({"source": "perf_harness"})}
    resp = client.post(f"{base_url}/files/transfers", data=data, files=files, timeout=600.0)
    resp.raise_for_status()
    return resp.json()


def get_progress(client: httpx.Client, base_url: str, job_id: str, item_limit: int) -> dict[str, Any]:
    resp = client.get(
        f"{base_url}/execution/jobs/{job_id}/progress",
        params={"item_limit": item_limit},
        timeout=60.0,
    )
    resp.raise_for_status()
    return resp.json()


def get_job(client: httpx.Client, base_url: str, job_id: str) -> dict[str, Any]:
    resp = client.get(f"{base_url}/execution/jobs/{job_id}", timeout=60.0)
    resp.raise_for_status()
    return resp.json()


def true_pipeline_seconds(job: dict[str, Any], items: list[dict[str, Any]]) -> float | None:
    """Job created_at -> last item completed_at.

    Progress `elapsed_seconds` is measured to job.completed_at, which for
    scan-only jobs is only stamped when a progress poll lazily refreshes the
    parent — so it includes up to one poll interval of phantom tail time.
    """
    from datetime import datetime

    def parse(ts: Any) -> datetime | None:
        if not ts:
            return None
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))

    created = parse(job.get("created_at"))
    completions = [parse(i.get("completed_at")) for i in items]
    completions = [c for c in completions if c is not None]
    if created is None or not completions:
        return None
    return max(0.0, (max(completions) - created).total_seconds())


def get_items(client: httpx.Client, base_url: str, job_id: str, limit: int) -> list[dict[str, Any]]:
    resp = client.get(
        f"{base_url}/execution/jobs/{job_id}/items",
        params={"limit": limit},
        timeout=120.0,
    )
    resp.raise_for_status()
    payload = resp.json()
    return payload if isinstance(payload, list) else []


def summarize_progress(progress: dict[str, Any]) -> dict[str, Any]:
    throughput = progress.get("throughput") if isinstance(progress.get("throughput"), dict) else {}
    total_window = throughput.get("total") if isinstance(throughput.get("total"), dict) else {}
    summary = progress.get("item_summary") if isinstance(progress.get("item_summary"), dict) else {}
    return {
        "job_id": progress.get("job_id"),
        "state": progress.get("state"),
        "total_items": progress.get("total_items"),
        "terminal_items": progress.get("terminal_items"),
        "percent_complete": progress.get("percent_complete"),
        "completed_items": summary.get("completed"),
        "failed_items": summary.get("failed"),
        "cancelled_items": summary.get("cancelled"),
        "elapsed_seconds": progress.get("elapsed_seconds"),
        "items_per_second": total_window.get("items_per_second"),
        "latency": progress.get("latency"),
        "bottleneck_hints": progress.get("bottleneck_hints"),
    }


def latency_pair(progress: dict[str, Any], key: str) -> str:
    latency = progress.get("latency") if isinstance(progress.get("latency"), dict) else {}
    summary = latency.get(key) if isinstance(latency.get(key), dict) else {}
    avg = summary.get("avg_ms")
    p95 = summary.get("p95_ms")
    if avg is None and p95 is None:
        return ""
    return f"{avg or ''}/{p95 or ''}"


def verdict_counts(items: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        scan_stage = item.get("scan_stage") if isinstance(item.get("scan_stage"), dict) else {}
        result = scan_stage.get("result") if isinstance(scan_stage.get("result"), dict) else {}
        verdict = result.get("verdict") or "unknown"
        counts[verdict] = counts.get(verdict, 0) + 1
    return counts


def poll_until_done(
    client: httpx.Client,
    base_url: str,
    job_id: str,
    *,
    poll_interval: float,
    timeout: float,
    item_limit: int,
    verbose: bool,
) -> list[dict[str, Any]]:
    deadline = time.time() + timeout
    samples: list[dict[str, Any]] = []
    while True:
        progress = get_progress(client, base_url, job_id, item_limit)
        samples.append(progress)
        if verbose:
            s = summarize_progress(progress)
            print(json.dumps({"event": "progress", "observed_at": utc_now_iso(), **s}), flush=True)
        total = int(progress.get("total_items") or 0)
        terminal = int(progress.get("terminal_items") or 0)
        state = str(progress.get("state") or "")
        if (total > 0 and terminal >= total) or state in TERMINAL_STATES:
            return samples
        if time.time() >= deadline:
            raise SystemExit(f"timed out waiting for job {job_id}; last={json.dumps(summarize_progress(progress))}")
        time.sleep(poll_interval)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--api-base-url", required=True, help="e.g. http://localhost:8091/api/v1")
    p.add_argument("--label", default="gateway-benchmark")
    p.add_argument("--files", type=int, default=200)
    p.add_argument("--min-size-kb", type=int, default=32)
    p.add_argument("--max-size-kb", type=int, default=2048)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--eicar-count", type=int, default=3, help="Number of EICAR test files to include")
    p.add_argument("--poll-interval-seconds", type=float, default=5.0)
    p.add_argument("--timeout-seconds", type=float, default=7200.0)
    p.add_argument("--progress-item-limit", type=int, default=5000)
    p.add_argument("--items-limit", type=int, default=5000, help="Items fetched at end for verdict counts; 0 skips")
    p.add_argument("--request-timeout-seconds", type=float, default=900.0)
    p.add_argument("--quiet", action="store_true")
    p.add_argument("--output-json", type=Path)
    p.add_argument("--append-jsonl", type=Path, help="Append one result line to this JSONL file")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    corpus = generate_corpus(args.files, args.min_size_kb, args.max_size_kb, args.seed, args.eicar_count)
    total_bytes = sum(len(c) for _, c in corpus)
    print(json.dumps({
        "event": "corpus",
        "files": len(corpus),
        "bytes": total_bytes,
        "seed": args.seed,
        "min_size_kb": args.min_size_kb,
        "max_size_kb": args.max_size_kb,
        "eicar_count": args.eicar_count,
    }), flush=True)

    with httpx.Client(timeout=args.request_timeout_seconds) as client:
        t0 = time.monotonic()
        transfer = upload_corpus(client, args.api_base_url, corpus)
        upload_seconds = time.monotonic() - t0
        job_id = transfer.get("job_id") or (transfer.get("job") or {}).get("job_id")
        if not job_id:
            raise SystemExit(f"no job_id in transfer response: {json.dumps(transfer)[:2000]}")
        print(json.dumps({
            "event": "submitted",
            "job_id": job_id,
            "transfer_id": transfer.get("transfer_id"),
            "submitted_files": transfer.get("submitted_files"),
            "upload_seconds": round(upload_seconds, 2),
            "mode": transfer.get("mode"),
        }), flush=True)

        samples = poll_until_done(
            client, args.api_base_url, job_id,
            poll_interval=args.poll_interval_seconds,
            timeout=args.timeout_seconds,
            item_limit=args.progress_item_limit,
            verbose=not args.quiet,
        )
        final_progress = samples[-1]
        items = get_items(client, args.api_base_url, job_id, args.items_limit) if args.items_limit > 0 else []
        job_record = get_job(client, args.api_base_url, job_id)

    true_elapsed = true_pipeline_seconds(job_record, items)
    terminal_items = sum(
        1 for i in items if i.get("state") in {"completed", "failed", "cancelled"}
    )
    result = {
        "label": args.label,
        "job_id": job_id,
        "transfer_id": transfer.get("transfer_id"),
        "mode": transfer.get("mode"),
        "corpus": {
            "files": len(corpus),
            "bytes": total_bytes,
            "seed": args.seed,
            "min_size_kb": args.min_size_kb,
            "max_size_kb": args.max_size_kb,
            "eicar_count": args.eicar_count,
            "upload_seconds": round(upload_seconds, 2),
        },
        "final": summarize_progress(final_progress),
        "job_created_at": job_record.get("created_at"),
        "job_completed_at": job_record.get("completed_at"),
        "true_pipeline_seconds": true_elapsed,
        "true_items_per_second": (
            round(terminal_items / true_elapsed, 3)
            if true_elapsed and terminal_items
            else None
        ),
        "verdicts": verdict_counts(items),
        "observed_at": utc_now_iso(),
        "markdown_header": (
            "| Label | Job | Files | Elapsed s | Files/s | "
            "Reader avg/p95 ms | Stream avg/p95 ms | DSXA avg/p95 ms | Engine avg/p95 ms | Failures |"
        ),
        "markdown_separator": "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    }
    s = result["final"]
    failures = int(s.get("failed_items") or 0) + int(s.get("cancelled_items") or 0)
    result["markdown_row"] = (
        f"| {args.label} | `{job_id[:12]}` | `{s.get('total_items')}` | `{s.get('elapsed_seconds')}` | "
        f"`{s.get('items_per_second') or ''}` | `{latency_pair(final_progress, 'reader_elapsed_ms')}` | "
        f"`{latency_pair(final_progress, 'stream_read_elapsed_ms')}` | "
        f"`{latency_pair(final_progress, 'dsxa_elapsed_ms')}` | "
        f"`{latency_pair(final_progress, 'scanner_engine_elapsed_ms')}` | `{failures}` |"
    )
    line = json.dumps({"event": "benchmark_result", **result}, indent=2)
    print(line)
    if args.output_json:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    if args.append_jsonl:
        args.append_jsonl.parent.mkdir(parents=True, exist_ok=True)
        with args.append_jsonl.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(result, sort_keys=True) + "\n")
    print(result["markdown_header"])
    print(result["markdown_separator"])
    print(result["markdown_row"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
