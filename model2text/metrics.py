def find_rank(predicted, target):
    for i, p in enumerate(predicted):
        if p == target:
            return i + 1
    return 0


def hit_at_k(predicted, target, k):
    return 1 if target in predicted[:k] else 0


def reciprocal_rank(predicted, target):
    rank = find_rank(predicted, target)
    return 1.0 / rank if rank > 0 else 0.0


def evaluate_single_query(predicted, target, k_values=(2, 4, 6, 8, 10)):
    rank = find_rank(predicted, target)
    rr = 1.0 / rank if rank > 0 else 0.0

    result = {
        "rank": rank,
        "rr": round(rr, 6),
    }
    for k in k_values:
        result[f"hit@{k}"] = hit_at_k(predicted, target, k)

    return result


def evaluate_all_queries(query_results, k_values=(2, 4, 6, 8, 10)):
    per_query_metrics = []
    total_rr = 0.0
    total_hits = {k: 0 for k in k_values}
    n = len(query_results)

    for qr in query_results:
        metrics = evaluate_single_query(qr["predicted"], qr["target"], k_values)
        per_query_metrics.append({
            "query_id": qr["query_id"],
            **metrics,
        })
        total_rr += metrics["rr"]
        for k in k_values:
            total_hits[k] += metrics[f"hit@{k}"]

    avg_metrics = {
        "MRR": round(total_rr / n, 4) if n > 0 else 0.0,
    }
    for k in k_values:
        avg_metrics[f"R@{k}"] = round(total_hits[k] / n, 4) if n > 0 else 0.0

    return {
        "num_queries": n,
        "k_values": list(k_values),
        "per_query": per_query_metrics,
        "average": avg_metrics,
    }


def print_metrics_summary(eval_result):
    avg = eval_result["average"]
    n = eval_result["num_queries"]
    k_values = eval_result["k_values"]

    print("\n" + "=" * 60)
    print(f"  Evaluation Metrics Summary  (Queries={n})")
    print("=" * 60)
    print(f"  MRR:    {avg['MRR']:.4f}")
    for k in k_values:
        print(f"  R@{k}:  {avg[f'R@{k}']:.4f}")
    print("=" * 60)

    print(f"\n  Per-Query Details (showing first 5 of {n}):")
    k_headers = "".join(f" {'R@' + str(k):>6}" for k in k_values)
    print(f"  {'Query ID':<45} {'Rank':>6} {'RR':>8}{k_headers}")
    print("  " + "-" * (65 + 7 * len(k_values)))
    for item in eval_result["per_query"][:5]:
        k_vals = "".join(f" {item[f'hit@{k}']:>6}" for k in k_values)
        rank_str = str(item['rank']) if item['rank'] > 0 else "N/A"
        print(f"  {item['query_id']:<45} {rank_str:>6} {item['rr']:>8.4f}{k_vals}")
    if n > 5:
        print(f"  ... ({n - 5} more queries)")


def evaluate_multi_k(query_results, k_values=(2, 4, 6, 8, 10)):
    eval_result = evaluate_all_queries(query_results, k_values=k_values)
    avg = eval_result["average"]
    mrr = avg["MRR"]

    rows = []
    for k in k_values:
        rows.append({
            "K": k,
            "R@K": avg[f"R@{k}"],
            "MRR": mrr,
        })
    return rows


def print_multi_k_summary(multi_k_rows):
    print("\n" + "=" * 45)
    print("  Metrics Summary")
    print("=" * 45)
    print(f"  {'K':>3}  {'R@K':>10}  {'MRR':>10}")
    print("  " + "-" * 33)
    for row in multi_k_rows:
        print(f"  {row['K']:>3}  {row['R@K']:>10.4f}  {row['MRR']:>10.4f}")
    print("=" * 45)