# -*- coding: utf-8 -*-
"""Generate the minimal multi-file variant (`trace_repair_mf.py`) from `code/rq1/trace_repair_b.py`.

The source file is never modified. Preserves strict ITT accounting and
enforces allowlist scope trimming via `multifile_min.enforce_scope`.

Usage:
    python code/rq3/make_variant_mf.py
    python code/rq3/make_variant_mf.py --src code/rq1/trace_repair_b.py --dst work/trace_repair_mf.py
"""
from __future__ import annotations

import argparse
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SRC = REPO_ROOT / "code" / "rq1" / "trace_repair_b.py"
DEFAULT_DST = REPO_ROOT / "work" / "trace_repair_mf.py"

NEW_FUNCS = '''
# ================= [MF] Minimal Multi-File Support =================
def identify_target_files_multi(issue_description, repo_path, k=MF_K):
    """Return ordered candidate file list (LLM order first, lexical score backfill)."""
    import warnings

    skeletons = {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        for root_dir, _dirs, files_in_dir in os.walk(repo_path):
            if '.git' in root_dir:
                continue
            for f in files_in_dir:
                if f.endswith('.py'):
                    full = os.path.join(root_dir, f)
                    rel = os.path.relpath(full, repo_path).replace(chr(92), '/')
                    sk = get_file_skeleton(full)
                    if sk:
                        skeletons[rel] = sk

    if not skeletons:
        return []

    scored = score_skeletons(issue_description, skeletons)
    top = sorted(scored.items(), key=lambda kv: (-kv[1], kv[0]))[:60]
    ctx = "\\n".join(f"File: {rel}\\n   {skeletons[rel]}" for rel, _ in top)

    system_prompt = (
        "You are a Principal Software Architect. Identify EVERY file that must be modified "
        "to fix the issue (a fix may span multiple files)."
    )
    user_prompt = f"""
========== Issue Description ==========
{issue_description}

========== Repository Skeleton (Classes & Functions) ==========
{ctx}

========== Task ==========
Return up to {k} files that most likely need modification, ordered by confidence.
Format: one path per line, then " | " and a very short reason. Example:
pkg/module.py | defines the failing function
Only repository-relative paths that appear above.
"""
    try:
        reply, _ = test2_ask_question(chat_content=system_prompt + "\\n" + user_prompt, model_name='gpt-5.4')
    except Exception as e:
        print(f"❌ [MF] Multi-file localization failed: {e}")
        return []

    llm_paths = parse_paths_from_reply(reply or "")
    files = choose_candidates(llm_paths, scored, skeletons.keys(), k=k)
    print(f"🧭 [MF] LLM candidates: {llm_paths[:k]} | Allowlist({len(files)}): {files}")
    return files


def generate_multi_patch_with_llm(file_pairs, issue_desc, demand_graph_info, model_name='gpt-5.4'):
    graph_info = json.dumps(demand_graph_info, ensure_ascii=False) if demand_graph_info else ""
    prompt = build_multi_diff_prompt(issue_desc, file_pairs, graph_info=graph_info)
    response, _ = test2_ask_question(chat_content=prompt, model_name=model_name)
    if not response or not response.strip():
        return "", "Empty response returned by model.", response or ""
    patch = merge_diff_blocks(response)
    if not patch.strip():
        return "", "Failed to merge diff blocks from response.", response
    patch, removed = enforce_scope(patch, [p for p, _ in file_pairs])
    if removed:
        print(f"⚠️ [MF] Dropped out-of-allowlist diff sections: {removed}")
    if not patch.strip():
        return "", f"All diff hunks were outside allowlist: {removed}", response
    return patch, "", response


def generate_fixed_multi_patch_with_llm(file_pairs, issue_desc, previous_patch, error_log,
                                        error_analysis, model_name='gpt-5.4'):
    log = (error_log or "")[-6000:]
    blocks = []
    budget = 30000
    for rel, content in file_pairs:
        body = content if len(content) <= 9000 else (content[:4500] + "\\n# ... [TRUNCATED] ...\\n" + content[-4500:])
        blk = f'<file path="{rel}">\\n{body}\\n</file>'
        if budget - len(blk) < 0 and blocks:
            blocks.append(f'<file path="{rel}" omitted="true">(omitted by budget)</file>')
            continue
        blocks.append(blk)
        budget -= len(blk)
    prompt = f"""You are a Principal Software Engineer. The previous patch failed the tests.

<issue>
{issue_desc}
</issue>

<files>
{chr(10).join(blocks)}
</files>

<previous_patch>
{previous_patch}
</previous_patch>

<error_log>
{log}
</error_log>

<error_analysis>
{error_analysis}
</error_analysis>

<rules>
1. Output ONE ```diff fenced block with one `diff --git a/<path> b/<path>` section per changed file.
2. Only modify the files listed under <files>. Never create/delete/rename files. Never touch test files.
3. Include 3-5 lines of verbatim context per hunk so `git apply` succeeds.
4. Fix the root cause, not the tests. End the block with `# END PATCH`.
</rules>
"""
    response, _ = test2_ask_question(chat_content=prompt, model_name=model_name)
    if not response or not response.strip():
        return "", "Empty response returned by model.", response or ""
    patch = merge_diff_blocks(response)
    if not patch.strip():
        return "", "Failed to merge diff blocks from response.", response
    patch, removed = enforce_scope(patch, [p for p, _ in file_pairs])
    if removed:
        print(f"⚠️ [MF] Dropped out-of-allowlist revised diff sections: {removed}")
    if not patch.strip():
        return "", f"All revised diff hunks were outside allowlist: {removed}", response
    return patch, "", response


'''


