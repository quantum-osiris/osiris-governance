# OSIRIS × BLUEQUBIT — Enhanced Research Grant Proposal

## Verifiable Quantum Intelligence: Scalable Quantum Error Correction, Adversarial Classical Simulation, and Cryptographic Execution Provenance

**Quantum Compute Sponsorship & Research Collaboration Proposal**

| Document Specification | Details |
| :--- | :--- |
| **Reference** | `OSIRIS-GRANT-PROP-BQ-2026-V2` |
| **Date** | November 30, 2026 |
| **Lead Organization** | Agile Defense Systems LLC (CAGE `9HUP5`) |
| **Collaborating Organization** | VaultMind Technologies (Consequence-Authority & Policy Enforcement Integration) |
| **Principal Investigator** | Devin Phillip Davis |
| **Research Ecosystem** | Quantum Agent Lab / DNA-Lang / OSIRIS |
| **Research Duration** | 90 days from resource activation |
| **Requested Allocation** | `75 GPU-hours` + `3,600 QPU seconds` (or `10 GPU-hours` + `300 QPU seconds` Option C Feasibility Pilot) |
| **Research Classification** | Open, reproducible computational research |
| **Contact** | `devin@quantumosiris.com` |

---

## Abstract

The emergence of AI-assisted quantum algorithm discovery creates an increasingly important scientific challenge: the ability to generate novel computational hypotheses now exceeds the ability to rigorously validate them. Quantum research requires not only access to larger computational substrates, but also reliable experimental controls, independent classical reference models, reproducible execution workflows, and transparent evidence supporting scientific conclusions.

Agile Defense Systems LLC proposes a research initiative integrating BlueQubit's heterogeneous quantum simulation infrastructure (`bluequbit` Python SDK `0.19.1b1`) with the OSIRIS governed execution architecture and DNA-Lang quantum compilation framework. The proposed program will investigate quantum error correction, structured Hamiltonian synthesis, hardware-aware circuit optimization, and the limitations of approximate classical simulation through a coordinated campaign spanning GPU state-vector simulation (`gpu`), matrix product states (`mps.gpu`, `mps.cpu`), Pauli-path propagation (`pauli-path`), and physical quantum processors (`quantum`).

Every experimental campaign will be designed around write-ahead preregistration, content-addressed RFC 8785 (JCS) execution manifests, independently evaluated results, and explicit scientific claim classification. The central research objective is to establish whether AI-assisted, physics-constrained quantum compilation and heterogeneous execution can deliver measurable improvements in circuit efficiency, experimental reproducibility, and error suppression under controlled computational budgets—and to establish a rigorous computational environment capable of determining when such claims are supported, unsupported, or refuted.

**This proposal does not assume quantum advantage. It establishes a framework for testing it.**

---

## 1. Executive Summary

### 1.1 Research Vision

OSIRIS is being developed as a governed scientific computing environment connecting artificial intelligence, classical computation, and quantum hardware through a unified execution and evidence architecture. Its distinguishing research proposition is that computational intelligence must be accompanied by verifiable execution integrity.

The proposed BlueQubit collaboration extends this architecture beyond local computational constraints by introducing managed quantum simulation and hardware resources into the existing research workflow. The initiative combines five complementary capabilities:

- **DNA-Lang**: Physics-aware quantum circuit representation and structured compilation.
- **OSIRIS**: Governed execution, experimental orchestration, and RFC 8785 (JCS) evidence management (`osiris-cli`, `osiris-governance`, `osiris-qec`).
- **Quantum Agent Lab**: Browser-based research, visualization, receipt verification, and experimental design (`https://www.quantumagentlab.com`).
- **VaultMind**: Proposed isolated consequence-authority and pre-execution policy enforcement integration (current-admissibility, target context verification, and authority non-amplification).
- **BlueQubit**: High-performance classical quantum simulation (`cpu`, `gpu`, `mps.cpu`, `mps.gpu`, `pauli-path`) and physical quantum execution (`quantum`).

The resulting research environment will investigate the complete computational lifecycle from hypothesis formation to independently reproducible scientific evidence.

### 1.2 Requested Resources

Agile Defense Systems requests a targeted allocation equivalent to:

