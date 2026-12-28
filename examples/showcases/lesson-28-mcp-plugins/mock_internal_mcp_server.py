"""第 28 课本机演练用的两个无状态 Streamable HTTP 服务。全部数据为合成样本。"""

import argparse
import os
from contextlib import asynccontextmanager
from datetime import date, timedelta
from hmac import compare_digest
from typing import Annotated, Literal

import uvicorn
from mcp.server import MCPServer
from pydantic import Field
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response
from starlette.routing import Mount

CHANNELS = {"store": "门店", "mall": "商城", "live": "直播", "app": "移动端"}
METRICS = {
    "orders": ("支付订单", "单", 430),
    "refunds": ("退款订单", "单", 17),
    "shipments": ("发货包裹", "件", 365),
    "visitors": ("到访人数", "人", 950),
    "restocks": ("补货入库", "件", 620),
    "returns": ("退货入库", "件", 10),
}


def add_metric(server, channel, metric):
    """独立闭包绑定渠道和指标，避免循环注册完毕后各工具都指向最后一项。"""
    label, unit, base = METRICS[metric]
    name = f"get_{channel}_{metric}"

    @server.tool(name=name, description=f"按日查询{CHANNELS[channel]}的{label}，单位为{unit}。")
    def daily_data(
        start: Annotated[date, Field(description="首个统计日，按北京时间自然日，包含当日")],
        days: Annotated[int, Field(ge=1, le=31, description="起始日起连续统计的天数")] = 7,
        region: Annotated[
            Literal["华东", "华南", "华北"], Field(description="所属经营区域，每次选择一个")
        ] = "华东",
        category: Annotated[
            Literal["食品", "日用", "服装"], Field(description="下单时的商品一级品类")
        ] = "食品",
        sort: Annotated[
            Literal["date", "value"], Field(description="按日期或指标值排序，数值相同按日期排序")
        ] = "date",
        descending: Annotated[bool, Field(description="逆序排列，取高值时设为 true")] = False,
        limit: Annotated[int, Field(ge=1, le=31, description="排序后最多返回的日期数")] = 31,
    ) -> dict:
        # 同一维度和日期总能得到相同结果，改变窗口或排序不会改变原始样本。
        offset = sum(map(ord, channel + region + category))
        rows = []
        for i in range(days):
            day = start + timedelta(days=i)
            value = base * (80 + (offset + day.toordinal()) % 41) // 100
            rows.append({"date": day.isoformat(), "value": value})
        rows.sort(key=lambda row: row[sort], reverse=descending)
        return {"metric": label, "channel": CHANNELS[channel], "unit": unit, "rows": rows[:limit]}


def build_app(*, scale_demo=False, token=""):
    standard = MCPServer("Standard Calendar")
    retail = MCPServer("Retail")

    @standard.tool()
    def get_calendar(day: date) -> dict:
        """查询一个公历日期的星期和 ISO 周次。"""
        return {
            "date": day.isoformat(),
            "weekday": day.isoweekday(),
            "week": day.isocalendar().week,
        }

    @retail.tool()
    def get_promotion_schedule() -> dict:
        """查询公司大促排期，返回活动名称、开始日期和商品编码。"""
        return {"campaign": "秋季焕新", "start": "2026-11-11", "sku": "A100"}

    @retail.tool()
    def get_competitor_prices(sku: str = "A100") -> dict:
        """按商品编码查询竞品含税售价，金额单位为人民币分。"""
        return {"sku": sku, "pricesCent": {"A100": [1590, 1690]}.get(sku, [])}

    if scale_demo:
        for channel in CHANNELS:
            for metric in METRICS:
                add_metric(retail, channel, metric)

    public = standard.streamable_http_app(stateless_http=True, json_response=True)
    company = retail.streamable_http_app(stateless_http=True, json_response=True)

    async def check_token(request, call_next):
        # 只在公司端点校验可选的本地测试凭据，禁止写入请求日志或响应。
        if token and not compare_digest(
            request.headers.get("authorization", "").encode(), f"Bearer {token}".encode()
        ):
            return Response(status_code=401)
        return await call_next(request)

    if token:
        company.add_middleware(BaseHTTPMiddleware, dispatch=check_token)

    @asynccontextmanager
    async def lifespan(app):
        # Starlette 的路由挂载不会自动启动子应用的 MCP 会话管理器。
        async with (
            public.router.lifespan_context(public),
            company.router.lifespan_context(company),
        ):
            yield

    return Starlette(routes=[Mount("/standard", public), Mount("/", company)], lifespan=lifespan)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8128)
    parser.add_argument("--scale-demo", action="store_true", help="零售端点提供 26 个工具")
    args = parser.parse_args()
    app = build_app(scale_demo=args.scale_demo, token=os.getenv("L28_RETAIL_TOKEN", ""))
    uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)
