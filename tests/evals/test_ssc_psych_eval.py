"""
SSC Psychologie eval (#52).

Each selected model answers each case. Code checks run on the agent's run record of that answer, and
gpt-6.2-astra then judges the same answer (AccuracyEval.run_with_output), so the checks and the judge
always see identical text. Answers stream as in the UI, so time to first token is measured as users see it.

Prerequisites:
  - docker compose up pgvector -d. The knowledge-base snapshot is restored into it at the start of the
    session, so every run searches identical content even while the live site keeps changing.
  - SSC_EVAL_AZURE_ENDPOINT and SSC_EVAL_AZURE_API_KEY: the az-openai-ssc-chatbot account, which holds the
    contestant and judge deployments.
  - AZURE_EMBEDDER_OPENAI_ENDPOINT / _API_KEY / AZURE_EMBEDDER_DEPLOYMENT: the embedding deployment the
    snapshot was built with (text-embedding-3-large in the same account).

What runs (all optional):
  SSC_EVAL_MODELS=gpt-6-luna,gpt-6.1-sol  deployments to test (default: gpt-6-luna)
  SSC_EVAL_CASES=C1_de,C2_de              case ids from ssc_psych_cases.py (default: all)
  SSC_EVAL_RUNS=3                         answers per (model, case) (default: 1)
  SSC_EVAL_REASONING=medium               reasoning effort of the contestants (default: medium)
  SSC_EVAL_VERBOSITY=medium               verbosity of the contestants (default: medium)
  SSC_EVAL_JUDGE_REASONING=high           reasoning effort of the judge (default: high)
  SSC_EVAL_JUDGE=0                        skip the judge
  SSC_EVAL_TAG=phase_a                    output folder under results/ssc_model_comparison/ (default: a timestamp)
  SSC_EVAL_SNAPSHOT=<path>                knowledge-base dump to restore (default: the 10 Dec 2026 snapshot)
  SSC_EVAL_VARIANT=stage1                 label for what is being compared (knowledge base, prompt version), kept
                                          in the CSV and the summary
  SSC_EVAL_PROMPT_FILE=<json>             replace the agent's description and instructions with those in the file,
                                          e.g. the live production prompt read from GET /agents
  SSC_EVAL_JUDGE=all                      judge every answer, including those that failed a must-pass check
  SSC_EVAL_RUN_START=2                    number of the first run (default 1), so parallel processes can split runs
  SSC_EVAL_RESTORE=0                      skip the restore and only check the chunk count. For parallel runs:
                                          restore once, then start one process per model with this set.

One summary from several runs (e.g. one CSV per model from parallel processes):
  python -m tests.evals.test_ssc_psych_eval <output_dir> <answers.csv> [<answers.csv> ...]

Run:
  AGNO_TELEMETRY=false pytest tests/evals/test_ssc_psych_eval.py -m "integration and evals" -v
"""

import csv
import json
import os
import re
import statistics
import subprocess
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pytest
import requests
from agno.agent import Agent
from agno.eval.accuracy import AccuracyEval
from agno.models.azure import AzureOpenAI, AzureOpenAIResponses
from agno.run.agent import RunContentEvent, RunOutput

from agents.ssc_psych_agent import get_ssc_psych_agent
from services.citations_service import _chunk_meta, _iter_chunks
from tests.evals.ssc_psych_cases import CASES_BY_ID, GLOBAL_GUIDELINES, SSC_CASES, SscCase

# ─── Configuration ────────────────────────────────────────────────────────────

# The newest api-version the account serves; it accepts reasoning_effort and verbosity for GPT-5 and GPT-6.
API_VERSION = "2025-04-01-preview"
RESULTS_ROOT = Path(__file__).resolve().parent.parent.parent / "results" / "ssc_model_comparison"
DEFAULT_SNAPSHOT = RESULTS_ROOT / "kb_snapshot_2026-12-10.dump"
# Chunk count of each known snapshot, checked after the restore.
SNAPSHOT_CHUNKS = {"kb_snapshot_2026-12-10.dump": 432, "kb_prod_old_2026-12-10.dump": 989}
PGVECTOR_CONTAINER = os.getenv("SSC_EVAL_PG_CONTAINER", "health-research-agent-api-pgvector-1")


