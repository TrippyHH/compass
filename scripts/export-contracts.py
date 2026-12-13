import json
import sys
from pathlib import Path

from compass_agent.main import app
from compass_agent.schemas import (
    AdhocQueryResponse,
    AnalysisCancelAck,
    AnalysisRunStatus,
    AvailableModels,
    CallRecordView,
    CallResponse,
    CatalogPage,
    DemoOverview,
    Intent,
    ModelChangePage,
    ModelComparison,
    ModelEvent,
    ModelRoute,
    ObservabilityStatus,
    ProviderPage,
    ProviderView,
    ReliabilityCatalog,
    ReliabilityEvent,
    RetailCatalog,
    RoutedCallResponse,
    RoutedModelEvent,
    RoutingFeatures,
    RoutingMetrics,
    RunDecisionView,
    RunPacket,
    RunTimelineView,
    RunUsageView,
    SavedProvider,
)

output = Path(sys.argv[1])
output.mkdir(parents=True, exist_ok=True)
schemas = {
    "demo-overview.schema.json": DemoOverview,
    "model-available.schema.json": AvailableModels,
    "model-call-record.schema.json": CallRecordView,
    "model-call-response.schema.json": CallResponse,
    "model-catalog-page.schema.json": CatalogPage,
    "model-change-page.schema.json": ModelChangePage,
    "model-event.schema.json": ModelEvent,
    "model-provider-page.schema.json": ProviderPage,
    "model-provider-view.schema.json": ProviderView,
    "model-saved-provider.schema.json": SavedProvider,
    "model-intent.schema.json": Intent,
    "model-routing-features.schema.json": RoutingFeatures,
    "model-route.schema.json": ModelRoute,
    "model-routing-metrics.schema.json": RoutingMetrics,
    "model-routed-call-response.schema.json": RoutedCallResponse,
    "model-routed-event.schema.json": RoutedModelEvent,
    "model-reliability-catalog.schema.json": ReliabilityCatalog,
    "model-reliability-event.schema.json": ReliabilityEvent,
    "model-observability-status.schema.json": ObservabilityStatus,
    "model-comparison.schema.json": ModelComparison,
    "analysis-run-packet.schema.json": RunPacket,
    "analysis-run-timeline.schema.json": RunTimelineView,
    "analysis-run-decision.schema.json": RunDecisionView,
    "analysis-run-status.schema.json": AnalysisRunStatus,
    "analysis-run-usage.schema.json": RunUsageView,
    "analysis-cancel-ack.schema.json": AnalysisCancelAck,
    "retail-catalog.schema.json": RetailCatalog,
    "adhoc-query-response.schema.json": AdhocQueryResponse,
}
for name, schema in [
    ("openapi.json", app.openapi()),
    *((name, model.model_json_schema()) for name, model in schemas.items()),
]:
    (output / name).write_text(
        json.dumps(schema, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
