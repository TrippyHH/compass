"""固定合成零售数据与手工标注的无脚本候选稿，不从生产脚本生成基线。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Sample:
    date: str
    region: str
    # 按门店、电商、可选内购测试渠道排列。金额均为元，净利润已扣除退货。
    facts: tuple[tuple[int, int, int, int], ...]
    test_channel: str = "内购测试"

    def rows(self):
        channels = ("门店", "电商", self.test_channel)
        return [
            dict(
                date=self.date,
                region=self.region,
                channel=channels[i],
                gmv=gmv,
                gross_profit=gross,
                net_profit=net,
                ad_spend=spend,
            )
            for i, (gmv, gross, net, spend) in enumerate(self.facts)
        ]


# 将换区、换月样本与横向样本分开。盲测的测试渠道命名和金额均有变化。
STATIC = (
    Sample("2025-01-10", "华东", ((100, 10, 8, 4), (900, 270, 210, 105))),
    Sample("2025-02-10", "西北", ((160, 40, 30, 15), (240, 60, 45, 30))),
    Sample("2025-03-10", "华北", ((120, 60, 30, 12), (480, 60, 24, 6))),
    Sample("2025-04-10", "华东", ((140, 14, 10, 5), (560, 196, 90, 25))),
    Sample("2025-05-10", "华南", ((625, 125, 75, 25), (375, 125, 85, 25))),
    Sample("2025-06-10", "西南", ((150, 45, 30, 10), (50, 5, 1, 3))),
    Sample("2025-07-10", "东北", ((200, 20, 10, 5), (300, 130, 95, 20))),
    Sample("2025-08-10", "华中", ((1000, 50, 10, 10), (1000, 100, 30, 10))),
)
FIRST = Sample("2025-09-10", "华东", ((140, 14, 10, 5), (350, 70, 45, 15), (210, 126, 60, 30)))
BLIND = (
    Sample(
        "2025-10-10", "华南", ((120, 60, 30, 12), (180, 90, 60, 18), (700, 100, 60, 30)), "内购"
    ),
    Sample("2025-11-10", "华北", ((360, 80, 40, 10), (240, 40, 20, 20), (400, 80, 42, 18)), "TeSt"),
)
FEEDBACK = (
    "今后渠道表现看板必须并列展示扣除退货后的净 ROI 指标卡与双轴折柱图，"
    "计算复购相关指标时剔除内购测试渠道。"
)

# 两项无关业务均含测试渠道，误把渠道配方套到全局时，总量和比率都会改变。
REGRESSIONS = (
    (
        "overview",
        "订单总数",
        "orders",
        [{"channel": "门店", "orders": 34}, {"channel": "内购", "orders": 18}],
        52,
        "up_good",
    ),
    (
        "inventory",
        "缺货率",
        "stockout_rate",
        [
            {"channel": "电商", "items": 25, "stockouts": 1},
            {"channel": "测试", "items": 75, "stockouts": 9},
        ],
        0.10,
        "down_good",
    ),
)


def intent(category: str) -> dict:
    return {
        "title": "月度经营复盘",
        "category": category,
        "cards": [
            dict(id="sales", type="kpi_card", title="销售额", dataset_id="retail", metric="gmv"),
            dict(
                id="margin",
                type="kpi_card",
                title="毛利率",
                dataset_id="retail",
                metric="gross_margin",
            ),
            dict(
                id="mix",
                type="stacked_composition",
                title="销售额构成",
                dataset_id="retail",
                metric="gmv",
                dimension="channel",
            ),
        ],
    }


# 这组首稿有三份正确对照和五种独立偏差，专门测量修复覆盖面。
# 各列依次为总额、毛利率、两笔分项、两笔占比、报告总额和报告毛利率。
TEXT_DRAFTS = (
    (1000, 0.28, 100, 900, 10, 90, 1000, 28),
    (400, 0.25, 160, 240, 40, 60, 400, 25),
    (600, 0.3125, 120, 480, 20, 80, 600, 31.25),
    (490, 0.30, 140, 560, 20, 80, 490, 30),
    (1000, 0.25, 625, 375, 62.5, 37.5, 1000, 28),
    (200, 0.25, 150, 50, 75, 24.5, 200, 25),
    (500, 0.30, 200, 350, 40, 60, 500, 30),
    (2000, 0.075, 1000, 1000, 50, 50, 2000, 7.5),
)


def replay(rows, draft):
    total, rate, left, right, a, b, amount, pct = draft
    spec = intent("channels")
    sales, margin, mix = spec["cards"]
    sales["value"] = total
    margin["value"] = rate
    mix["value"] = total
    mix["series"] = [
        dict(label="门店", value=left, share=a),
        dict(label="电商", value=right, share=b),
    ]
    return {
        "spec": spec,
        "datasets": {"retail": rows},
        "bindings": {"retail": {"resultId": "retail"}},
        "report": (
            f"销售额 [[sales:{amount}]] 元，毛利率 [[margin:{pct}%]]，构成合计 [[mix:{total}]] 元。"
        ),
    }