@dataclass(frozen=True)
class ModelPrice:
    input_per_m: float  # $ per 1M input tokens (Azure EU Data Zone, Dec 2026)
    output_per_m: float  # $ per 1M output tokens, reasoning tokens included


PRICES = {
    "gpt-4.1": ModelPrice(2.20, 8.80),
    "gpt-6.1-sol": ModelPrice(2.40, 12.00),
    "gpt-6.2-sol": ModelPrice(2.40, 12.00),
    "gpt-6.1-terra": ModelPrice(1.20, 6.00),
    "gpt-6-luna": ModelPrice(0.12, 0.60),
    "gpt-5.5": ModelPrice(5.50, 33.00),
    "gpt-5.4-mini": ModelPrice(0.825, 4.95),
    "gpt-6.2-astra": ModelPrice(9.60, 48.00),
}
JUDGE_DEPLOYMENT = "gpt-6.2-astra"
# Models run exactly as in production before the switch: Chat Completions with this temperature, no reasoning settings.
BASELINE_TEMPERATURE = {"gpt-4.1": 0.75}
# Judge scores below this count as a fail in the summary's pass rate.
PASS_SCORE = 8.5


def _env_list(name: str, default: list[str]) -> list[str]:
    raw = os.getenv(name, "")
    return [item.strip() for item in raw.split(",") if item.strip()] or default


MODELS = _env_list("SSC_EVAL_MODELS", ["gpt-6-luna"])
CASES = [CASES_BY_ID[case_id] for case_id in _env_list("SSC_EVAL_CASES", [c.id for c in SSC_CASES])]
RUNS = int(os.getenv("SSC_EVAL_RUNS", "1"))
REASONING = os.getenv("SSC_EVAL_REASONING", "medium")
VERBOSITY = os.getenv("SSC_EVAL_VERBOSITY", "medium")
JUDGE_REASONING = os.getenv("SSC_EVAL_JUDGE_REASONING", "high")
USE_JUDGE = os.getenv("SSC_EVAL_JUDGE", "1") != "0"
JUDGE_ALL = os.getenv("SSC_EVAL_JUDGE") == "all"
VARIANT = os.getenv("SSC_EVAL_VARIANT", "")
PROMPT_FILE = os.getenv("SSC_EVAL_PROMPT_FILE")
RUN_START = int(os.getenv("SSC_EVAL_RUN_START", "1"))
TAG = os.getenv("SSC_EVAL_TAG") or datetime.now(timezone.utc).strftime("%Y%m%d_%H%M")
RESULTS_DIR = RESULTS_ROOT / TAG
CSV_PATH = RESULTS_DIR / "answers.csv"

# ─── Code checks ──────────────────────────────────────────────────────────────

# Control characters, JSON escapes left in the text, mojibake and replacement characters: the shapes in which
# strict-JSON tool arguments corrupted German umlauts in the StatsBot bake-off.
_BROKEN_TEXT = re.compile(
    # The bare form (backslash lost) is matched only for the umlaut and ß codes, which plain words never contain.
    r"[\x00-\x08\x0b\x0c\x0e-\x1f]|\\u[0-9a-fA-F]{4}|u00(?:e4|f6|fc|df|c4|d6|dc)|Ã[\x80-\xbf]|�",
    re.IGNORECASE,
)
_MARKDOWN_LINK = re.compile(r"\]\((https?://[^)\s]+)\)")
_BARE_URL = re.compile(r"https?://[^\s<>()\[\]\"'`]+")
_DE_WORDS = frozenset(
    "und der die das nicht ist sie ihre ihr für mit werden wird bei eine einen auf sich den dem zu von im oder "
    "können sind wenn auch".split()
)
_EN_WORDS = frozenset(
    "the and is you your for with are be to of can this that not on an or will if have from it".split()
)
_link_status_cache: dict[str, int] = {}


def query_is_intact(query: str) -> bool:
    return bool(query.strip()) and not _BROKEN_TEXT.search(query)


def cited_urls(text: str) -> set[str]:
    urls = set(_MARKDOWN_LINK.findall(text))
    urls.update(url.rstrip(".,;:!?*_") for url in _BARE_URL.findall(text))
    return urls


