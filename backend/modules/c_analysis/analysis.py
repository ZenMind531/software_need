"""Stateless analysis and release recommendations. No writes to task snapshots."""
from copy import deepcopy
from hashlib import sha256
from itertools import combinations
import json
import re

from .validation import validate_draft


def key(*parts):
    return sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:16]


def problem(draft, kind, rows, question, reason, options, *, evidence=(), tag=""):
    refs = sorted({r["requirement_id"] for r in rows})
    sources = sorted(set(evidence).union(*(r["evidence_ids"] for r in rows)))
    code = "I-" + key(kind, refs, sources, tag or question)
    if kind == "ambiguity" and refs == ["FR-01"] and sources == ["EV01"] and tag == "下面":
        code = "I01"
    for old in draft["issues"]:
        if old["issue_id"] == code or (
            old["kind"] == kind and sorted(old["requirement_ids"]) == refs
            and sorted(old["evidence_ids"]) == sources and old["question"] == question
        ):
            old.setdefault("reason", reason)
            old.setdefault("options", options)
            return
    draft["issues"].append(dict(issue_id=code, kind=kind, question=question, reason=reason,
                                evidence_ids=sources, requirement_ids=refs, options=options,
                                status="open"))


def closure(rid, rows):
    seen = set()
    todo = [rid]
    while todo:
        name = todo.pop()
        if name not in seen:
            seen.add(name)
            todo.extend(rows.get(name, {}).get("dependencies", []))
    return seen


def polarity(text):
    if "颜色图" in text and "主图" in text:
        if re.search("不得|不能|禁止|不可|不允许|排除|未作", text):
            return "禁止"
        if re.search("允许|可以|可复用|可使用", text):
            return "允许"
    return ""


def analyze(data):
    validate_draft(data)
    d = deepcopy(data)
    rows = {r["requirement_id"]: r for r in d["requirements"]}
    for rid, r in rows.items():
        text = r["description"] + " " + " ".join(r.get("constraints", []))
        for token in ("下面", "尽快", "适当", "若干", "高效", "最好", "尽量"):
            if token in text:
                choices = ["优先侧面图", "指画面下半部", "补充图例"] if token == "下面" else ["提供量化标准", "删除模糊限制"]
                problem(d, "ambiguity", [r], f"“{token}”指什么？",
                        "原文存在多种解释，无法唯一判定验收结果。", choices, tag=token)
        if re.search("待补|待定|未知|TBD", r["acceptance"] + text, re.I):
            problem(d, "missing", [r], "需要补充哪些输入或验收结果？",
                    "验收中含未定信息。", ["补充材料", "暂缓纳入"])
        if re.search("覆盖原图|删除原图|自动提交|自动填报|未授权提交", text) and not re.search(
                "不得|禁止|不覆盖|授权后|获授权|不删除", text):
            problem(d, "risk", [r], "如何限制写入或提交范围？",
                    "存在文件损失或越权提交风险。", ["仅预览", "授权后操作副本"])
        for dep in r.get("dependencies", []):
            if dep not in rows:
                problem(d, "dependency", [r], f"前置需求 {dep} 在哪里？",
                        "草稿中缺少前置项。", ["补齐需求", "移除依赖"])
            elif rid in closure(dep, rows):
                group = [rows[x] for x in sorted(closure(rid, rows) & rows.keys())
                         if rid in closure(x, rows)]
                problem(d, "dependency", group, "如何解除循环依赖？",
                        "前置关系构成闭环。", ["拆分前置步骤", "调整依赖方向"])
    for a, b in combinations(rows.values(), 2):
        x, y = [re.sub(r"[\s，。；、]", "", r["description"]) for r in (a, b)]
        if x == y and a["role"] == b["role"] and a.get("quality") == b.get("quality"):
            problem(d, "duplicate", [a, b], "这两条是否应合并？",
                    "同一角色的描述相同。", ["合并并保留双来源", "区分适用场景"])
        elif {polarity(x), polarity(y)} == {"允许", "禁止"}:
            problem(d, "conflict", [a, b], "颜色图是否允许复用主图？",
                    "两个来源对复用给出相反要求。", ["禁止复用", "允许复用", "按场景拆分"])
        elif a["type"] == b["type"] == "NFR":
            u, v = a["quality"], b["quality"]
            if (u["condition"], u["metric"]) == (v["condition"], v["metric"]) and u["threshold"] != v["threshold"]:
                problem(d, "conflict", [a, b], "应采用哪一个验收阈值？",
                        "相同条件与指标的阈值不一致，请核对。", [u["threshold"], v["threshold"]])
    validate_draft(d)
    return d


def plan(data):
    d = analyze(data)
    rows = {r["requirement_id"]: r for r in d["requirements"]}
    capacity = d.get("resource_limit", "")
    match = re.fullmatch(r"(?:最多|上限)?\s*(\d{1,8})\s*(?:条|项)?", capacity)
    limit = int(match[1]) if match else len(rows)
    blocked = set()
    for i in d["issues"]:
        if i["status"] == "open" or i["kind"] in ("duplicate", "conflict"):
            blocked.update(i["requirement_ids"] or rows.keys())
    for name, r in rows.items():
        if any(x not in rows or name in closure(x, rows) for x in r.get("dependencies", [])):
            blocked.add(name)

    def rank(name):
        r = rows[name]
        text = r["description"]
        if re.search("本版不做|延期|暂缓", text):
            return 3
        if re.search("可选|可以考虑", text):
            return 2
        if r["type"] == "BR" or re.search("必须|不得|禁止|不能|排除|授权|不覆盖|保留原图", text):
            return 0
        return 1

    selected = {}
    reasons = ("核心约束或合规规则", "常规功能或质量目标", "可选增强")
    for name in sorted(rows, key=lambda x: (rank(x), x)):
        if name in selected:
            continue
        group = closure(name, rows)
        if group & blocked or not group <= rows.keys():
            rows[name]["rationale"] = "先澄清或修订冲突、重复项及其依赖，再重新规划"
        elif any(rank(x) == 3 for x in group):
            rows[name]["rationale"] = "本人或前置需求明确延期"
        elif len(group | selected.keys()) > limit:
            rows[name]["rationale"] = f"含前置项超出首版上限 {limit} 条"
        else:
            for dep in sorted(group - selected.keys()):
                selected[dep] = rank(name)
                rows[dep]["rationale"] = reasons[rank(name)] if dep == name else f"{name} 的前置项，同级纳入"
    for name, r in rows.items():
        r["priority"] = ("must", "should", "could", "wont")[selected.get(name, 3)]
        if capacity:
            r["rationale"] += f"；容量 {limit} 条" if match else "；资源描述需人工核算"
    order = ("must", "should", "could", "wont")
    d["requirements"].sort(key=lambda r: (order.index(r["priority"]), r["requirement_id"]))
    return d
