# Memory Evaluation Visual Report

- Total cases: 10
- Passed: 10
- Failed: 0
- Average score: 0.6457

| Case | Kind | Score | Visual | Expected | Verdict | Key details |
|---|---:|---:|---|---|---:|---|
| preference_exact_match | preference | 1.0000 | [############] | >= 1.0 | PASS | {"precision": 1.0, "recall": 1.0, "f1": 1.0} |
| preference_false_positive | preference | 0.6667 | [########....] | >= 0.6 and <= 0.7 | PASS | {"precision": 0.5, "recall": 1.0, "f1": 0.666667} |
| preference_empty_negative | preference_empty_success | 1.0000 | [############] | >= 1.0 | PASS | {"precision": 1.0, "recall": 1.0, "f1": 1.0} |
| retrieval_top1_hit | retrieval | 1.0000 | [############] | >= 1.0 | PASS | {"recall_at_1": 1.0, "recall_at_3": 1.0, "precision_at_1": 1.0, "mrr": 1.0, "ndcg": 1.0} |
| retrieval_late_hit_penalty | retrieval | 0.5667 | [#######.....] | >= 0.4 and <= 0.8 | PASS | {"recall_at_1": 0.0, "recall_at_3": 1.0, "precision_at_1": 0.0, "mrr": 0.333333, "ndcg": 0.5} |
| conflict_duplicate_correct | conflict | 1.0000 | [############] | >= 1.0 | PASS | {"precision": 1.0, "recall": 1.0, "f1": 1.0} |
| conflict_wrong_resolution | conflict | 0.0000 | [............] | <= 0.0 | PASS | {"precision": 0.0, "recall": 0.0, "f1": 0.0} |
| forgetting_full_success | forgetting | 1.0000 | [############] | >= 1.0 | PASS | {"forget_success_rate": 1.0, "false_delete_rate": 0.0, "leakage_rate": 0.0} |
| forgetting_leak_and_false_delete | forgetting | 0.0000 | [............] | <= 0.25 | PASS | {"forget_success_rate": 0.0, "false_delete_rate": 1.0, "leakage_rate": 1.0} |
| latency_sla_violation | latency | 0.2235 | [###.........] | >= 0.1 and <= 0.25 | PASS | {"p95": 1140.0, "p99": 1188.0, "sample_confidence": 0.52, "sla_score": 0.429736} |