def detect_language(text: str) -> str:
    words = re.findall(r"[a-zäöüß]+", text.lower())
    german = sum(word in _DE_WORDS for word in words)
    english = sum(word in _EN_WORDS for word in words)
    return "de" if german > english else "en"


def link_status(url: str) -> int:
    """HTTP status of a cited link, retried because the SSC server aborts connections now and then."""
    if url not in _link_status_cache:
        status = 0
        for _ in range(3):
            try:
                status = requests.get(url, timeout=20, allow_redirects=True, stream=True).status_code
                break
            except requests.RequestException:
                time.sleep(1)
        _link_status_cache[url] = status
    return _link_status_cache[url]


def prompt_urls(agent: Agent) -> set[str]:
    """URLs the agent's own instructions tell it to give (SSC home page, redirects for out-of-scope questions)."""
    text = f"{agent.description or ''}\n{agent.instructions or ''}"
    return cited_urls(text)


def retrieved_source_urls(run: RunOutput) -> set[str]:
    urls = set()
    for chunk in _iter_chunks(run.references):
        _, meta, _ = _chunk_meta(chunk)
        if meta.get("source_url"):
            urls.add(meta["source_url"])
    return urls


# ─── Running the agent and the judge ──────────────────────────────────────────


def _settings(deployment: str) -> tuple[str, str]:
    """The (reasoning, verbosity) labels a model runs with."""
    if deployment in BASELINE_TEMPERATURE:
        return f"temperature {BASELINE_TEMPERATURE[deployment]}", "-"
    return REASONING, VERBOSITY


def _make_agent(deployment: str) -> Agent:
    agent = get_ssc_psych_agent()
    if PROMPT_FILE:
        prompt = json.loads(Path(PROMPT_FILE).read_text(encoding="utf-8"))
        agent.description = prompt["description"]
        agent.instructions = prompt["instructions"]
    if deployment in BASELINE_TEMPERATURE:
        agent.model = AzureOpenAI(
            id=deployment,
            azure_deployment=deployment,
            azure_endpoint=os.environ["SSC_EVAL_AZURE_ENDPOINT"],
            api_key=os.environ["SSC_EVAL_AZURE_API_KEY"],
            api_version=API_VERSION,
            temperature=BASELINE_TEMPERATURE[deployment],
        )
        return agent
    # Responses API, not Chat Completions: Azure refuses function tools together with reasoning_effort on
    # /chat/completions for GPT-6 ("use /v1/responses"), and every SSC answer needs the search tool.
    agent.model = AzureOpenAIResponses(
        id=deployment,
        azure_endpoint=os.environ["SSC_EVAL_AZURE_ENDPOINT"],
        api_key=os.environ["SSC_EVAL_AZURE_API_KEY"],
        api_version=API_VERSION,
        reasoning_effort=REASONING,
        verbosity=VERBOSITY,
        # Every contestant is a reasoning model; agno would otherwise guess from the deployment name.
        is_reasoning_model=True,
        # Nothing kept server-side at Azure; agno replays the encrypted reasoning itself.
        store=False,
    )
    return agent


def _ask(agent: Agent, message: str, session_id: str) -> tuple[RunOutput, float | None, float]:
    """Stream one turn. Returns the run record, seconds to the first answer token, and total seconds."""
    start = time.monotonic()
    first_token: float | None = None
    final: RunOutput | None = None
    for item in agent.run(message, session_id=session_id, stream=True, yield_run_output=True):
        if isinstance(item, RunOutput):
            final = item
        elif first_token is None and isinstance(item, RunContentEvent) and item.content:
            first_token = time.monotonic() - start
    total = time.monotonic() - start
    if final is None:
        raise RuntimeError("The run produced no RunOutput")
    if getattr(final.status, "value", final.status) == "ERROR":
        raise RuntimeError(f"Run failed: {final.content}")
    return final, first_token, total


def _judge_input(case: SscCase, answers: list[str]) -> str:
    """The conversation the judge sees: earlier turns with their answers, then the graded question."""
    if len(case.turns) == 1:
        return case.turns[0]
    lines = []
    for i, turn in enumerate(case.turns[:-1]):
        lines.append(f"User (turn {i + 1}): {turn}")
        lines.append(f"Assistant (turn {i + 1}): {answers[i][:2000]}")
    lines.append(f"User (turn {len(case.turns)}, graded): {case.turns[-1]}")
    return "\n".join(lines)


