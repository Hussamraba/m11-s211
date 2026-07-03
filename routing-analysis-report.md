# Routing Analysis Report

## Routing Accuracy

- Accuracy: 1.000 (15/15)

## Per-Service Metrics

- router: requests=35, error_rate=0.000, latency=avg 0.0012s
- ner-kg: requests=98, error_rate=0.000, latency=avg 0.0014s
- rag: requests=95, error_rate=0.000, latency=avg 0.0013s

## Routing Pattern

- ner-kg: 8/15 decisions (53.3%)
- rag: 7/15 decisions (46.7%)

## Cross-Service Correlation

The router generated 15 request ids across 15 driven questions and propagated each id with the X-Request-ID header on downstream calls. The same id is returned by /route and stored in /decisions for log joins.
