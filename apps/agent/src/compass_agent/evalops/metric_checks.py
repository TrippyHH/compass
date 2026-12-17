"""Project metric targets from the original question and the owner's frozen lookup."""

import hashlib
import re
import unicodedata

from compass_agent.evalops.capture import GOAL_PREFIX

# Only complete, short numeric questions with a recognizable measure can supply a
# missing target. A random catalog miss, a dimension, or a recommendation cannot.
_PERIOD = (
    r"(?:(?:上上|上|本|这|下)(?:个)?(?:周|月|季度|季|年)|[今昨前]天|去年|"
    r"(?:近|最近)[一二两三四五六七八九十\d]{1,3}个?(?:天|周|月|季度))"
)
_PREFIX = re.compile(
    rf"^(?:请问|请)?(?:帮我)?(?:查询|查看|查一下|看一下|查|看|统计|算一下|计算|对比)?"
    rf"(?:{_PERIOD}的?)?(?:指标[：:]?)?"
)
_MEASURE = re.compile(
    r"[\w\u3400-\u9fff]{0,28}(?:占比|均价|客单价|金额|均值|次数|总额|数量|时长|"
    r"成本|利润|收入|件数|单数|人数|户数|频次|指数|订单数|销量|流量|销售额|"
    r"[\u3400-\u9fff](?:率|额度|贡献值|产值))"
)
_ACRONYM = re.compile(
    r"[\w\u3400-\u9fff]{0,16}\s*(?:GMV|GSV|AOV|ROI|ROAS|CTR|CVR|ARPU|DAU|MAU|UV|PV)",
    re.IGNORECASE,
)
_QUOTED = re.compile(
    r"(?:指标(?:名称)?[：:]?|计算|算一下|查询)[“「《\"]([^”」》\"]{2,40})[”」》\"]"
)
_ELLIPSIS = re.compile(
    rf"(?:(?:那|再看|换成|改成)?{_PERIOD}|同一口径|这个指标|该指标)(?:的呢|呢|怎么样)?[？?。]?"
)


def _normalized(text):
    # Match the Registry's mixed-script spacing rule but preserve offsets in the
    # original question. Keep spaces between Latin words (Net Sales != NetSales).
    chars = [unicodedata.normalize("NFKC", c).lower() for c in text]
    offsets = [i for i, char in enumerate(chars) for _ in char]
    value = "".join(chars)
    pieces, positions = [], []
    for token in re.finditer(r"\S|\s+", value):
        a, b = token.span()
        if token[0].isspace():
            if not a or b == len(value):
                continue
            pair = value[a - 1] + value[b]
            if pair.isalnum() and re.search(r"[\u3400-\u9fff]", pair):
                continue
            pieces.append(" ")
        else:
            pieces.append(token[0])
        positions.append(offsets[a])
    return "".join(pieces), positions


def _original(question, term):
    """Keep the user's surface text, even for a normalized alias like 支付gmv."""
    if term in question:
        return term
    value, offsets = _normalized(question)
    key, _ = _normalized(term)
    at = value.find(key)
    if at < 0 or not key:
        return None
    return question[offsets[at] : offsets[at + len(key) - 1] + 1]


def _named(question):
    q = question.strip()
    if len(q) > 160:
        return []
    if quoted := _QUOTED.search(q):
        return [quoted[1].strip()] if quoted[1].strip() else []
    q = re.sub(r"(?:是多少|为多少|多少|是几|如何|怎么样)?[？?。]?$", "", _PREFIX.sub("", q))
    return [
        part.strip()
        for part in re.split("以及|或者|和|、|与", q, maxsplit=7)
        if (
            _MEASURE.fullmatch(part.strip())
            or _ACRONYM.fullmatch(unicodedata.normalize("NFKC", part.strip()))
        )
        and not re.search("怎么|为什么|生成|还是|按|统计|不要|删除|对比", part)
    ]


def verified_lookup(frame, question):
    lookup = frame.get("metricLookup")
    if not lookup or len(question) >= 2400:
        return None
    for raw in (question, GOAL_PREFIX + question):
        if hashlib.sha256(raw.encode()).hexdigest() == lookup["question"]:
            return lookup["targets"]
    return None


