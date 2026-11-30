"""Shared Prefix OR (SPOR) distance encoding from the project report.

Assignment variables keep the standard x[v, label] mapping. Each vertex
has one exact prefix chain, reused by all incident edge constraints.
This is distinct from the block-based Staircase SCL construction.
"""

from time import perf_counter

from .common import Builder, assignment_constraints, check_threshold, variable


def encode_spor(graph, threshold: int, *, assignment_amo="pairwise", max_clauses=None):
    """Encode AB(G) >= threshold with one distance clause per edge/label.

    P[v, 1] aliases x[v, 1]. For j >= 2, three clauses define
    P[v, j] iff P[v, j-1] OR x[v, j]. The false P[v, 0] sentinel
    is omitted from distance clauses whose forbidden interval starts at 1.
    Prefixes include isolated vertices, matching the report's n(n-1)
    distance-auxiliary count. Assignment AMO auxiliaries are additional.
    """
    check_threshold(graph, threshold)
    started = perf_counter()
    n = graph.n
    builder = Builder(n * n, max_clauses)
    assignment_constraints(builder, n, assignment_amo)

    prefixes = []
    for vertex in range(n):
        registers = [0, variable(n, vertex, 1)]
        for label in range(2, n + 1):
            previous = registers[-1]
            assigned = variable(n, vertex, label)
            current = builder.fresh()
            builder.add(-previous, current)
            builder.add(-assigned, current)
            builder.add(-current, previous, assigned)
            registers.append(current)
        prefixes.append(registers)

    for u, v in graph.edges:
        for label in range(1, n + 1):
            left = max(1, label - threshold + 1)
            right = min(n, label + threshold - 1)
            clause = (-variable(n, u, label), -prefixes[v][right])
            if left > 1:
                clause += (prefixes[v][left - 1],)
            builder.add(*clause)
    return builder.result(graph, threshold, started)