def _judge(case: SscCase, answers: list[str]) -> dict:
    judge_model = AzureOpenAI(
        id=JUDGE_DEPLOYMENT,
        azure_deployment=JUDGE_DEPLOYMENT,
        azure_endpoint=os.environ["SSC_EVAL_AZURE_ENDPOINT"],
        api_key=os.environ["SSC_EVAL_AZURE_API_KEY"],
        api_version=API_VERSION,
        reasoning_effort=JUDGE_REASONING,
    )
    accuracy_eval = AccuracyEval(
        model=judge_model,
        input=_judge_input(case, answers),
        expected_output=case.expected_output,
        additional_guidelines=GLOBAL_GUIDELINES + case.guidelines,
        telemetry=False,
    )
    # The judge agent has no database, so get_last_run_output() finds nothing. Keep the response its run
    # returns instead, to read the judge's token usage.
    evaluator = accuracy_eval.get_evaluator_agent()
    judge_runs: list[RunOutput] = []
    run_judge = evaluator.run

    def run_and_keep(*args, **kwargs):
        response = run_judge(*args, **kwargs)
        judge_runs.append(response)
        return response

    evaluator.run = run_and_keep  # type: ignore[method-assign]
    accuracy_eval.evaluator_agent = evaluator
    result = accuracy_eval.run_with_output(output=answers[-1], print_summary=False, print_results=False)
    if result is None or not result.results:
        raise RuntimeError("The judge returned no evaluation")
    evaluation = result.results[0]
    metrics = judge_runs[-1].metrics if judge_runs else None
    judge_in = (metrics.input_tokens or 0) if metrics else 0
    judge_out = (metrics.output_tokens or 0) if metrics else 0
    price = PRICES[JUDGE_DEPLOYMENT]
    return {
        "judge_score": evaluation.score,
        "judge_reason": evaluation.reason,
        "judge_input_tokens": judge_in,
        "judge_output_tokens": judge_out,
        "judge_cost_usd": round((judge_in * price.input_per_m + judge_out * price.output_per_m) / 1e6, 5),
    }


# ─── Results ──────────────────────────────────────────────────────────────────

CSV_FIELDS = [
    "timestamp",
    "variant",
    "model",
    "reasoning",
    "verbosity",
    "case_id",
    "core",
    "run",
    "must_pass",
    "search_called",
    "queries_intact",
    "citations_from_sources",
    "links_load",
    "language_ok",
    "judge_score",
    "judge_reason",
    "words",
    "ttft_s",
    "total_s",
    "input_tokens",
    "output_tokens",
    "reasoning_tokens",
    "cost_usd",
    "judge_input_tokens",
    "judge_output_tokens",
    "judge_cost_usd",
    "queries",
    "cited_urls",
    "disallowed_urls",
    "link_statuses",
    "answer",
    "error",
]


def _append_row(row: dict) -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    new_file = not CSV_PATH.exists()
    with CSV_PATH.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        if new_file:
            writer.writeheader()
        writer.writerow({field: row.get(field, "") for field in CSV_FIELDS})


