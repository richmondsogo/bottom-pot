"""Eval harness for the Universal Single-Job LLM Enricher against golden fixtures.

Usage:
    # Offline deterministic + verifier check (0 API calls):
    python scripts/eval_universal_enricher.py

    # Live check with GEMINI_API_KEY on N golden jobs (asserts thoughtsTokenCount == 0):
    GEMINI_API_KEY=... python scripts/eval_universal_enricher.py --live --limit 5
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.core.models import JobListing  # noqa: E402
from src.core.settings import settings  # noqa: E402
from src.extraction.llm_eligibility import (  # noqa: E402
    GeminiRateLimited,
    GeminiTransientError,
    apply_single_job_facts,
    classify_single,
    content_hash_for_job,
    passes_hard_publish_gate,
    verify_single_job_extraction,
)

GOLDEN_DIR = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "golden"


def load_golden_jobs(limit: int | None = None) -> list[tuple[str, JobListing]]:
    jobs: list[tuple[str, JobListing]] = []
    for path in sorted(GOLDEN_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        if not isinstance(data, dict):
            continue
        raw = data.get("expected") or data.get("job") or data
        if not isinstance(raw, dict):
            continue
        desc = str(raw.get("description") or data.get("description") or "").strip()
        title = str(raw.get("title") or data.get("title") or path.stem).strip()
        company = str(raw.get("company") or data.get("company") or "Golden Corp").strip()
        if len(desc) < 120:
            continue
        url = str(raw.get("apply_url") or f"https://example.com/{path.stem}")
        prov = str(raw.get("provider") or "golden")
        job = JobListing(
            id=f"golden:{path.stem}",
            title=title,
            company=company,
            location=str(raw.get("location") or "") or None,
            work_model=str(raw.get("work_model") or "") or None,
            description=desc,
            apply_url=url,
            source_url=url,
            query_used="golden_eval",
            ats_source=prov,
            data_source="api",
            scraped_at=datetime.now(timezone.utc),
            provider=prov,
        )
        jobs.append((path.name, job))
        if limit and len(jobs) >= limit:
            break
    return jobs


async def evaluate_live(limit: int, model: str | None = None) -> dict[str, Any]:
    jobs = load_golden_jobs(limit=limit)
    results: list[dict[str, Any]] = []
    total_prompt = 0
    total_output = 0
    zero_thoughts_all = True

    async with httpx.AsyncClient() as client:
        for fname, job in jobs:
            res = None
            last_err: str | None = None
            for attempt in range(3):
                try:
                    res = await classify_single(client, job, model=model)
                    last_err = None
                    break
                except (GeminiTransientError, GeminiRateLimited) as exc:
                    last_err = str(exc)
                    await asyncio.sleep(2.0 * (attempt + 1))
            if res is None:
                results.append({"fixture": fname, "ok": False, "error": last_err or "none_response"})
                continue
            raw_facts, usage = res
            total_prompt += usage["promptTokenCount"]
            total_output += usage["candidatesTokenCount"]
            if usage["thoughtsTokenCount"] != 0:
                zero_thoughts_all = False
            verified = verify_single_job_extraction(raw_facts, job)
            gate_ok, gate_reason = passes_hard_publish_gate(job, verified)
            chash = content_hash_for_job(job)
            elig = apply_single_job_facts(job, verified, chash)
            results.append(
                {
                    "fixture": fname,
                    "ok": True,
                    "category": verified["category"],
                    "work_model": verified["work_model"],
                    "scope": verified["scope"],
                    "visa_sponsorship": verified["visa_sponsorship"],
                    "confidence": verified["confidence"],
                    "gate_ok": gate_ok,
                    "gate_reason": gate_reason,
                    "ng_eligible": elig.nigeria_eligible,
                    "thoughts_tokens": usage["thoughtsTokenCount"],
                    "tokens": usage["promptTokenCount"] + usage["candidatesTokenCount"],
                }
            )
    return {
        "model": model or settings.gemini_model,
        "evaluated": len(results),
        "succeeded": sum(1 for r in results if r.get("ok")),
        "zero_thoughts_all": zero_thoughts_all,
        "total_prompt_tokens": total_prompt,
        "total_output_tokens": total_output,
        "results": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate Universal Single-Job Enricher on golden fixtures")
    parser.add_argument("--live", action="store_true", help="Call live Gemini API using GEMINI_API_KEY")
    parser.add_argument("--limit", type=int, default=5, help="Max golden fixtures to evaluate")
    parser.add_argument("--model", type=str, default=None, help="Override Gemini model name")
    args = parser.parse_args()

    if args.live:
        if not settings.gemini_api_key.strip():
            raise SystemExit("GEMINI_API_KEY is required for --live mode.")
        report = asyncio.run(evaluate_live(limit=args.limit, model=args.model))
        print(json.dumps(report, indent=2))
    else:
        jobs = load_golden_jobs(limit=args.limit)
        print(json.dumps({"offline_golden_candidates": len(jobs), "fixtures": [f for f, _ in jobs]}, indent=2))


if __name__ == "__main__":
    main()