- **15 GPU-hours** (`20.0%`) for exact state-vector simulation (`gpu`).
- **25 GPU-hours** (`33.3%`) for matrix product state simulation (`mps.gpu`).
- **35 GPU-hours** (`46.7%`) for Pauli-path observable simulation (`pauli-path`).
- **3,600 QPU execution seconds** (`60 minutes`) for physical hardware validation (`quantum`).

The allocation may alternatively be provided through equivalent BlueQubit compute credits, subject to backend availability and billing methodology. **A smaller initial feasibility pilot allocation (`10 GPU-hours + 300 QPU seconds`, Option C) is also explicitly welcomed**, with subsequent resources released following demonstrated milestones.

---

## 2. Existing Scientific Foundation

This proposal builds upon reported, publicly deposited experimental campaigns rather than relying exclusively on prospective architecture or untested theoretical claims.

### 2.1 Structured Non-Abelian Lattice Gauge Simulation

- **Experiment Identifier**: `OSIRIS-BT2T-003-FEZ` (write-ahead commit `82cfd46a`, IBM job `dc38nreq4uuc73a6g0k0`)
- **Platform**: IBM Quantum Heron r2 — `ibm_fez` (`156` qubits)
- **Public Research Artifact**: <https://zenodo.org/records/24525501> (`10.5281/zenodo.24525501`)

The research investigated maximal-tree gauge fixing and structured Hamiltonian synthesis for a single-plaquette Kogut–Susskind lattice gauge model over the binary tetrahedral group $2T$ ($|2T| = 24$).

| Experimental Metric | Reported Result |
| :--- | :--- |
| Algebraic verification checks | `34/34` |
| Original four-link configuration space ($|2T|^4$) | `331,776` |
| Gauge-fixed physical holonomy states | `24` |
| Gauge-fixed encoding | `5 qubits` ($2^5 = 32$, `8` padded unused states) |
| Numerical agreement under tested gauge transformations | `2.27 × 10⁻¹⁵` |
| Hardware measurement shots (`240` PUBs × `256` shots, `19 s` QPU) | `61,440` |
| Disjoint processor placements evaluated | `10` (`50` transmons) |
| Structured native `CZ` count | `40` |
| Generic dense comparator `CZ` count | `2,727` |
| Native `CZ` reduction ratio | `68.18×` |
| Structured inversion fidelity (top echo-ranked patch `pid=0`) | `0.8503` (`85.03%`) |
| Dense comparator inversion fidelity | `0.0417` (`1/24` uniform baseline) |

**Scientific significance:** The results motivate further investigation of how symmetry reduction, physics-aware encoding, and structured synthesis can reduce quantum execution costs and improve observable fidelity. These results represent a **scoped circuit-compilation advantage over the evaluated generic dense comparator, not demonstrated computational quantum advantage over classical methods**. BlueQubit's simulation infrastructure would enable stronger classical baselines, larger multi-plaquette structured circuit families (e.g., `OSIRIS-BT2T-004` 10-qubit ladder), and controlled scaling studies.

### 2.2 Drift-Aware Quantum Hardware Characterization

- **Public Research Artifacts**: <https://zenodo.org/records/24525501> (`OSIRIS-BT2T-003-FEZ`) and <https://doi.org/10.5281/zenodo.24486928>

During the second hardware execution window (`dc38nreq4uuc73a6g0k0`, `3.76 hours` after Window 1 `dc35e35s2omc738cvcug`), hub transmon `q7` developed an unflagged `31.12%` readout fault affecting the frozen-calibration top-ranked placement (`pid=1`). In that drifted window, an experimentally evaluated live 16-`CZ` echo-based selection protocol demonstrated improved placement ranking relative to frozen calibration metadata:

| Placement-Selection Metric (Drifted Window 2, `dc38nreq4uuc73a6g0k0`) | Reported Result |
| :--- | :--- |
| Frozen calibration Spearman correlation ($\rho_{\text{cal}}$) | `0.4545` |
| Live echo-based Spearman correlation ($\rho_{\text{echo}}$) | `0.9483` |
| Correlation improvement ($\Delta\rho$) | `+0.4938` |
| Observed top-1 echo selection regret (vs. `0.3610` frozen-cal regret) | `0.0000` |