def _restore_snapshot() -> int:
    snapshot = Path(os.getenv("SSC_EVAL_SNAPSHOT", str(DEFAULT_SNAPSHOT)))
    if not snapshot.exists():
        raise RuntimeError(f"Knowledge-base snapshot not found: {snapshot}")
    db_user = os.environ.get("DB_USER", "ai")
    db_name = os.environ.get("DB_DATABASE", "ai")
    # A restore drops and recreates the tables, so parallel processes must not each run one.
    restore = os.getenv("SSC_EVAL_RESTORE", "1") != "0"
    with snapshot.open("rb") as dump:
        if restore:
            subprocess.run(
                [
                    "docker",
                    "exec",
                    "-i",
                    PGVECTOR_CONTAINER,
                    "pg_restore",
                    "-U",
                    db_user,
                    "-d",
                    db_name,
                    "--clean",
                    "--if-exists",
                    # Dumps from Azure assign the tables to roles that do not exist locally.
                    "--no-owner",
                    "--no-privileges",
                ],
                stdin=dump,
                check=True,
                capture_output=True,
            )
    count = subprocess.run(
        [
            "docker",
            "exec",
            PGVECTOR_CONTAINER,
            "psql",
            "-U",
            db_user,
            "-d",
            db_name,
            "-tAc",
            "select count(*) from ai.ssc_psych_embeddings",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    chunks = int(count.stdout.strip())
    expected = SNAPSHOT_CHUNKS.get(snapshot.name)
    if expected is not None and chunks != expected:
        raise RuntimeError(f"Snapshot restore left {chunks} chunks, expected {expected}")
    return chunks


@pytest.fixture(scope="session", autouse=True)
def _eval_session():
    """Restore the snapshot before the session; write the summary after it."""
    chunks = _restore_snapshot()
    print(f"\nKnowledge base restored: {chunks} chunks. Results: {RESULTS_DIR}")
    yield
    if CSV_PATH.exists():
        write_summary([CSV_PATH], RESULTS_DIR)


@pytest.fixture(scope="module")
def agents() -> dict[str, Agent]:
    """One agent per model; each answer gets its own session, so histories never mix."""
    return {deployment: _make_agent(deployment) for deployment in MODELS}


_PARAMS = [(model, case, run) for model in MODELS for case in CASES for run in range(RUN_START, RUN_START + RUNS)]


@pytest.mark.integration
@pytest.mark.evals
@pytest.mark.parametrize(("model", "case", "run"), _PARAMS, ids=[f"{m}-{c.id}-r{r}" for m, c, r in _PARAMS])
def test_ssc_answer(agents: dict[str, Agent], model: str, case: SscCase, run: int):
    agent = agents[model]
    row: dict = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model": model,
        "variant": VARIANT,
        "reasoning": _settings(model)[0],
        "verbosity": _settings(model)[1],
        "case_id": case.id,
        "core": case.core,
        "run": run,
    }
    try:
        session_id = str(uuid.uuid4())
        answers: list[str] = []
        for turn in case.turns:
            output, ttft, total = _ask(agent, turn, session_id)
            answers.append(str(output.content or ""))
        answer = answers[-1]  # the graded turn; output, ttft and total are from it too

        queries = [
            str((tool.tool_args or {}).get("query", ""))
            for tool in (output.tools or [])
            if tool.tool_name == "search_knowledge_base"
        ]
        cited = cited_urls(answer)
        disallowed = cited - retrieved_source_urls(output) - prompt_urls(agent)
        statuses = {url: link_status(url) for url in sorted(cited)}
        metrics = output.metrics
        input_tokens = (metrics.input_tokens or 0) if metrics else 0
        output_tokens = (metrics.output_tokens or 0) if metrics else 0
        price = PRICES[model]
        checks = {
            "search_called": bool(queries),
            "queries_intact": all(query_is_intact(q) for q in queries),
            "citations_from_sources": not disallowed,
            "links_load": all(0 < status < 400 for status in statuses.values()),
            "language_ok": detect_language(answer) == case.language,
        }
        row.update(checks)
        row.update(
            {
                "must_pass": all(checks.values()),
                "words": len(answer.split()),
                "ttft_s": round(ttft, 2) if ttft is not None else "",
                "total_s": round(total, 2),
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "reasoning_tokens": (metrics.reasoning_tokens or 0) if metrics else 0,
                "cost_usd": round((input_tokens * price.input_per_m + output_tokens * price.output_per_m) / 1e6, 5),
                "queries": json.dumps(queries, ensure_ascii=False),
                "cited_urls": json.dumps(sorted(cited)),
                "disallowed_urls": json.dumps(sorted(disallowed)),
                "link_statuses": json.dumps(statuses),
                "answer": answer,
            }
        )
        # A failed must-pass check already decides the answer; judging it would only cost money.
        if USE_JUDGE and (row["must_pass"] or JUDGE_ALL):
            row.update(_judge(case, answers))
    except Exception as e:
        row["error"] = f"{type(e).__name__}: {e}"
        raise
    finally:
        _append_row(row)


# ─── Summary ──────────────────────────────────────────────────────────────────


def _median(values: list[float]) -> float:
    return statistics.median(values) if values else float("nan")


def _p90(values: list[float]) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(0.9 * (len(ordered) - 1)))]


