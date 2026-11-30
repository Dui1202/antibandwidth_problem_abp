"""SPOR report formulas, fixed-label semantics, and experiment integration."""

from itertools import permutations

import pytest
from pysat.solvers import Solver

from abp.encoding.common import ClauseLimitError
from abp.encoding.spor import encode_spor
from abp.experiment import SAT_ENCODERS, run_sat_decision, run_sat_optimization
from abp.graph import Graph
from abp.validation import validate_solution


@pytest.mark.parametrize("amo", ["pairwise", "sequential"])
@pytest.mark.parametrize("n", [2, 4, 6])
def test_report_size_counts_include_isolated_vertices(amo, n):
    graph = Graph(n, [(0, 1)])
    assignment_clauses = (2 * n + n * n * (n - 1) if amo == "pairwise"
                          else 2 * n * (3 * n - 3))
    assignment_aux = 0 if amo == "pairwise" else 2 * n * (n - 1)
    for threshold in {1, n - 1}:
        encoding = encode_spor(graph, threshold, assignment_amo=amo)
        assert encoding.n_primary_vars == n * n
        assert encoding.n_aux_vars == assignment_aux + n * (n - 1)
        assert encoding.n_clauses == assignment_clauses + 3 * n * (n - 1) + n
        assert all(0 < abs(lit) <= encoding.n_primary_vars + encoding.n_aux_vars
                   for clause in encoding.clauses for lit in clause)


@pytest.mark.parametrize("amo", ["pairwise", "sequential"])
def test_every_fixed_labeling_matches_edge_distance(amo):
    graph = Graph(4, [(0, 1), (1, 2)])  # Vertex 3 is isolated.
    for threshold in range(1, graph.n):
        encoding = encode_spor(graph, threshold, assignment_amo=amo)
        with Solver(name="g3", bootstrap_with=encoding.clauses) as solver:
            for labeling in permutations(range(1, 5)):
                assumptions = [encoding.variable(v, label)
                               for v, label in enumerate(labeling)]
                expected = all(abs(labeling[u] - labeling[v]) >= threshold
                               for u, v in graph.edges)
                assert solver.solve(assumptions=assumptions) == expected
                if expected:
                    decoded = encoding.decode(solver.get_model())
                    assert decoded == dict(enumerate(labeling))
                    assert validate_solution(graph, decoded, threshold) >= threshold


def test_prefix_registers_are_exact_even_for_isolated_vertices():
    graph = Graph(4, [(0, 1)])
    encoding = encode_spor(graph, 1)
    with Solver(name="g3", bootstrap_with=encoding.clauses) as solver:
        for labeling in permutations(range(1, 5)):
            assumptions = [encoding.variable(v, label)
                           for v, label in enumerate(labeling)]
            for vertex, label in enumerate(labeling):
                for bound in range(2, graph.n + 1):
                    register = graph.n ** 2 + vertex * (graph.n - 1) + bound - 1
                    opposite = -register if label <= bound else register
                    assert not solver.solve(assumptions=assumptions + [opposite])


def test_report_worked_example_has_four_distance_clauses():
    encoding = encode_spor(Graph(4, [(0, 1)]), 2)
    # For vertex 1: P[1,1]=x[1,1]=5; P[1,2..4]=20,21,22.
    assert encoding.clauses[-4:] == (
        (-1, -20), (-2, -21), (-3, -22, 5), (-4, -22, 20),
    )


def test_distance_auxiliaries_are_shared_across_edges():
    path = Graph(6, [(v, v + 1) for v in range(5)])
    cycle = Graph(6, [*path.edges, (0, 5)])
    first, second = encode_spor(path, 3), encode_spor(cycle, 3)
    assert first.n_aux_vars == second.n_aux_vars == 6 * 5
    assert second.n_clauses - first.n_clauses == 6


@pytest.mark.parametrize("amo", ["pairwise", "sequential"])
def test_clause_limit_matches_full_report_count(amo):
    graph = Graph(4, [(0, 1)])
    count = encode_spor(graph, 2, assignment_amo=amo).n_clauses
    assert encode_spor(graph, 2, assignment_amo=amo, max_clauses=count).n_clauses == count
    with pytest.raises(ClauseLimitError):
        encode_spor(graph, 2, assignment_amo=amo, max_clauses=count - 1)


@pytest.mark.parametrize("threshold", [True, 0, 4, 1.5])
def test_invalid_threshold_is_rejected(threshold):
    with pytest.raises(ValueError):
        encode_spor(Graph(4, [(0, 1)]), threshold)


def test_invalid_assignment_amo_is_rejected():
    with pytest.raises(ValueError, match="assignment_amo"):
        encode_spor(Graph(4, [(0, 1)]), 2, assignment_amo="invalid")


@pytest.mark.parametrize("amo", ["pairwise", "sequential"])
def test_profiled_optimization_certifies_path_optimum(amo):
    graph = Graph(4, [(0, 1), (1, 2), (2, 3)])
    summary, trials = run_sat_optimization(graph, "spor", 5, 100000, amo)
    assert summary["solution_status"] == "OPTIMAL"
    assert summary["proven_optimal"] is True
    assert summary["lower_bound"] == summary["upper_bound"] == 2
    assert validate_solution(graph, summary["labeling"]) == 2
    assert trials and all(trial["termination_reason"] == "COMPLETED" for trial in trials)


def test_preflight_clause_limit_stops_before_encoding(monkeypatch):
    graph = Graph(4, [(0, 1)])
    count = encode_spor(graph, 2, assignment_amo="sequential").n_clauses

    def unexpected_call(*args, **kwargs):
        raise AssertionError("SPOR should not be constructed above its clause cap")

    monkeypatch.setitem(SAT_ENCODERS, "spor", unexpected_call)
    trial = run_sat_decision(graph, 2, "spor", 5, count - 1)
    assert trial["solution_status"] == "UNKNOWN"
    assert trial["termination_reason"] == "CLAUSE_LIMIT"


def test_runner_records_spor_solver_version():
    from experiments.run import VERSIONS, dependency_version

    assert VERSIONS["spor"] == "python-sat"
    assert dependency_version("spor") != "unavailable"