*Transparency note:* In Pilot Window 1 (`dc35e35s2omc738cvcug`), when calibration metadata was fresh and `q7` had not yet drifted, frozen calibration correlated slightly higher than unnormalized echo ($\rho_{\text{cal}} = 0.7818$ vs. $\rho_{\text{echo}} = 0.7212$, $\Delta\rho = -0.0606$, with `0.0000` top-1 regret for both; two-window mean $\Delta\rho = +0.2166$). The proposed research (WP4) will test whether live echo screening generalizes across independent calibration windows, processor regions, and circuit families under preregistered confirmatory protocols.

### 2.3 Quantum Error Correction

- **Public Research Artifacts**:
  - `OSIRIS-QEC-REP5-FEZ` / `SOFTMWPM` ($d=3$ vs. $d=5$ dynamic repetition code on `ibm_fez`, job `dc3bmlinj2vs73di19s0`, `36,864` shots, mean $\bar{\Lambda}_{3\to 5} = 2.1209$): <https://doi.org/10.5281/zenodo.24531362>
  - `OSIRIS-QEC-REP3-FEZ` / `OSIRIS-ECHO-FEZ` (`49,152` shots on `ibm_fez`): <https://doi.org/10.5281/zenodo.24524910>
  - Pre-execution stabilizer screening & 5-qutrit $|2\rangle$ leakage requirements: <https://doi.org/10.5281/zenodo.24520746>

Existing write-ahead preregistered dynamic repetition-code experiments comparing distance-three (`[[3,1,3]]`) and distance-five (`[[5,1,5]]`) configurations on IBM's 156-qubit Heron architecture provide the starting point for a larger investigation of:

- Logical bit-flip error suppression across increasing code distances ($d \in \{3, 5, 7, 9\}$).
- Repeated syndrome extraction, mid-circuit measurement, and conditional operations.
- Drift- and streak-aware soft-weight minimum-weight perfect matching (MWPM) decoder performance.
- Correlated physical noise, readout telegraphing, and measurement-induced disturbance.
- Space-time stabilizer scaling across MPS (`mps.gpu`) and Pauli-path (`pauli-path`) simulation substrates.

Repetition-code distance will be identified explicitly with respect to the **protected classical/bit-flip (or phase-flip) error channel** rather than represented as full fault-tolerant protection against arbitrary $SU(2)$ quantum errors.

### 2.4 Research Integrity and Negative Results

A critical differentiator of OSIRIS is its commitment to preserving unsupported, null, and refuted experimental outcomes in public Zenodo scorecards and the `osiris-cli` claims register:

| Research Area | Reported Disposition |
| :--- | :--- |
| Six-state teleportation fidelity of `0.7732` | **Supported** within tested protocol |
| GHZ entanglement, `2–5` qubits | **Supported** |
| GHZ entanglement, `6–8` qubits | **Borderline / unresolved** (targeted for replication) |
| Positive cross-entropy benchmarking | **Supported** within evaluated circuits |
| Scrambling distribution changes (`XTOP-006`) | **Supported** within tested configuration |
| Multi-pair `ZZ` periodicity hypothesis | **Refuted** |
| Proposed $\tau$-phase peak mechanism (`τ₀ ≈ 46 μs`) | **Refuted** under evaluated conditions |
| Torino Zeno endpoint improvement | **Refuted** |
| `136-bit` negentropy gap on `156` qubits | **Refuted** (published erratum: finite-shot sampling-ceiling artifact, `10.5281/zenodo.23213023`) |
| Phase-conjugation hypothesis (`θ_lock = 51.843°`) | **Refuted / quarantined** |

Negative results will continue to be treated as scientifically valuable deliverables rather than concealed or excluded from publication.

---

## 3. Central Research Hypotheses

- **H1 — Physics-Constrained Compilation**: Structured compilation incorporating symmetry, commutation relationships, maximal-tree gauge fixing, and domain-specific circuit transformations reduces native two-qubit gate counts and circuit depth while maintaining numerical agreement with independently evaluated reference models.
  - *Primary metrics*: Two-qubit gate count, circuit depth, state fidelity, observable error, compilation time, and estimated vs. measured execution cost.
- **H2 — Quantum Error Suppression**: Increasing repetition-code distance and incorporating drift-aware soft-weight syndrome decoding reduces logical error rates per round under specified physical noise regimes.
  - *Primary metrics*: Logical error rate per round, physical error rate, decoder accuracy, syndrome consistency, 95% confidence intervals, and suppression factor $\Lambda_{d \to d+2}$.
