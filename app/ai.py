"""Local, offline "AI" answer generator.

This is intentionally a rule-based explainer (no network, no external model):
it uses the question's stored explanation and a few keyword intents.  It is
deterministic and suitable for a classroom LAN.
"""
from __future__ import annotations

from typing import Any


def _answer_text(question: Any) -> str:
    try:
        return question.options[question.answer]
    except Exception:
        return "本题正确选项"


def explain(question: Any, user_text: str) -> str:
    q = (user_text or "").strip()
    correct = _answer_text(question)
    explanation = (getattr(question, "explanation", "") or "").strip()
    if not explanation:
        explanation = "这题考查对题干和选项的理解，建议结合课本知识点再复习一遍。"

    if any(k in q for k in ("为什么", "为何", "错", "不对", "没选", "不选", "错在", "哪里错")):
        return (
            f"正确答案是「{correct}」。{explanation}"
            "其他选项和题干的关键信息对不上，做题时先抓住题干里的限定词再排除。"
        )
    if any(k in q for k in ("意思", "解释", "什么意思", "翻译", "含义", "什么")):
        return f"这道题问的是：{question.stem}。正确答案是「{correct}」。{explanation}"
    if any(k in q for k in ("怎么记", "记住", "技巧", "方法", "口诀", "背", "记")):
        return (
            f"可以这样记：抓住题干中的关键词，和正确答案「{correct}」连起来记。{explanation}"
            "平时多读两遍，考试时就不容易混。"
        )
    if any(k in q for k in ("答案", "选什么", "哪个")):
        return f"正确答案是「{correct}」。{explanation}"
    return (
        f"正确答案是「{correct}」。{explanation}"
        "如果还有疑问，可以换个角度再问我（每题最多 3 次）。"
    )
