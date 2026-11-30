# SAT decision encodings

All four encoders answer whether `AB(G) >= t` for `1 <= t < n`.
The pairwise, staircase, and SPOR encoders use primary variable `x[v,l]`, which has
DIMACS ID `v*n + l` and means vertex `v` receives label `l`.
They add explicit pairwise exactly-one constraints for every vertex
and label, including isolated vertices. Auxiliary IDs start at `n*n + 1`.
For the benchmark, `assignment_amo="sequential"` is available on all four
encoders. It uses shared sequential-counter AMO construction for assignment
constraints. The default remains `"pairwise"` for the original reference
formulation; fixed-threshold results record both choices separately.

`encode_pairwise` adds `(!x[u,p] OR !x[v,q])` for each edge and every
`|p-q| < t`.

`encode_order` uses only primary Boolean variables `y[v,l]`, meaning
`f(v) >= l` for `2 <= l <= n`, with ID `v*(n-1) + l-1`. Monotonicity clauses
make each vertex row a threshold sequence. The label-equality predicate is
`y[v,l] AND NOT y[v,l+1]`, with true/false sentinels at the domain ends.
Pairwise inequality clauses for each label make all vertices distinct. For
each edge and possible label `p` of one endpoint, an implication requires
the other endpoint's label to be at most `p-t` or at least `p+t`.
This is our direct order-variable formulation, using the conventional
[order-encoding variable semantics](https://cspsat.gitlab.io/sugar/docs/order-encoding/).
It has `n*(n-1)` primary variables and no auxiliary variables.
With sequential assignment AMO, extra equality-indicator and counter variables
are auxiliary; order variables remain the primary variables.

`encode_staircase_scl` partitions each vertex's labels into blocks of `t` and
builds exact sequential prefix/suffix OR registers once per incident vertex.
Assignment exactly-one constraints already enforce AMO within and across the
vertex blocks. For each edge and each `t`-label window, AMZ connection clauses
forbid both endpoint registers from being true. A crossing window has one
suffix and one prefix term per endpoint, so distribution gives up to four
binary clauses. The incomplete final block uses only its actual labels.
`add_grouped_scamo` separately provides the grouped SCAMO block construction
and is checked by exhaustive Boolean truth tables; it keeps the two endpoint
literals at each label position together so it cannot create extra windows.

These implementations follow the block/register/AMZ construction in
[Truong et al., ICAART 2025](https://www.scitepress.org/Papers/2025/131246/131246.pdf),
Sections 2–4. The ABP encoder reuses vertex-side registers across edges, but
its exact CNF construction and assignment AMO choice are our implementation
decisions; do not attribute the paper's size or runtime claims to it without
measurement.

Use each result's `decode(model)` to obtain `vertex -> label`, then
`validate_solution(graph, labeling, t)` to independently check the solution.
An UNSAT result at one threshold is only a decision result, not an optimum
certificate on its own.

## Shared Prefix OR (SPOR)

`encode_spor(graph, threshold, *, assignment_amo="pairwise", max_clauses=None)`
implements the report's SPOR formulation, independently of Staircase SCL.
For each vertex `v`, it defines `P[v,j] = OR(x[v,1], ..., x[v,j])`.
`P[v,1]` aliases the first assignment variable, and `P[v,0]` is false.
For each `j=2..n`, three clauses encode the full equivalence:

```text
!P[v,j-1] OR P[v,j]
!x[v,j]   OR P[v,j]
!P[v,j]   OR P[v,j-1] OR x[v,j]
```

For each canonical edge `(u,v)` and candidate label `a`, let
`left=max(1,a-t+1)` and `right=min(n,a+t-1)`. Add

```text
!x[u,a] OR !P[v,right] OR P[v,left-1]
```

The third literal is omitted when `left=1`; no DIMACS literal `0` is emitted.
Exactly-one assignment makes forbidden-interval membership equivalent to
`P[v,right] AND NOT P[v,left-1]`. Both directions of the prefix equivalence
are necessary: unconstrained prefix bits could otherwise admit invalid labels.
One orientation per edge is sufficient because every label of `u` is checked.

Prefixes are constructed for **all vertices, including isolated vertices**, so
the size agrees with the report. With `n` vertices and `m` edges, the encoding
has `n^2` primary variables, `n(n-1)` prefix auxiliaries, `3n(n-1)` prefix clauses,
and exactly `mn` distance clauses before any solver preprocessing. Prefix
auxiliaries are shared across edges and independent of `t` and `m`.

With default pairwise assignment AMO, the total clause count is
`2n + n^2(n-1) + 3n(n-1) + mn`, and there are no other auxiliary variables.
With sequential assignment AMO, add `2n(n-1)` assignment auxiliaries; the total
clause count is `2n(3n-3) + 3n(n-1) + mn`. These counts describe this implementation,
which keeps the final prefix register and emits all `mn` distance clauses.

### Usage

```python
from abp.encoding.spor import encode_spor
from abp.graph import Graph
from abp.solving.sat import solve_sat
from abp.validation import validate_solution

graph = Graph(4, [(0, 1), (1, 2), (2, 3)])
decision = solve_sat(graph, 2, encode_spor, timeout_seconds=5)
assert validate_solution(graph, decision.labeling, 2) == 2
```

The measured experiment API also accepts `method="spor"` through
`run_sat_decision` and `run_sat_optimization`. For example:

```bash
python experiments/run.py --sat-methods spor --exact-methods cp_sat --output results/spor_benchmark
```

Use a new result directory: adding a method to an old run is not a compatible
resume configuration. The command is opt-in; the default three-method benchmark
and historical results are unchanged. The legacy publication figures still use
their original method presets, so SPOR CSV rows need a corresponding plotting
extension before claiming a publication comparison.

Tests compare all nonempty simple graphs through four vertices against a
permutation oracle, cover six-vertex boundary families, fix individual labelings
under both assignment AMO choices, verify exact prefix semantics (including
isolated vertices), and check counts, clause limits, decoding, solver metadata,
and optimality certification. Correctness checks are not performance evidence.