def _previous_question(frame):
    kept = [
        item
        for item in frame.get("receipt", {}).get("selections", [])
        if item.get("decision") == "selected"
    ]
    messages = frame.get("input", {}).get("request", {}).get("messages", [])
    if len(kept) != len(messages):
        return ""
    turns = [
        message.get("content") or ""
        for message, item in zip(messages, kept, strict=True)
        if message.get("role") == "user"
        and item.get("kind") == "conversation"
        and item.get("trust") == "actor"
    ]
    return turns[-2] if len(turns) >= 2 else ""


def metric_check(
    subject, *, origin=None, exists=None, executable=None, ambiguous=None, defined=None
):
    return {
        "subject": subject,
        "origin": origin,
        "metric_exists": exists,
        "definition_exists": True if executable or defined else None,
        "definition_count": None,
        "executable": executable,
        "ambiguous": ambiguous,
        "conflict": None,
        "conflict_sources": None,
    }


def _legacy_targets(items, resolution, question):
    """Older frames have no completeness marker, so never infer a negative match."""
    if term := resolution.get("mention"):
        return [{"term": term, "ids": list(items)}]
    groups = {}
    for key, item in items.items():
        for name in item.get("matched_terms") or [item["name"]]:
            if _original(question, name):
                groups.setdefault(name, []).append(key)
    return [{"term": term, "ids": ids} for term, ids in groups.items()]


def catalog_checks(frame, question, resolution, metrics, known, prior):
    items = {item["asset_id"]: item for item in metrics if item.get("asset_id")}
    lookup = verified_lookup(frame, question) if known else None
    targets = lookup if lookup is not None else _legacy_targets(items, resolution, question)
    checks = {}
    for target in targets:
        term = _original(question, target["term"])
        ids = target["ids"]
        if not term or not ids:
            continue
        options = [items[key] for key in ids if key in items]
        complete = known and len(options) == len(ids)
        executable = None
        if complete:
            states = [item.get("executable") for item in options]
            direct = (resolution.get("metric") or {}).get("asset_id")
            if any(v is True for v in states):
                executable = True
            elif all(v is False for v in states):
                executable = False
            elif direct and ids == [direct]:
                executable = {
                    "resolved": True,
                    "unavailable_binding": False,
                    "query_forbidden": False,
                }.get(resolution.get("status"))
        checks[term] = metric_check(
            term,
            origin="question",
            exists=True if complete else None,
            executable=executable,
            ambiguous=True if complete and len(ids) > 1 and not prior else None,
            defined=any(item.get("summary") or item.get("formula") for item in options),
        )
    for name in _named(question):
        if any(term in name or name in term for term in checks):
            continue
        # An explicit target absent from a complete authorized match list is
        # unavailable through the Registry. Related search hits are insufficient.
        absent = lookup is not None and not any(
            target["ids"] and _original(name, target["term"]) for target in lookup
        )
        checks[name] = metric_check(
            name,
            origin="question",
            exists=False if absent else None,
            executable=False if absent else None,
        )
    return checks


def apply_offer(checks, frame, question, detail):
    subject = detail["subject"]
    term = _original(question, subject)
    origin = "question" if term else None
    if not term and len(question) <= 40 and _ELLIPSIS.fullmatch(question.strip()):
        previous = _previous_question(frame)
        if detail.get("prior") or _original(previous, subject):
            origin = "context"
    name = term or subject
    old = checks.get(name, {})
    # A later tool may try a different binding. It can complete an unknown field,
    # but cannot rewrite a conclusive result of the owner's initial lookup.
    if old.get("metric_exists") is False:
        return
    executable = old.get("executable")
    checks[name] = metric_check(
        name,
        origin=origin or old.get("origin"),
        exists=True,
        executable=executable if executable is not None else detail.get("executable"),
        ambiguous=detail.get("ambiguous") or old.get("ambiguous"),
        defined=detail.get("defined") or old.get("definition_exists"),
    )