- **H3 — Heterogeneous Simulation Efficiency**: An adaptive backend-selection strategy combining exact state-vector (`cpu`, `gpu`), tensor-network (`mps.gpu`, `mps.cpu`), and Pauli-path (`pauli-path`) simulation reduces compute consumption while maintaining experimentally defined observable tolerances.
  - *Primary metrics*: Observable estimation error, runtime, GPU-hour consumption, memory footprint, bond-dimension / truncation convergence sensitivity, and accuracy per compute credit.
- **H4 — Drift-Aware Hardware Placement**: Live, low-overhead stabilizer/echo hardware characterization improves processor placement ranking compared with frozen calibration-based selection across drift-affected hardware windows.
  - *Primary metrics*: Spearman ranking correlation, held-out top-1 placement regret, observable fidelity, characterization shot overhead, and stability across independent calibration cycles.
- **H5 — Governed Experimental Reproducibility**: Content-addressed RFC 8785 experiment manifests, pre-execution consequence gating, and independently replayable evidence receipts improve detection of execution inconsistencies, unauthorized modifications, and reporting errors.
  - *Boundary note*: This hypothesis concerns execution integrity and auditability; cryptographic signatures do not independently establish physical quantum correctness.

---

## 4. Proposed System Architecture

The research architecture incorporates two local classical execution substrates and BlueQubit's managed computational backends:

### 4.1 Node Alpha — Mobile Research Substrate (`Android ARM64`)
- Researcher interaction, experiment inspection, local RFC 8785 manifest validation, offline archive access, authenticated execution requests, and independent receipt verification (`osiris-edge-bridge`).
- Explicit key-storage tier attestation (`APP_PRIVATE_SOFTWARE_ED25519`, `hardware_backed: false` unless StrongBox/TEE hardware backing is independently validated).
- Functions strictly as a governed interface and verification substrate; large-scale quantum simulations are delegated to computationally appropriate backends.

### 4.2 Node Beta — Workstation Research Substrate (`Linux / WSL2 x86-64`)
- DNA-Lang compilation, local reference simulation (`qiskit`, `stim`), AI-assisted circuit synthesis, deterministic circuit optimization, governed BlueQubit SDK (`0.19.1b1`) orchestration, statistical evaluation, and append-only SHA-256 evidence ledger management.

### 4.3 Managed Computational Substrate — BlueQubit
- GPU-accelerated exact state-vector simulation (`gpu`), matrix product state approximation (`mps.gpu`, `mps.cpu`), Pauli-path observable propagation (`pauli-path`), supported physical QPU execution (`quantum`), pre-flight `estimate()` cost/runtime telemetry, and cross-backend validation.

---

## 5. Cryptographic Execution and Evidence Architecture

The OSIRIS × VaultMind governed execution pipeline enforces five deterministic verification layers:

1. **Layer 1 — Scientific Intent (`EXECUTION_INTENT`)**: Every campaign begins with a write-ahead machine-readable preregistration specifying the falsifiable hypothesis, circuits, classical baselines, primary/secondary endpoints, statistical plan, random seeds, pass/fail thresholds, compute ceilings, and stopping rules.
2. **Layer 2 — Compilation & RFC 8785 Canonicalization**: DNA-Lang or Qiskit circuits are lowered into target-compatible representations (converting raw OpenQASM 2.0/3.0 into validated SDK `QuantumCircuit` objects and rejecting unsupported dynamic-circuit assumptions) and bound to canonical SHA-256 digests via RFC 8785 JSON Canonicalization Scheme (`JCS`).
3. **Layer 3 — Pre-Execution Consequence & PQC Authorization (`AUTH_DISPOSITION`)**: Validated through the OSIRIS `SYS-021` gate and VaultMind 3-pillar consequence authority (*Current-Admissibility*, *Target Context Verification*, and *Authority Non-Amplification*), supporting CNSA 2.0 hybrid `ML-DSA-65 + Ed25519` operator grants (`PQCEnclaveGate`) and single-use replay/conflict protection. Unauthorized, escalated, or budget-exceeding payloads fail closed prior to `EXECUTION_START`.
4. **Layer 4 — Heterogeneous Computational Execution (`EXECUTION_START` → `RESULT_COMPLETED`)**: Workloads execute across `cpu`, `gpu`, `mps.cpu`, `mps.gpu`, `pauli-path`, or Tier 3-gated `quantum`, recording `PENDING`, `QUEUED`, `RUNNING`, `COMPLETED`, `CANCELED`, and terminal failure states distinctly.
5. **Layer 5 — Reconciled Evidence & Claim Evaluation (`RECEIPT_INCLUDED`)**: Execution receipts (`osiris.bluequbit.disposition.v1` / `osiris.evidence-receipt.v2`) bind the manifest digest, compiled circuit digest, execution parameters, provider `job_id`, backend metadata, raw output digest, statistical evaluation, and claim disposition—never asserting completion or `HARDWARE_ATTESTED` until provider status reconciles to `COMPLETED`.

