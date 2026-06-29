"""
Eval 评测框架：量化 RAG + Multi-agent 的检测质量。

指标：
  Precision  = 正确命中的问题数 / LLM 给出的总问题数
  Recall     = 正确命中的问题数 / 期望发现的总问题数
  F1         = 2 * P * R / (P + R)
  FPR        = 在「无问题」用例上给出问题的次数（误报率）

运行方式：
  python3 tests/run_eval.py
  python3 tests/run_eval.py --no-rag    # 关闭 RAG 对比基线
"""
import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.models import DiffCategory, FileDiff, PREventPayload
from app.agents.orchestrator import run_agents
from app.rag.retriever import retrieve_guidelines

EVAL_CASES_DIR = Path(__file__).parent / "eval_cases"

# DiffCategory 映射
_CATEGORY_MAP = {
    "ui_component": DiffCategory.UI_COMPONENT,
    "business_logic": DiffCategory.BUSINESS_LOGIC,
    "utility": DiffCategory.UTILITY,
    "config": DiffCategory.CONFIG,
    "style": DiffCategory.STYLE,
    "test": DiffCategory.TEST,
}


def _load_cases() -> list[dict]:
    cases = []
    for f in sorted(EVAL_CASES_DIR.glob("*.json")):
        cases.append(json.loads(f.read_text()))
    return cases


def _build_file(case: dict) -> FileDiff:
    return FileDiff(
        filename=case["filename"],
        status="added",
        additions=len([l for l in case["patch"].split("\n") if l.startswith("+")]),
        deletions=0,
        patch=case["patch"],
        category=_CATEGORY_MAP.get(case["category"], DiffCategory.OTHER),
    )


def _check_hit(issue_text: str, keywords: list[str]) -> bool:
    """检查 issue 的 message/suggestion/category 是否命中关键词（任一匹配即可）。"""
    text = issue_text.lower()
    return any(kw.lower() in text for kw in keywords)


def _match_issues(found_issues, expected_issues) -> tuple[int, int]:
    """
    返回 (hits, false_positives)。
    hits：期望问题中被找到的数量。
    false_positives：找到的问题中不在期望列表中的数量。
    """
    hits = 0
    matched_found = set()

    for expected in expected_issues:
        keywords = expected["category_keywords"]
        for i, found in enumerate(found_issues):
            if i in matched_found:
                continue
            combined = f"{found.category} {found.message} {found.suggestion}"
            if _check_hit(combined, keywords):
                hits += 1
                matched_found.add(i)
                break

    false_positives = len(found_issues) - len(matched_found)
    return hits, false_positives


async def run_case(case: dict, use_rag: bool) -> dict:
    files = [_build_file(case)]
    expected = case["expected_issues"]
    expected_block = [e for e in expected if e.get("severity", "block") == "block"]

    t0 = time.time()
    if use_rag:
        guidelines = retrieve_guidelines(files)
    else:
        guidelines = []

    issues, _ = await run_agents(files, {})
    elapsed = time.time() - t0

    hits, fps = _match_issues(issues, expected)

    # Block 级分层指标
    block_issues = [i for i in issues if i.severity.value == "block"]
    block_hits, _ = _match_issues(block_issues, expected_block)
    block_recall = block_hits / len(expected_block) if expected_block else None

    precision = hits / len(issues) if issues else (1.0 if not expected else 0.0)
    recall = hits / len(expected) if expected else (1.0 if not issues else 0.0)
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0

    return {
        "id": case["id"],
        "description": case["description"],
        "expected": len(expected),
        "found": len(issues),
        "hits": hits,
        "false_positives": fps,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "block_expected": len(expected_block),
        "block_hits": block_hits,
        "block_recall": block_recall,
        "rag_chunks": len(guidelines),
        "elapsed_s": round(elapsed, 1),
        "issues": [(i.severity.value, i.category, i.confidence, i.message[:60]) for i in issues],
    }


async def main(use_rag: bool):
    cases = _load_cases()
    print(f"\n{'=' * 75}")
    print(f"PR Review Agent — Eval  (RAG={'on' if use_rag else 'off'})")
    print(f"{'=' * 75}")
    print(f"{'用例':<12} {'期望':>4} {'发现':>4} {'命中':>4} {'误报':>4} "
          f"{'P':>6} {'R':>6} {'F1':>6} {'BlockR':>7} {'耗时':>6} {'RAG':>4}")
    print("-" * 75)

    results = []
    for case in cases:
        r = await run_case(case, use_rag)
        results.append(r)
        block_r_str = f"{r['block_recall']:.0%}" if r['block_recall'] is not None else "  N/A"
        print(
            f"{r['id']:<12} {r['expected']:>4} {r['found']:>4} {r['hits']:>4} "
            f"{r['false_positives']:>4} {r['precision']:>6.0%} {r['recall']:>6.0%} "
            f"{r['f1']:>6.0%} {block_r_str:>7} {r['elapsed_s']:>5.1f}s {r['rag_chunks']:>4}"
        )
        for sev, cat, conf, msg in r["issues"]:
            marker = "✅" if any(
                _check_hit(f"{cat} {msg}", e["category_keywords"])
                for e in case["expected_issues"]
            ) else "❌"
            human_flag = " 🔍" if conf < 0.55 else ""
            print(f"  {marker} [{sev}|{conf:.0%}]{human_flag} {cat}: {msg}")

    # 汇总
    total_expected = sum(r["expected"] for r in results)
    total_found = sum(r["found"] for r in results)
    total_hits = sum(r["hits"] for r in results)
    total_fps = sum(r["false_positives"] for r in results)
    avg_p = sum(r["precision"] for r in results) / len(results)
    avg_r = sum(r["recall"] for r in results) / len(results)
    avg_f1 = sum(r["f1"] for r in results) / len(results)

    # Block 级汇总：只统计有 block 期望的用例
    block_cases = [r for r in results if r["block_expected"] > 0]
    total_block_expected = sum(r["block_expected"] for r in block_cases)
    total_block_hits = sum(r["block_hits"] for r in block_cases)
    overall_block_recall = total_block_hits / total_block_expected if total_block_expected > 0 else 0.0

    # 误报率：在「无问题」用例上给出了多少问题
    clean_cases = [r for r in results if r["expected"] == 0]
    fpr = sum(r["found"] for r in clean_cases) / len(clean_cases) if clean_cases else 0

    print("-" * 75)
    print(f"{'合计':<12} {total_expected:>4} {total_found:>4} {total_hits:>4} "
          f"{total_fps:>4} {avg_p:>6.0%} {avg_r:>6.0%} {avg_f1:>6.0%}")
    print(f"\n📊 核心指标:")
    print(f"   整体 Recall         : {avg_r:.0%}")
    print(f"   Block 级 Recall     : {overall_block_recall:.0%}  ← 最关键（漏 block 比漏 suggest 危害大 10×）")
    print(f"   误报率（无问题用例）  : {fpr:.1f} 条/用例")
    print(f"{'=' * 75}\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-rag", action="store_true", help="关闭 RAG，测试基线效果")
    args = parser.parse_args()
    asyncio.run(main(use_rag=not args.no_rag))