def build_mf(src: Path, dst: Path) -> None:
    if not src.is_file():
        raise FileNotFoundError(f"Source pipeline not found: {src}")
    text = src.read_text(encoding="utf-8")
    edits: list[str] = []

    def rep(old: str, new: str, tag: str) -> None:
        nonlocal text
        if old not in text:
            raise RuntimeError(f"Anchor not found: {tag}")
        text = text.replace(old, new, 1)
        edits.append(tag)

    rep(
        "import difflib\n",
        """import difflib

# ===== [MF] Minimal Multi-File Support =====
from multifile_min import (parse_paths_from_reply, score_skeletons, choose_candidates,
                           build_multi_diff_prompt, merge_diff_blocks, enforce_scope)
MF_K = int(os.environ.get('TRACE_MF_K', '4'))
MF_ENABLED = os.environ.get('TRACE_MF', '1') == '1'
""",
        "import multifile_min",
    )

    rep("def main():", NEW_FUNCS + "def main():", "insert multi-file functions")

    old_block = """            if repo_path:
                rel_file_path, full_file_path, is_fallback = repo_manager.identify_target_file(prompt, repo_path)

                if is_fallback:
                    print(f"⚠️ 题目 {task_id} 触发了终极保底文件定位，按 ITT 规则计为 unresolved。")
                    eval_outcome = {"status": "fallback_skipped",
                                    "reason": "Triggered ultimate fallback for file identification"}
                elif rel_file_path and full_file_path:
                    with open(full_file_path, 'r', encoding='utf-8') as f:
                        file_content = f.read()

                    model_patch, error_msg, llm_raw = generate_patch_with_llm(
                        rel_file_path=rel_file_path,
                        issue_desc=prompt,
                        file_content=file_content,
                        demand_graph_info=demand_graph_info,
                        model_name='gpt-5.4'
                    )

                    if not model_patch:
                        print(f"⚠️ 未能生成有效的 Patch: {error_msg}")
                        eval_outcome = {"status": "no_patch", "reason": error_msg}
                    else:
                        valid_patch, scope_err = validate_single_file_patch(model_patch, rel_file_path)
                        if not valid_patch:
                            print(f"⚠️ 初始补丁未通过解析/单文件范围校验: {scope_err}")
                            model_patch = ""
                            eval_outcome = {"status": "rejected_scope", "reason": scope_err}
                        else:
                            GraphVisualizer.save_text_report(model_patch, "final_patch.diff")"""

    new_block = """            mf_pairs = []
            if repo_path:
                if MF_ENABLED:
                    try:
                        mf_files = identify_target_files_multi(prompt, repo_path, k=MF_K)
                    except Exception as _e:
                        print(f"⚠️ [MF] Multi-file localization failed, falling back to single-file: {_e}")
                        mf_files = []
                    for _rp in mf_files:
                        try:
                            with open(os.path.join(repo_path, _rp.replace('/', os.sep)), 'r', encoding='utf-8') as _f:
                                mf_pairs.append((_rp, _f.read()))
                        except Exception:
                            continue

                if mf_pairs:
                    rel_file_path, file_content = mf_pairs[0][0], mf_pairs[0][1]
                    model_patch, error_msg, llm_raw = generate_multi_patch_with_llm(
                        file_pairs=mf_pairs,
                        issue_desc=prompt,
                        demand_graph_info=demand_graph_info,
                        model_name='gpt-5.4',
                    )
                    if not model_patch:
                        eval_outcome = {"status": "no_patch", "reason": error_msg}
                else:
                    rel_file_path, full_file_path, is_fallback = repo_manager.identify_target_file(prompt, repo_path)
                    if is_fallback:
                        eval_outcome = {"status": "fallback_skipped",
                                        "reason": "Triggered ultimate fallback for file identification"}
                    elif rel_file_path and full_file_path:
                        with open(full_file_path, 'r', encoding='utf-8') as f:
                            file_content = f.read()
                        mf_pairs = [(rel_file_path, file_content)]
                        model_patch, error_msg, llm_raw = generate_patch_with_llm(
                            rel_file_path=rel_file_path,
                            issue_desc=prompt,
                            file_content=file_content,
                            demand_graph_info=demand_graph_info,
                            model_name='gpt-5.4',
                        )
                        if not model_patch:
                            eval_outcome = {"status": "no_patch", "reason": error_msg}
                if model_patch:
                    GraphVisualizer.save_text_report(model_patch, "final_patch.diff")"""

    rep(old_block, new_block, "multi-file main block")

    old_retry = """                    # 让大模型结合报错信息重新生成代码
                    new_patch, error_msg, llm_raw = generate_fixed_patch_with_llm(
                        rel_file_path=rel_file_path,
                        issue_desc=prompt,
                        file_content=file_content,
                        previous_patch=model_patch,
                        error_log=error_log,
                        error_analysis=(error_analysis + ("\\n\\n" + computed_block if computed_block else "")),
                        model_name='gpt-5.4'
                    )

                    if not new_patch:
                        print(f"⚠️ 第 {retry_count} 次重试未能生成有效 Patch，保留上一候选。")
                        break
                    valid_new, scope_err = validate_single_file_patch(new_patch, rel_file_path)
                    if not valid_new:
                        print(f"⚠️ 第 {retry_count} 次重试补丁未通过范围校验 ({scope_err})，拒绝并终止重试。")
                        break"""

    new_retry = """                    # [MF] Multi-file revision
                    new_patch, error_msg, llm_raw = generate_fixed_multi_patch_with_llm(
                        file_pairs=mf_pairs or [(rel_file_path, file_content)],
                        issue_desc=prompt,
                        previous_patch=model_patch,
                        error_log=error_log,
                        error_analysis=(error_analysis + ("\\n\\n" + computed_block if computed_block else "")),
                        model_name='gpt-5.4'
                    )

                    if not new_patch:
                        print(f"⚠️ 第 {retry_count} 次重试未能生成有效 Patch，保留上一候选。")
                        break"""

    rep(old_retry, new_retry, "multi-file retry block")

    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(text, encoding="utf-8")
    print(f"written: {dst} ({dst.stat().st_size} B) | edits={len(edits)}: {', '.join(edits)}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Build minimal multi-file pipeline variant.")
    ap.add_argument("--src", default=str(DEFAULT_SRC), help="Source pipeline script")
    ap.add_argument("--dst", default=str(DEFAULT_DST), help="Destination multi-file script")
    args = ap.parse_args()
    build_mf(Path(args.src).resolve(), Path(args.dst).resolve())


if __name__ == "__main__":
    main()