---

## 6. Research Work Packages

### WP1 — Exact Quantum Reference Simulation (`gpu`)
- **Target Range**: `12–36` qubits (subject to device memory and state-vector output limits).
- **Activities**: Exact reference-state generation, XEB probability evaluation, six-state teleportation verification with entanglement-off/feed-forward-off controls, structured $2T$ gauge-group Hamiltonian synthesis, circuit equivalence testing, and noiseless vs. noisy reference evaluation.
- **Allocation**: `15 GPU-hours` (`~500` planned runs).

### WP2 — Tensor-Network Quantum Error Correction (`mps.gpu`, `mps.cpu`)
- **Target Range**: `5–50` qubits.
- **Activities**: Distance-dependent repetition-code scaling ($d \in \{3, 5, 7, 9\}$), stabilizer extraction circuits, quasi-1D quantum code architectures, entanglement sensitivity, logical error estimation, and selected heavy-hex topology studies.
- **Bond-Dimension Convergence Sweep**: $\chi \in \{32, 64, 128, 256\}$, benchmarked against WP1 exact references where feasible.
- **Allocation**: `25 GPU-hours` (`~1,200` planned runs).

### WP3 — Large-Scale Pauli-Path Simulation (`pauli-path`)
- **Target Range**: `14–60` qubits.
- **Activities**: High-depth stabilizer observables, Clifford + non-Clifford circuit families, space-time QEC observable propagation, truncation convergence studies (`pauli_path_truncation_threshold >= 10⁻⁵`, transpilation levels `0–3`), and Track 2 adversarial classical stress-testing of candidate quantum utility circuits.
- **Allocation**: `35 GPU-hours` (`~800` planned runs).

### WP4 — Physical Quantum Hardware Validation (`quantum`)
- **Target Range**: `12–27` qubits initially.
- **Activities**: Hardware-aware structured circuit execution, multi-window live placement-selection experiments (`OSIRIS-ECHO`), physical noise characterization, logical error suppression, simulator-to-hardware comparisons, and provider job receipt reconciliation. Dynamic circuit experiments proceed strictly where backend mid-circuit measurement, reset, and feed-forward support is verified.
- **Allocation**: `3,600 QPU seconds` (`~150` planned runs).

### WP5 — Exploratory Leakage-Aware Quantum Modeling
- Subject to completion of WP1–WP4, investigates encoded five-qutrit models targeting $|2\rangle$-state leakage on qubit simulators, explicitly separating *encoded qutrit simulation*, *modeled leakage channels*, *physical leakage characterization*, and *hardware leakage mitigation* without assuming native qutrit control on qubit backends.

---

## 7. Compute Allocation and Budget Justification

| Work Package / Module | Qubits | Planned Runs | Requested Allocation | Share of GPU Budget |
| :--- | :--- | :--- | :--- | :--- |
| **WP1**: Exact state-vector reference (`gpu`) | `12–36` | `500` | `15 GPU-hours` | `20.0%` |
| **WP2**: MPS quantum error correction (`mps.gpu`) | `5–50` | `1,200` | `25 GPU-hours` | `33.3%` |
| **WP3**: Pauli-path propagation (`pauli-path`) | `14–60` | `800` | `35 GPU-hours` | `46.7%` |
| **WP4**: Physical hardware validation (`quantum`) | `12–27` | `150` | `3,600 QPU seconds` | `60 QPU min` |
| **Total Program** | **`5–60`** | **`2,650`** | **`75 GPU-hours + 3,600 QPU seconds`** | **`100.0%`** |

