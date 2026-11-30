"""Article generation: when an article is published, an LLM actually writes it.

Articles land in <data_dir>/contents/<ref>.md with a small metadata header.
Failures degrade gracefully (placeholder body) — the business simulation
ledger must never break because of a writing hiccup.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from langchain_core.messages import HumanMessage, SystemMessage

SYSTEM_PROMPT = (
    "你是一位中文自媒体作者。根据给定话题写一篇短文章：先输出一行标题（# 开头），"
    "然后 3~5 个自然段，全文 300~500 字。要求观点明确、口语化、有信息量，不要堆砌套话。"
)


def make_llm_writer(llm, contents_dir: str | Path) -> Callable[[dict], Path | None]:
    """Return writer(meta) -> saved path. meta keys: ref, topic, day, quality, cost."""
    contents_dir = Path(contents_dir)

    def write(meta: dict) -> Path | None:
        contents_dir.mkdir(parents=True, exist_ok=True)
        header = (
            f"---\nref: {meta['ref']}\ntopic: {meta['topic']}\nformat: article\n"
            f"day: {meta['day']}\nquality: {meta['quality']}\ncost: {meta['cost']}\n---\n\n"
        )
        try:
            resp = llm.invoke(
                [
                    SystemMessage(content=SYSTEM_PROMPT),
                    HumanMessage(content=f"话题：{meta['topic']}。围绕它写今天的文章。"),
                ]
            )
            body = resp.content if isinstance(resp.content, str) else str(resp.content)
        except Exception as exc:
            body = f"（正文生成失败：{exc}）"
        path = contents_dir / f"{meta['ref']}.md"
        path.write_text(header + body.strip() + "\n", encoding="utf-8")
        return path

    return write