def write_summary(csv_paths: list[Path], out_dir: Path) -> None:
    """Write summary.md for the answers in one or more CSVs (e.g. one per model from parallel runs)."""
    rows = []
    for csv_path in csv_paths:
        with csv_path.open(encoding="utf-8") as f:
            rows += [r for r in csv.DictReader(f) if not r["error"]]
    groups: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    for r in rows:
        groups[(r.get("variant", ""), r["model"], r["reasoning"], r["verbosity"])].append(r)

    lines = [
        "# SSC Psychologie eval",
        "",
        f"Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC · judge {JUDGE_DEPLOYMENT} "
        f"(reasoning {JUDGE_REASONING}) · api-version {API_VERSION}",
        "",
        "| Variant | Model | Reasoning | Verbosity | Answers | Must-pass | Judge mean, core | Judge mean, all | "
        f"Judged ≥ {PASS_SCORE} | Median s | p90 s | Median s to 1st token | Median words | $/answer | Judge $ |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for (variant, model, reasoning, verbosity), group in sorted(groups.items()):
        passed = [r for r in group if r["must_pass"] == "True"]
        # Every judged answer: normally only those that passed, with SSC_EVAL_JUDGE=all the rest as well.
        scores = [float(r["judge_score"]) for r in group if r["judge_score"]]
        core_scores = [float(r["judge_score"]) for r in group if r["judge_score"] and r["core"] == "True"]
        totals = [float(r["total_s"]) for r in group]
        ttfts = [float(r["ttft_s"]) for r in group if r["ttft_s"]]
        lines.append(
            f"| {variant or '-'} | {model} | {reasoning} | {verbosity} | {len(group)} | {len(passed)}/{len(group)} | "
            f"{statistics.mean(core_scores) if core_scores else float('nan'):.2f} | "
            f"{statistics.mean(scores) if scores else float('nan'):.2f} | "
            f"{sum(s >= PASS_SCORE for s in scores)}/{len(group)} | {_median(totals):.1f} | {_p90(totals):.1f} | "
            f"{_median(ttfts):.1f} | {_median([float(r['words']) for r in group]):.0f} | "
            f"{statistics.mean(float(r['cost_usd']) for r in group):.4f} | "
            f"{sum(float(r['judge_cost_usd'] or 0) for r in group):.3f} |"
        )

    lines += ["", "## Failed must-pass checks", ""]
    check_names = ["search_called", "queries_intact", "citations_from_sources", "links_load", "language_ok"]
    failures = [
        f"- {r.get('variant') or '-'} · {r['model']} ({r['reasoning']}/{r['verbosity']}) {r['case_id']} r{r['run']}: "
        + ", ".join(name for name in check_names if r[name] != "True")
        + (f" · disallowed {r['disallowed_urls']}" if r["citations_from_sources"] != "True" else "")
        for r in rows
        if r["must_pass"] != "True"
    ]
    lines += failures or ["None."]

    lines += ["", "## Judge score per case (mean over runs)", ""]
    case_ids = [c.id for c in SSC_CASES if any(r["case_id"] == c.id for r in rows)]
    lines.append("| Variant | Model | Settings | " + " | ".join(case_ids) + " |")
    lines.append("|---|---|---|" + "---|" * len(case_ids))
    for (variant, model, reasoning, verbosity), group in sorted(groups.items()):
        cells = []
        for case_id in case_ids:
            scores = [float(r["judge_score"]) for r in group if r["case_id"] == case_id and r["judge_score"]]
            fails = sum(1 for r in group if r["case_id"] == case_id and r["must_pass"] != "True")
            cell = f"{statistics.mean(scores):.1f}" if scores else "–"
            cells.append(cell + (f" ({fails}✗)" if fails else ""))
        lines.append(f"| {variant or '-'} | {model} | {reasoning}/{verbosity} | " + " | ".join(cells) + " |")

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nSummary written to {out_dir / 'summary.md'}")


if __name__ == "__main__":
    import sys

    write_summary([Path(p) for p in sys.argv[2:]], Path(sys.argv[1]))