*Note:* Workload counts represent planning targets rather than guaranteed throughput; final counts are governed by pilot benchmarking, `BQClient.estimate()` cost previews, and statistical stopping rules.

### 7.1 Why Managed Computational Resources Are Necessary
Exact double-precision complex state-vector storage scales as $16 \times 2^N$ bytes (`30Q ≈ 16 GiB`, `36Q ≈ 1 TiB`, `40Q ≈ 16 TiB`, `60Q ≈ 16 EiB`), excluding runtime overhead. While local Node Beta execution handles development and $\le 24\text{Q}$ reference checks, `25–60Q` campaigns require managed GPU state-vector, MPS tensor-network, and Pauli-path backends—making BlueQubit's unified SDK an ideal environment for evaluating exact-vs-approximate simulation tradeoffs.

### 7.2 Resource Conservation Controls
Every campaign enforces: (1) local Qiskit/Stim validation before cloud submission, (2) deterministic gate cancellation, (3) content-addressed SHA-256 result caching & duplicate workload rejection, (4) backend option compatibility checks, (5) `BQClient.estimate()` pre-flight budget caps on `cpu`/`gpu`/`quantum`, (6) small-scale pilot runs before batch scaling, (7) preregistered statistical stopping rules, and (8) per-experiment cost accounting.

---

## 8. Open-Source BlueQubit Provider Integration (`osiris_cli.providers.bluequbit_adapter`)

The open-source OSIRIS BlueQubit adapter targets BlueQubit Python SDK `0.19.1b1` (`BQClient`) across `cpu`, `gpu`, `mps.cpu`, `mps.gpu`, `pauli-path`, and `quantum`:

- **Typed Result Disambiguation**: Explicitly distinguishes `sampled_counts`, `exact_probabilities`, `approximate_probabilities`, `statevector` ($\le 16\text{Q}$ SHA-256 digest), `expectation_value` (`pauli_sum`), `incomplete_non_terminal`, and `failed_terminal` states.
- **Circuit Canonicalization**: Converts OpenQASM 2.0 and OpenQASM 3.0 strings into validated Qiskit `QuantumCircuit` objects before submission (preventing accidental misinterpretation as stored competition IDs) while computing `source_sha256` and `compiled_sha256`.
- **Pre-Flight `estimate()` Gate**: Invokes `BQClient.estimate()` prior to `cpu`, `gpu`, and `quantum` runs and aborts fail-closed if estimated runtime or USD cost exceeds policy ceilings.
- **Credential Isolation**: Actively scans tags, options, metadata, and receipts to ensure `BLUEQUBIT_API_TOKEN` and approval secrets never enter signed artifacts, repositories, or public deposits.
- **Reconciled Provenance**: Simulator runs strictly emit `disposition="SIMULATED"` (`hardware=False`); Tier 3 `quantum` runs require cryptographic operator approval and emit `HARDWARE_ATTESTED` (`PROVIDER_JOB_RECONCILED` or `PROVIDER_DEVICE_ATTESTED`) **only** after `run_status == "COMPLETED"` is reconciled with a valid provider `job_id`.

---

## 9. Experimental Methodology and Acceptance Criteria

### 9.1 Independent Baselines
Campaigns compare against: exact CPU/GPU state-vector references, independent Clifford/Stim stabilizer baselines, generic vs. physics-constrained synthesis comparators, depolarizing/readout noise models, matched hardware null controls, frozen vs. live calibration rankings, and multi-threshold MPS/Pauli-path convergence sweeps.

### 9.2 Statistical Requirements
Every primary study specifies preregistered endpoints, 95% confidence intervals (Wilson binomial / bootstrap), effect sizes, independent random seeds, held-out circuit families, Holm–Bonferroni multiple-comparison corrections where applicable, sensitivity analyses, and explicit reporting of failed or inconclusive runs.

### 9.3 Proposed Engineering & Scientific Acceptance Targets

