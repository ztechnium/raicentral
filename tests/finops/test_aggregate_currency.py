"""aggregate_spans must never invent a currency (plan: KPI correctness)."""

from types import SimpleNamespace

from rai_gateway.finops.metering import aggregate_spans


def _span(currency, cost=1.0):
    return SimpleNamespace(
        currency=currency,
        metering_source="GATEWAY",
        input_tokens=0,
        output_tokens=0,
        total_tokens=0,
        span_type="MODEL_CALL",
        duration_ms=None,
        cost_state="BILLED",
        billed_cost=cost,
        actual_cost=cost,
        metered_cost=None,
        estimated_cost=None,
    )


def test_no_spans_has_no_currency():
    assert aggregate_spans([])["currency"] is None


def test_single_currency_is_reported():
    assert aggregate_spans([_span("EUR"), _span("EUR")])["currency"] == "EUR"


def test_mixed_currencies_are_flagged_not_summed_as_usd():
    assert aggregate_spans([_span("EUR"), _span("USD")])["currency"] == "MIXED"


def test_span_without_currency_does_not_default_to_usd():
    assert aggregate_spans([_span(None)])["currency"] is None
