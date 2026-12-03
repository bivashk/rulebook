import argparse
import json
import time
from pathlib import Path

import httpx
import uvicorn

from regqa.agent_eval import evaluate_agent
from regqa.db import close_pool, connection, publication_transaction
from regqa.embeddings import download_model, embed_pending, index_status
from regqa.evaluate import evaluate
from regqa.ingest import ingest
from regqa.job_board import refresh_board
from regqa.migrate import migrate
from regqa.placements import evaluate_matches, refresh_jobs
from regqa.updates import scan_circulars


def main():
    parser = argparse.ArgumentParser(description="Rulebook document lookup")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="Apply checksummed database schema")
    demo = commands.add_parser("demo", help="Load explicitly synthetic demonstration documents")
    demo.add_argument("--manifest", type=Path, default=Path("examples/demo.json"))
    demo.add_argument("--skip-embeddings", action="store_true")
    imp = commands.add_parser("ingest", help="Import a hash-pinned PDF collection manifest")
    imp.add_argument("manifest", type=Path)
    imp.add_argument("--ocr", action="store_true")
    imp.add_argument("--skip-embeddings", action="store_true")
    commands.add_parser("download-model", help="Download the pinned local embedding model")
    embed = commands.add_parser("embed", help="Resume indexing missing or changed embeddings")
    embed.add_argument("--corpus")
    embed.add_argument("--batch-size", type=int, default=32)
    ev = commands.add_parser("evaluate", help="Compare scoped lookup to an unfiltered baseline")
    ev.add_argument("--cases", type=Path, default=Path("evaluation/cases.json"))
    ev.add_argument("--output", type=Path, default=Path("evaluation/results.json"))
    ev.add_argument("--retrieval", choices=("lexical", "semantic", "hybrid"), default="hybrid")
    commands.add_parser("status", help="Show collection coverage and anonymous feedback counts")
    watch = commands.add_parser("watch", help="Stage new or changed institute circular PDFs")
    watch.add_argument("--interval", type=int, help="Poll every N seconds (minimum 60)")
    commands.add_parser("review-queue", help="List observations awaiting a matching source import")
    publish = commands.add_parser(
        "publish", help="Atomically publish reviewed manifest and vectors"
    )
    publish.add_argument("manifest", type=Path)
    jobs = commands.add_parser("refresh-jobs", help="Replace a placement catalog atomically")
    jobs.add_argument("catalog", type=Path)
    board = commands.add_parser("sync-board", help="Refresh a public Greenhouse board")
    board.add_argument("board")
    board.add_argument("--interval", type=int, help="Repeat every N seconds (minimum 60)")
    agent_eval = commands.add_parser(
        "evaluate-agent", help="Replay labeled multi-turn conversations"
    )
    agent_eval.add_argument("--cases", type=Path, default=Path("evaluation/agent.json"))
    agent_eval.add_argument("--output", type=Path)
    matches = commands.add_parser("evaluate-matches", help="Score ranked placement results")
    matches.add_argument("--cases", type=Path, default=Path("evaluation/placements.json"))
    serve = commands.add_parser("serve")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    try:
        if args.command == "migrate":
            migrate()
            print("Schema ready")
        elif args.command in ("demo", "ingest"):
            result = ingest(args.manifest, allow_ocr=getattr(args, "ocr", False))
            if not args.skip_embeddings:
                result["embeddings"] = embed_pending(result["corpus"])
            print(json.dumps(result))
        elif args.command == "download-model":
            print(download_model())
        elif args.command == "embed":
            print(json.dumps(embed_pending(args.corpus, batch_size=args.batch_size)))
        elif args.command == "evaluate":
            report = evaluate(args.cases, args.output, retrieval=args.retrieval)
            print(json.dumps(report["metrics"], indent=2))
        elif args.command == "status":
            embeddings = index_status()
            with connection() as conn:
                print(
                    json.dumps(
                        {
                            "embeddings": embeddings,
                            "collections": conn.execute(
                                "SELECT * FROM corpus ORDER BY id"
                            ).fetchall(),
                            "queries": conn.execute(
                                "SELECT corpus_id,status,count(*) FROM query_event "
                                "GROUP BY corpus_id,status"
                            ).fetchall(),
                            "feedback": conn.execute(
                                "SELECT category,count(*) FROM feedback GROUP BY category"
                            ).fetchall(),
                        },
                        indent=2,
                    )
                )
        elif args.command in ("watch", "sync-board"):
            if args.interval is not None and args.interval < 60:
                parser.error("--interval must be at least 60 seconds")
            while True:
                try:
                    report = (
                        scan_circulars() if args.command == "watch" else refresh_board(args.board)
                    )
                except (httpx.HTTPError, KeyError, ValueError) as exc:
                    report = {"failed": [str(exc)]}
                print(json.dumps(report), flush=True)
                if args.interval is None:
                    if report.get("failed"):
                        raise SystemExit(1)
                    break
                time.sleep(args.interval)
        elif args.command == "review-queue":
            with connection() as conn:
                rows = conn.execute("""SELECT o.* FROM circular_observation o WHERE NOT EXISTS
                    (SELECT 1 FROM source_document s WHERE s.url=o.url AND s.sha256=o.sha256)
                    ORDER BY o.observed_at, o.url""").fetchall()
            print(json.dumps(rows, default=str, indent=2))
        elif args.command == "publish":
            with publication_transaction():
                result = ingest(args.manifest)
                result["index"] = embed_pending(result["corpus"], reuse=True)
            print(json.dumps(result))
        elif args.command == "refresh-jobs":
            print(json.dumps(refresh_jobs(args.catalog)))
        elif args.command == "evaluate-agent":
            report = evaluate_agent(args.cases)
            if args.output:
                args.output.write_text(json.dumps(report, indent=2) + "\n")
            print(json.dumps(report, indent=2))
            if report["passed"] < report["total"]:
                raise SystemExit(1)
        elif args.command == "evaluate-matches":
            report = evaluate_matches(args.cases)
            print(json.dumps(report, indent=2))
            if report["passed"] != report["cases"]:
                raise SystemExit(1)
        elif args.command == "serve":
            uvicorn.run("regqa.api:app", host=args.host, port=args.port, access_log=False)
    finally:
        close_pool()


if __name__ == "__main__":
    main()