| Research Dimension | Proposed Acceptance Target |
| :--- | :--- |
| Exact small-circuit reference agreement | Numerical tolerance ($\le 10^{-10}$ noiseless state/probability agreement) locked pre-execution |
| Approximate observable estimation | Target absolute observable error $\le 0.01$ on designated benchmark cases across $\chi$ / threshold sweeps |
| Experiment provenance | `100%` RFC 8785 JCS receipt & hash-chain coverage for accepted campaign runs |
| Unauthorized payload testing | `100%` fail-closed rejection across malformed, escalated, replayed, or over-budget test fixtures |
| Independent reproducibility | Deterministic offline replay and digest verification of released reference manifests |
| QEC improvement | Statistically supported logical error suppression ($\Lambda > 1$) against matched bare/uncorrected controls |
| Hardware placement | Ranking correlation & regret evaluated strictly on held-out placements and independent calibration windows |
| Resource governance | Zero unauthorized compute-budget overruns (`estimate()` + VaultMind ceiling enforcement) |

*Failure to achieve any target will be recorded and analyzed transparently rather than reclassified as success.*

### 9.4 Scientific Claim Classification
Every experimental conclusion is assigned one of six formal dispositions:
`SUPPORTED` · `PARTIALLY_SUPPORTED` · `INCONCLUSIVE` · `NOT_DETECTED` · `REFUTED` · `QUARANTINED`.

---

## 10. Ninety-Day Research Roadmap

### Phase I — Integration and Reference Validation (`Days 1–30`)
- Validate open-source `GovernedBlueQubitAdapter` (`0.19.1b1`) across `cpu`, `gpu`, `mps.cpu`, `mps.gpu`, `pauli-path`, and `quantum` interfaces.
- Establish WP1 exact state-vector reference benchmarks (`12–36Q`), small-scale `estimate()` cost calibration, RFC 8785 receipt reconciliation, and preregistered Phase II/III manifests.
- **Deliverables**: Provider integration report, reproducible reference benchmark suite, initial execution evidence dataset, and calibrated resource forecast.

### Phase II — Simulation Scaling and Adversarial Validation (`Days 31–60`)
- Execute WP2 MPS bond-dimension convergence sweeps ($\chi \in \{32, 64, 128, 256\}$) on repetition-code and stabilizer workloads (`5–50Q`).
- Execute WP3 Pauli-path truncation convergence (`>= 10⁻⁵`) and Track 2 classical adversarial benchmarks (`14–60Q`), comparing resource-to-accuracy tradeoffs and dual-substrate receipt verification.
- **Deliverables**: QEC scaling benchmark dataset, classical simulation comparison report, approximation error analysis, and preliminary research manuscript.

### Phase III — Hardware Validation and Public Release (`Days 61–90`)
- Execute Tier 3-gated WP4 physical QPU workloads (`12–27Q`), comparing hardware observations against WP1–WP3 classical predictions and evaluating multi-window drift-aware placement (`OSIRIS-ECHO`).
- Reconcile raw results, statistical evaluations, and scientific claim classifications for public release.
- **Deliverables**: Hardware validation report, open-source BlueQubit provider adapter release, reproducible experiment manifests, public benchmark datasets, versioned Zenodo deposit, and manuscript prepared for peer review.

---

## 11. Strategic Value to BlueQubit

- **Scientific Value**: A publicly inspectable benchmark suite spanning quantum error correction, structured non-Abelian gauge simulation, and approximate classical simulation (`gpu`, `mps.gpu`, `pauli-path`, `quantum`).
- **Engineering Value**: A tested, open-source governed Python SDK (`0.19.1b1`) integration demonstrating pre-flight `estimate()` cost governance and RFC 8785 content-addressed provenance across workstation, web IDE, and mobile verification clients.
- **Benchmarking Value**: Empirical accuracy, runtime, convergence, and credit-efficiency data across exact state-vector, MPS, and Pauli-path engines.
- **Research Integrity & Visibility**: Technical reports, open Zenodo datasets, and manuscript acknowledgments preserving supported, null, and refuted hypotheses alike. *(Any representation of formal partnership or endorsement remains subject to mutual written approval.)*

---

## 12. Risk Management

