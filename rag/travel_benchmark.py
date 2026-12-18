"""Offline labels for the route API, independent of the course benchmark."""
import argparse
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import mean

from recommendations import RULES, recommend
from server import HERE, Index, generate, local_model, snapshot

NOW = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)
LABELS = HERE.parent / "benchmark" / "travel.json"


def evaluate(index, case, baseline, llm):
    messages = [dict(role="user", content=text) for text in case["messages"]]
    now = NOW
    checks = {}
    if case.get("fixture") == "stale":
        now += timedelta(days=8)
    if case.get("fixture") == "changed":
        rule = RULES["paris-0"]
        checks[rule["url"]] = (rule["digest"], NOW.isoformat(), True)
    answer = None if baseline else recommend(index, messages, now=now, checks=checks)
    if answer is None:
        answer = index.ask(messages, now=now)
        if llm:
            answer = generate(answer, messages[-1]["content"])
    hits = answer["hits"][:5]
    expected = set(case["relevant"])
    sources = {s["id"] for s in answer["sources"] if s.get("url", "").startswith("https://")}
    row = dict(id=case["id"], hits=hits, mode=answer.get("mode", "extractive"), reply=answer["reply"])
    if expected:
        row["recall_at_5"] = len(expected.intersection(hits)) / len(expected)
        row["rr"] = next((1/i for i, key in enumerate(hits, 1) if key in expected), 0)
        row["sourced"] = expected <= sources
        row["correct"] = row["sourced"] and case["fact"] in answer["reply"]
        if "status" in case:
            row["correct"] &= any(card["visit"]["status"] == case["status"] and
                                  expected.intersection(s["id"] for s in card["sources"])
                                  for card in answer.get("places", []))
    else:
        row["rejected"] = answer["status"] == "insufficient" and not sources and case["fact"] in row["reply"]
    return row


def run(llm=False):
    docs = snapshot()
    index = Index(docs)
    cases = json.loads(LABELS.read_bytes())
    digest = hashlib.sha256(json.dumps(docs, sort_keys=True).encode())
    for path in (HERE / "hours.json", HERE / "stops.json", LABELS):
        digest.update(path.read_text(encoding="utf-8").encode())
    report = dict(snapshot=digest.hexdigest(), now=NOW.isoformat(),
                  model=os.environ["RAG_MODEL"] if llm else None)
    for name in ("baseline", "cards"):
        rows = [evaluate(index, case, name == "baseline", llm) for case in cases]
        metrics = {key: round(mean(row[key] for row in rows if key in row), 4)
                   for key in ("recall_at_5", "rr", "correct", "sourced", "rejected")}
        metrics["mrr"] = metrics.pop("rr")
        generated = [r for r in rows if r["mode"] in ("llm", "llm-extractive", "extractive-fallback")]
        metrics["fallback_rate"] = mean(r["mode"] == "extractive-fallback" for r in generated) if generated else None
        report[name] = dict(metrics=metrics, cases=rows)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path)
    parser.add_argument("--llm", action="store_true")
    parser.add_argument("--gguf", type=Path, help="Run a local GGUF model for this evaluation")
    parser.add_argument("--llama-server", default="llama-server")
    args = parser.parse_args()
    if args.llm and not args.gguf and not os.getenv("RAG_MODEL"):
        parser.error("--llm requires RAG_MODEL")
    with local_model(args.gguf, args.llama_server):
        report = run(args.llm or bool(args.gguf))
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(report["snapshot"])
    for mode in ("baseline", "cards"):
        print(mode, report[mode]["metrics"])
        for row in report[mode]["cases"]:
            if mode == "cards" and not row.get("correct", row.get("rejected")):
                print(row)
