"""Read-time Case v2 intent labels. Never consulted by routing or execution."""

import re
from unicodedata import normalize

# Separate independent requests in the order the speaker made them. Match the
# requested action within each clause, not a noun in the response or an SC code.
_CLAUSES = re.compile(r"[，,。！？!?；;\n]+|然后|另外|同时|而是|但(?:是)?|只(?:要|需)")
_ACTIONS = re.compile(
    r"(?:并且?|以及|和|再|、)(?=帮|请|给|做|写|建|创建|新建|生成|输出|查|看|对|比较|解释|分析|核对|诊断)"
)
_UNCERTAIN = re.compile(
    r"不要|不必|不需|不用|不想|不可|(?<!能)不能|别再|先别|请别|^别|无需|无须|勿|"
    r"不(?:新?建|创建|做|生成|查|写|看|是)|取消|跳过|假如|假设|如果|是否(?:需)?要|还是|或者|不确定"
)
_REPORT = r"(?:报告|周报|日报|月报|季报|年报|简报)"
_BOARD = r"(?:看板|仪表盘|dashboard)"
_RULES = (
    (
        "other",
        rf"(?:如何|怎么|怎样|教我).{{0,10}}(?:设置|配置|订阅|(?:创建|新建|使用).{{0,12}}{_BOARD}|定时更新)",
    ),
    ("other", r"(?:设置|配置|开启|关闭|启用).{0,16}(?:定时|更新|订阅|提醒|通知)"),
    (
        "board_read",
        rf"(?:打开|查看|解读|阅读|解释|分析|看下|看看|根据|读).{{0,12}}(?:建|生成|做)的.{{0,10}}{_BOARD}",
    ),
    ("board_create", rf"(?:建|搭|做|生成|制作|设计|输出|创建|画|产出).{{0,36}}{_BOARD}"),
    ("board_read", rf"(?:打开|查看|解读|阅读|解释|分析|看下|看看|根据|读).{{0,24}}{_BOARD}"),
    ("board_read", rf"{_BOARD}(?:里|上|中|显示|中的|里的)"),
    ("report", rf"(?:写|做|生成|出一份|制作|形成|输出|编制|撰|整理|汇总成).{{0,32}}{_REPORT}"),
    ("reconciliation", r"对账|核账|对一下.{0,16}账|核对.{0,24}(?:账|流水|金额|差额|订单|记录)"),
    (
        "definition",
        r"口径(?:是|有|指|的区别|有何)|什么是|如何计算|怎么(?:算|计算|定义)|"
        r"(?:说明|解释|讲讲).{0,20}(?:口径|公式|含义|定义)|(?:差在|区别在)哪|有什么区别|是什么意思",
    ),
    (
        "diagnosis",
        r"归因|异常诊断|排查|分析.{0,20}(?:原因|异常)|"
        r"(?:为何|为什么|怎么).{0,20}(?:下滑|下降|跌|降|增长|涨|降低|减少|增加|异常|变差)|"
        r"(?:下滑|下降|跌|涨|异常|变差).{0,16}(?:原因|怎么回事|为什么)",
    ),
    ("comparison", r"对比|比较|同比|环比|趋势|(?:相比|比上).{0,16}(?:变化|增|减|多|少)"),
)
_PATTERNS = [(name, re.compile(pattern)) for name, pattern in _RULES]
_NUMBER_REQUEST = re.compile(r"多少|几(?:笔|单|个|件|元)|查|统计|给出|列出|看看|看下|报一下")
_MEASURE = re.compile(
    r"gmv|kpi|roi|uv|pv|营收|收入|利润|毛利|成本|订单|销量|库存|销售|客单价|访问量|"
    r"指标|金额|退款|转化|[一-龥]{2,12}(?:率|量|额|数|占比|人次|次数)"
)
_FOLLOW_UP = re.compile(
    r"(?:那|那么|换成|再看)?(?:上上?|本|这|去|今|昨|近|最近)(?:个)?\d*(?:天|日|周|月|季|季度|年)"
    r"(?:呢|是多少|的呢)[?？。]?"
)


def _label(clause: str, terms: tuple[str, ...]) -> str | None:
    for name, pattern in _PATTERNS:
        if pattern.search(clause):
            return name
    if _NUMBER_REQUEST.search(clause) and (
        _MEASURE.search(clause) or any(term in clause for term in terms)
    ):
        return "lookup"
    return None


def classify_scenarios(
    question: str, checks: list[dict] | None
) -> tuple[list[str] | None, str | None]:
    """Prefer explicit requests. Leave uncertain intent open for optional product review."""
    text = re.sub(r"[ \t]+", "", normalize("NFKC", question).casefold()).strip()
    targets = checks or []
    terms = tuple(
        str(item["subject"]).casefold().replace(" ", "")
        for item in targets
        if item.get("origin") == "question" and item.get("subject")
    )
    tags = dict.fromkeys(
        tag
        for part in _CLAUSES.split(text)
        if part and not _UNCERTAIN.search(part)
        for action in _ACTIONS.split(part)
        if (tag := _label(action, terms))
    )
    if tags:
        return list(tags), "question"
    if _FOLLOW_UP.fullmatch(text) and any(v.get("origin") == "context" for v in targets):
        return ["lookup"], "context"
    return None, None