- **Approximate simulation error**: Mitigated via $\chi$ / truncation convergence sweeps and exact $\le 36\text{Q}$ `gpu` references.
- **Backend capability constraints**: Mitigated via Phase I compatibility checks and dynamic-circuit capability gating.
- **Hardware calibration drift**: Mitigated via repeated live echo characterization, interleaved matched controls, and multi-window replication.
- **Insufficient statistical power**: Mitigated via preregistered shot budgets, Wilson/bootstrap CIs, and explicit `INCONCLUSIVE` classifications.
- **Compute exhaustion**: Mitigated via staged allocations, `estimate()` pre-flight caps, and VaultMind workload ceilings.
- **Overstated conclusions & cryptographic scope**: Mitigated via adversarial classical baselines, publication of negative results, and explicit separation of local cryptographic receipt integrity from provider-attested hardware provenance.

---

## 13. Proposed Sponsorship Structure

We welcome any of the following resource arrangements:

- **Option A — Full Research Allocation**: `75 GPU-hours` and `3,600 QPU seconds` (or equivalent credits) across the 90-day program.
- **Option B — Milestone-Based Sponsorship**: Staged credit releases tied to Phase I integration, Phase II simulation scaling, and Phase III hardware-readiness milestones.
- **Option C — Initial Feasibility Pilot (Recommended Entry Point)**: `10 GPU-hours` (`2.0 h` exact state-vector, `3.3 h` MPS, `4.7 h` Pauli-path) and `300 QPU seconds` (`5 minutes`) to validate provider integration, benchmark empirical costs, and demonstrate end-to-end governed reproducibility prior to full expansion.
- **Option D — Subsequent Research Cohort**: Consideration for an upcoming **BlueQubit Quantum Flywheel** cohort or related research sponsorship track.

---

## 14. Conclusion

The next stage of quantum computing research requires more than computational scale alone: it requires reliable, auditable methods for establishing what was computed, why it was computed, how it was evaluated against competitive classical baselines, and whether the resulting scientific conclusions withstand independent scrutiny.

Integrating BlueQubit's heterogeneous simulation and quantum execution platform with OSIRIS, DNA-Lang, Quantum Agent Lab, and VaultMind establishes a practical methodology in which AI accelerates circuit synthesis, classical tensor and Pauli-path engines stress-test emerging claims, quantum hardware probes physical predictions, and tamper-evident evidence determines which conclusions survive.

---

## Verified Research Resources & Depositions

- **Quantum Agent Lab (Interactive Workbench & Receipt Verifier)**: <https://www.quantumagentlab.com/>
- **OSIRIS Research Portfolio**: <https://www.quantumosiris.com/>
- **Open-Source Repositories**: <https://github.com/quantum-osiris>
- **Verified Zenodo Research Depositions**:
  - `OSIRIS-BT2T-003 / BT2T-003-FEZ` (Gauge-Fixed 5Q $2T$ Plaquette Dynamics & Two-Window Drift Catch on `ibm_fez`): <https://zenodo.org/records/24525501> (`10.5281/zenodo.24525501`)
  - `OSIRIS-QEC-REP5-FEZ / SOFTMWPM / BT2T-004` ($d=3$ vs. $d=5$ Dynamic QEC Suppression & Soft-Weight Blossom Decoding on `ibm_fez`): <https://doi.org/10.5281/zenodo.24531362>
  - `OSIRIS-QEC-REP3-FEZ / OSIRIS-ECHO-FEZ` (Write-Ahead Dynamic Repetition-Code Crossing & 10-Patch Screening on `ibm_fez`): <https://doi.org/10.5281/zenodo.24524910>
  - `OSIRIS-ECHO / Card C QEC` (Pre-Execution Stabilizer Placement Screening & 5-Qutrit $|2\rangle$ Leakage Analysis): <https://doi.org/10.5281/zenodo.24520746>
  - `Heron r2 Calibration Staleness Synthesis` (42-Job Readout Telegraphing & Colored-Noise Audit across 3 Processors): <https://doi.org/10.5281/zenodo.24486928>
  - `OSIRIS-WP2-27Q-FEZ` (Split-Sample-Debiased Optimal Transport on 27-Qubit `ibm_fez`): <https://doi.org/10.5281/zenodo.24486931>

Respectfully submitted,

**Devin Phillip Davis**  
Founder & Chief Executive Officer, Agile Defense Systems LLC (`CAGE 9HUP5`)  
OSIRIS · DNA::}{::LANG · Quantum Agent Lab  
`devin@quantumosiris.com`
