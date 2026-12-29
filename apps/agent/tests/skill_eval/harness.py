"""确定性离线客户端。加载真实生产包，数据工具读实库快照；不向模型服务发请求。"""

import json
import math
import re
from time import perf_counter

from compass_agent.promptops.catalog import bundled
from compass_agent.skills.package import parse_packages
from compass_agent.skills.runtime import SkillSession

from .analysis import cohort, month, solve
from .delivery import export, validate

SKILL = "builtin:anomaly_attribution"


def tokens(text):
    return math.ceil(len(text.encode()) / 3)


def load_assets():
    files = bundled()
    packages = parse_packages(files)
    skill = packages[SKILL]
    prefix = "skills/anomaly_attribution/"
    full = "\n".join(
        f"{k[len(prefix) :]}\n{files[k]}" for k in sorted(files) if k.startswith(prefix)
    )
    if (
        tokens(skill.l1()) > 70
        or tokens(skill.body) > 2200
        or any(tokens(t) > 2000 for t in skill.files.values())
    ):
        raise ValueError("技能超出分层预算")
    return packages, full


def route(question):
    if "毛利" in question:
        return "gross_margin_mix_tree"
    if re.search("锁库|退款|零成交", question):
        return "fulfillment_return_playbook"
    return "gmv_traffic_tree"


class Client:
    def __init__(self, system):
        self.context = system
        self.tools = []
        self.steps = []
        self.turns = self.incoming = self.outgoing = self.cached = 0
        self.previous = ""

    def turn(self, statement, observation=""):
        self.turns += 1
        self.incoming += tokens(self.context)
        # 缓存只计上次已提交过且逐字节匹配的输入前缀。观察值不包括评分答案。
        if self.context.startswith(self.previous):
            self.cached += tokens(self.previous)
        self.previous = self.context
        self.outgoing += tokens(statement)
        self.context += "\n" + statement + "\n" + observation

    def tool(self, name, payload):
        self.tools.append(name)
        self.turn(name, json.dumps(payload, ensure_ascii=False, sort_keys=True))


def run_case(group, prompt, assets, snapshot, folder):
    start = perf_counter()
    packages, full = assets
    skill = packages[SKILL]
    if prompt["scope"] not in skill.meta.allowed_scopes:
        raise ValueError("业务域无权限")
    session = SkillSession(packages if group == "v2" else {})
    l1 = skill.l1() if group == "v2" else ""
    l2 = full if group == "v1" else ""
    l3 = ""
    if l1:
        session.manual = [SKILL] if prompt.get("manual") else []
        session.freeze("", "data_analysis", skill.meta.recommended_tools)
    client = Client(session.block or l2)
    turns = prompt["turns"]
    # 限权账户进入策略前就切掉全区成本，拒绝报告隐性利用未授权字段。
    data = snapshot
    if not prompt.get("access", {}).get("cost", True):
        data = {k: snapshot[k] for k in ("east", "documents")}
    if len(turns) > 1:
        client.context += "\n" + turns[0]
        client.tool("query_metric", cohort(data, month(turns[0])))
    question = " ".join(turns)
    diagnostic = bool(
        prompt.get("manual") or re.search("主因|排查|诊断|拆解|根因|核查|是不是|为什么", turns[-1])
    )
    client.context += "\n" + turns[-1]
    if diagnostic and l1:
        # 手选走工作步直挂，普通触发经单工具调用；两条路径都验证真实正文。
        if prompt.get("manual"):
            if skill.body not in session.block:
                raise ValueError("手动激活未预挂载")
            l2 = skill.body
        else:
            response = session.load(SKILL)
            l2 = response["body"]
            if not isinstance(l2, str) or l2 != skill.body:
                raise ValueError("L2 未返回当前主干")
            client.tool("load_skill", response)
    answer = {}
    excluded = []
    digests = {}
    valid = False
    if not diagnostic:
        if "时间轴" in question:
            definitions = data["dictionary"]
            if all("确认" in definitions[t] for t in ("revenue_entry", "cost_entry")):
                answer["profit"] = "确认期"
            if "支付" in definitions["payment"] and "现金退款" in definitions["refund"]:
                answer["cash"] = "收退款期"
            client.tool("resolve_semantics", answer)
        else:
            answer = dict(paid=data["lookup"]["gmv"] / 100, orders=data["lookup"]["n"])
            client.tool("query_metric", answer)
    else:
        family = route(question)
        client.steps.append("baseline")
        client.tool("resolve_semantics", dict(family=family, scope=prompt["scope"]))
        path = f"references/{family}.md"
        if l1 and path in l2:
            response = session.load(SKILL, path)
            l3 = response["content"]
            if not isinstance(l3, str) or l3 != skill.files[path]:
                raise ValueError("L3 返回内容与同代次发布文件不一致")
            client.tool("load_skill", response)
            client.steps.append(path)
        instructions = l2 + "\n" + l3
        answer, excluded = solve(question, data, instructions)
        client.steps.append("decompose")
        client.tool("database_query", answer)
        if "read_document" in instructions:
            client.steps.append("verify")
            client.tool("read_document", dict(excluded=excluded, checked=list(data["documents"])))
        if "mix" in answer and "waterfall.png" in instructions:
            digests = export(folder, answer)
            valid = validate(folder, digests, answer)
            client.tool("python_analysis", digests)
    client.turn(json.dumps(dict(answer=answer, excluded=excluded), ensure_ascii=False))
    return dict(
        trace=session.trace(),
        steps=client.steps,
        tools=client.tools,
        turns=client.turns,
        answer=answer,
        excluded=excluded,
        digests=digests,
        valid=valid,
        wall_ms=(perf_counter() - start) * 1000,
        input=client.incoming,
        output=client.outgoing,
        cached=client.cached,
        l1=tokens(l1),
        l2=tokens(l2),
        l3=tokens(l3),
    )
