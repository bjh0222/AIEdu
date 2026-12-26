# Architecture Decisions

## ADR-2026-12-24-01 编程仿真训练支持按需求生成

已采纳。新训练任务有题目附件时沿用直接转换。只有自然语言需求时使用规划角色冻结训练蓝图，再进入生成和独立复核。生成角色在训练题包候选结构中交付题目，服务端使用既有转换的校验、隔离复算与发布函数。所有题包保持相同的训练放行和交换规则。既有训练运行继续按各自冻结状态执行。详见 [编程仿真训练](training.md)。

## ADR-2026-12-03-03: Requirement polish preserves the user-A-B responsibility boundary

Status: accepted.

Context: the previous prompt-polish design treated missing planning details as
user decisions. A pending item such as proof-method taxonomy or chapter division
therefore asked the user to solve A's planning work. The UI also appended those
pending items to the submitted requirement, even though the latest product
decision is that they are advisory only. Several interface annotations repeated
implementation and workflow explanations around the polish control.

Decision:

- Requirement polish operates only on the user-owned requirement layer: goals,
  materials and broad scope, explicit preferences, exclusions, forbidden content,
  and high-level acceptance boundaries. These are expressed in ordinary natural
  language suitable for a user-authored request.
- A owns detailed planning under that demand: chapter organization, knowledge
  sequence, proof and example systems, item blueprint, quantity allocation,
  quality rules, evidence use, and implementation details. B writes the actual
  contents under A's frozen plan.
- Deterministic high-level intent and safe non-factual inferences are written
  directly into `polished_prompt`. `pending_decisions` is normally empty and may
  contain only user-owned, high-level choices that materially change the task;
  A-owned planning details are rejected by the backend.
- `pending_decisions` is UI-only gray text. It is neither inserted into the
  requirement textarea nor included in the submitted `raw_input`.
- The new-task page does not show workflow annotations, model-role explanations,
  or repeated placeholder instructions. Necessary errors, safety information,
  quality scope, legal text and accessibility labels remain.

Consequences:

- Users state the direction; A plans the implementation; B generates the content.
- Missing A-level implementation details cannot create false blockers for users.
- Pending hints remain visible without contaminating the submitted requirement.
- Historical prompt-polish receipts remain readable with the legacy fields.

Verification:

- `tests/test_prompt_polish_v2.py`: 15 passed, including high-level pending
  normalization, rejection of A-owned pending items, deterministic-output
  rejection and legacy-receipt replay.
- Playwright prompt-polish tests across w1440/w768/w390: 9 passed, including the
  assertion that `raw_input` equals `polished_prompt` and excludes pending hints.
- Frontend TypeScript and targeted ESLint checks pass.

## ADR-2026-12-03-02: Prompt polish separates deterministic requirements from pending decisions

Status: accepted; pending scope, upload behavior and user-facing copy superseded by ADR-2026-12-03-03.

Context: the prompt-polish Skill mixed low-risk inferences, unresolved choices
and conflict warnings under `assumptions` and `warnings`. The first rewritten
paragraph could therefore contain weak wording such as "可能", "待确认" or
"由规划器判断", even though it was presented as an immediately submittable
requirement.

Decision:

- Prompt polish uses `prompt-polish.v3` semantics: high-confidence,
  non-factual inferences are written directly into `polished_prompt`; genuinely
  unresolved or conflicting choices are listed only in `pending_decisions`.
- New model output is exactly `{polished_prompt, pending_decisions}`. The backend
  rejects a `polished_prompt` that contains configured ambiguity terms or a
  pending placeholder, and normalizes every pending item to the
  `【待裁决｜事项】...` placeholder form.
- Superseded by ADR-2026-12-03-03: pending decisions are now gray UI hints only
  and are never appended to the submitted requirement.
- `PromptPolishResponse.assumptions` and `warnings` remain optional legacy fields
  so historical completed receipts remain readable; new responses set them to
  empty arrays. The current UI falls back to legacy `warnings` only when
  `pending_decisions` is absent.

Consequences:

- The first visible paragraph is deterministic and does not shift decisions back
  to the planner through vague wording.
- Superseded by ADR-2026-12-03-03: pending hints remain visible to the user but
  stay outside the actual planner request.
- Historical receipts keep their original content and version metadata.

Verification:

- `tests/test_prompt_polish_v2.py`: 13 passed, including deterministic-output
  rejection, pending-placeholder normalization and legacy-receipt replay.
- Generated v2 contracts: 108 schemas / 76 routes, `--check` passed.
- Frontend `tsc --noEmit` and targeted ESLint passed.
- Superseded verification is retained in ADR-2026-12-03-03.

## ADR-2026-12-02-01: Separate A assets, Blueprint and Research scopes

Status: accepted.

Context: new configured tasks combined task intent, the complete teaching
arrangement and the evidence-bound A1 Blueprint in one large response. The model
was told to copy quality-profile identities that were absent from its request,
while imported research rubrics and audit-heavy scope-review logs were present.
Arrangement corrections returned only `teaching_arrangement`, so a valid Blueprint
was lost and `BLUEPRINT_REQUIRED` repeated on resume. Research also ran before A
format applicability and always generated both knowledge and proposition rubrics,
including for explicitly exercise-free tutorials.

Decision:

- A receives a `bound_assets` block containing the frozen spec bindings, domain
  quality profiles (with planning guidance), subject-understanding composition
  and evaluation frameworks. Auto-selected specs use the same path as explicit
  specs. Imported material understanding is projected to semantic profile data
  plus a dimension inventory; audit-only scope reviews and anchor bodies stay in
  storage and out of A.
- `quality_target_refs` may only be copied from
  `bound_assets.quality_profiles`. Material-import profile/rubric identities are
  never quality references. Arrangement correction may repair an unbound ref
  from the bound set instead of preserving invalid input.
- Teaching arrangement and A1 Blueprint are separate requests. The arrangement
  request owns intent/organization; the `blueprint_planning` request receives the
  frozen arrangement and returns exactly `{blueprint, evidence_records}`. A
  bounded `blueprint_contract_correcting` request handles schema failure only.
- Before Research, `requested_artifacts` and scene deterministically select
  research scopes. Non-item tasks use the knowledge scope only; exercise, paper
  and answer tasks add the proposition scope. Final template applicability still
  belongs to A.
- Capacity registry entries use sourced or explicitly operator-authorized
  envelopes. DeepSeek family entries align to 1,048,576 context and 393,216
  output; gateway metadata lacking capacity fields is not described as
  certification.

Consequences:

- A no longer has to satisfy two large semantic artifacts in one response, and a
  correction to one artifact cannot erase the other.
- Imported audit data no longer consumes the planning context budget, while the
  authoritative domain quality profile is available before quality refs are
  emitted.
- Exercise-free tutorials avoid proposition rubric generation and review calls.
  The scope gate is intentionally based on requested artifacts/scene, not on
  guessed template defaults.
- Historical frozen runs and their call receipts remain unchanged.

Verification:

- `tests/test_s11_research_blueprint.py` verifies the canonical Blueprint
  envelope and separate worker stage.
- `tests/test_planning_source_tools.py` verifies the initial A request does not
  carry the Blueprint instruction, while a research A run persists the separate
  Blueprint stage and bound plan.
- `tests/test_structured_a_contract.py` verifies bound assets and the material
  understanding projection.
- `tests/test_rubric_scope_review.py` verifies knowledge-only and item-bearing
  scope selection.
- Full backend suite: `2725 passed`, 133 warnings, 0 failed.

## ADR-2026-12-01-01: Full-text references are consumed only by A

Status: accepted.

Context: the previous material path sliced extracted text, mapped chunks to
units, injected selected chunks into B, and reopened the source package for some
repair and review calls. That allowed B to depend on raw documents it might not
receive consistently, while A's material judgment could remain implicit or be
replaced by source pointers.

Decision:

- New runs freeze `material_injection_policy=full_text_planning_only.v1`.
- Material ingestion verifies and stores the complete extracted UTF-8 text but
  creates no content chunks. Source segments remain provenance metadata only.
- A receives the complete text of every selected material. A must return one
  `material_analysis` decision per source, with an open-ended detected role,
  applicability, utilized value, applied unit titles and limitations.
- B, repair, optimization and later quality calls do not receive source text,
  source IDs, chunk IDs or A's material-analysis audit. Historical runs without
  the new policy retain their frozen legacy behavior.
- A must translate every useful source-backed property into a self-contained
  plan: `execution_contract`, unit `generation_requirements`, quantities,
  question forms, difficulty targets, answer requirements, exclusions,
  acceptance checks and dependencies. `material_mapping` must be empty.
- A new-run plan missing the execution contract, per-unit requirements, an
  item-bearing difficulty target, or still containing a source ID fails closed
  before B dispatch.
- Deterministic material check C5 verifies the A-only injection record rather
  than a B-side chunk injection. This policy does not claim that A used an
  irrelevant source correctly merely because the record exists.

Consequences:

- Source text can be large and must fit the planning model; the implementation
  does not silently truncate it. Provider capacity failures remain explicit.
- B's behavior is driven by the frozen plan rather than document guessing, and
  repair cannot recover hidden source details that A failed to encode.
- Legacy task states remain readable and resumable under their original policy.

Verification:

- Material ingestion tests assert full-text coverage, `split_policy=none` and
  no chunk inventory.
- `tests/test_material_a_only.py` covers material-role coverage, source-reference
  rejection, self-contained B payloads and absence of post-plan material reopen.
- Planning tests assert complete text reaches A and the resulting plan records
  `consumers=["A"]` and `b_material_text_injected=false`.

## ADR-2026-11-21-01: Bind structured A targets to B and C

Status: accepted.

Context: versioned A and C skills were present, but A quality targets, knowledge
links, misconception boundaries and question blueprints could remain descriptive
JSON. B could generate without a complete executable plan, and C could return a
broad G1-G4 result without one observation per frozen A row.

Decision:

- `teaching-arrangement.v5` keeps readable `quality_targets` and adds
  `quality_target_refs` containing exact `profile_id`, `profile_version`,
  `profile_hash`, `rule_id`, `rule_version` and `criterion_hash`.
- The server derives the domain-rule criterion hash from the same code used by
  check-plan compilation, rejects missing/duplicate/unbound references, and
  requires complete coverage of the supplied quality profiles before B runs.
- Item-bearing units require a nonempty question blueprint whose positive
  quantities equal the unit quantity and whose forms agree with
  `output_design.question_form`.
- Knowledge links use a closed relation enum and must bind endpoints to frozen
  concepts/prerequisites and evidence to a supplied material/import identity or
  an explicit `unknown:` reason.
- Misconceptions driving item units bind to a blueprint group.
- C emits one independent request per quality target, knowledge link,
  misconception, blueprint and acceptance criterion. Missing rows remain
  undecidable.
- `assessment-review.v2` is injected in full and recorded as a C manifest entry
  across criterion review/correction, item review, import/research rubric,
  difficulty, synthesis, optimization and acceptance.
- The global generation prompt is not marked consumed merely because planning
  finished. A state-level receipt records actual successful B calls, request
  hashes and unit coverage.

Consequences:

- Existing frozen plans remain readable; enforcement applies when a new or
  explicitly re-planned arrangement is bound with context.
- More A/C output is required for complex tasks, but unsupported or malformed
  targets fail before contradictory B content is generated.
- Model observations remain engineering observations, not professional
  calibration or a final-quality certificate.

Verification:

- `tests/test_structured_a_contract.py` covers reference/hash binding, profile
  coverage, duplicate rejection, blueprint quantity/form, relation/evidence
  binding, misconception binding, one C row per A target and a synthetic C
  execution matrix across all 21 domain packs.
- Targeted regression suites cover every C consumer plus A/B receipt wiring.

## ADR-2026-11-22-01: Deterministic review contracts before bounded concurrency

Status: accepted.

Context: Quality consumers repeatedly received valid semantic judgments in
avoidable wire shapes: string booleans/enums, empty numeric placeholders,
scalar evidence, and long hand-written quotes that were ambiguous or escaped.
Those failures consumed corrective calls even when the provider had completed
the intended review. Applicability was also distributed across several
ad-hoc checks, and the API did not expose whether a saved draft was waiting on
quality work or blocked by it.

Decision:

- The server builds a bounded catalog of short, unique evidence spans and gives
  each span a stable `evidence_id`. A model may select that ID; the server then
  binds the exact field, quote and span hash. Legacy field/quote observations
  remain readable when the catalog cannot represent the evidence.
- A pure normalizer handles only unambiguous wire shape: boolean/result aliases,
  applicability key aliases, empty null markers and evidence containers. It
  never changes a semantic verdict, invents a count, or turns malformed
  evidence into an abstention.
- A zero-model matrix decides execution per frozen check, unit, scene, role,
  domain, item presence and question form before quality workers start.
- New runs freeze versions and implementation-file hashes for the review skill,
  evidence catalog, normalizer, applicability matrix and correction protocols.
  Material protocol drift stops the run instead of mixing contracts.
- Bounded generation/review concurrency still flows through the existing
  provider-capacity, lease, cancellation and unknown-call gates. The former
  request-level guards and receipts remain authoritative.
- Run snapshots expose `draft_ready`, `quality_checking`, `quality_blocked` and
  `final_ready`, plus token, price-missing, stage latency and retry-source
  summaries. `final_ready` uses the same strict calibration and profile-binding
  requirements as final export.

Consequences:

- New evidence-ID requests have a new request identity and cannot reuse a
  historical quote-shaped receipt. Old receipts remain immutable and readable.
- More compact evidence reduces escape/ambiguity failures, but semantic quality
  still comes from the model observation and existing deterministic adapters.
- Existing paused runs adopt the complete current protocol manifest on their
  explicit resume child; later code drift blocks such a run instead of silently
  changing its quality contract.
- The four delivery states do not change QualityVerdict or make demo,
  uncalibrated, blocked or repaired content final.

Verification:

- `tests/test_review_contract.py` covers catalog uniqueness, evidence-ID
  hydration, structural normalization, applicability, freeze drift, four-state
  delivery and unknown token/price accounting.
- Criterion and research contract tests bind server evidence IDs to exact spans.
- Contract generation/check, architecture regeneration, targeted A/B/C,
  criterion, difficulty, research, optimization and snapshot regressions must
  pass before live task resumption.

## ADR-2026-11-22-02: Fail-closed core quality and delivery contracts

Status: accepted.

Context: domain aliases and mixed-domain unit bindings could execute
mathematics-specific checks in the wrong place; historical unknown calls could
hold the global queue after their run stopped; generation used a per-unit
early-check probe followed by a second full C; calibration had no clustered
sample gate or certificate identity; research retrieval and model output
capacity used fixed fallback values that obscured evidence and provider limits.

Decision:

- Domain scope is canonicalized at the frozen check-plan, producer and consumer
  boundaries. A unit's own subject binding wins over unrelated task domains.
  Difficulty review runs only for `math_logic` units with items and produces a
  complete, bound `not_applicable` report otherwise.
- Only `authorized` calls on a still queued/running root occupy provider work.
  Failed/paused/interrupted runs retain call receipts for audit but do not block
  new runs. `quarantined` is terminal; late provider receipts append an
  independent audit and never rewrite the original outcome or billing fields.
  Resume requires a separate explicit isolation action.
- A configured run executes one complete C stage after generation. New
  mathematics item plans freeze a derivation contract: `Q1/Q2 -> C3`,
  `Q3 -> C4`, and `Q4 -> G3`. Source rows are reduced before the final quality
  reducer, and all three generic dispatch entries exclude derived targets.
  Old and non-mathematics plans keep independent checks.
- New C4 plans carry `requires_nonempty_hard_constraints`. A task with no
  frozen hard constraints records a bound `not_applicable` result without a
  model request; nonempty constraints still execute. Historical plans without
  the new scope are not retrofitted.
- Explicit artifact roles constrain automatic scene selection. `tutorial`
  proposals canonicalize to `knowledge_tutorial`, and an explicit tutorial-only
  task cannot be redirected to the exercise template by a negated phrase such
  as "do not create extra exercises." Output-design mode must agree with the
  requested artifact class.
- A quality-target identity is verified server-side from the frozen profile,
  rule and criterion hashes. The model receives the semantic target only; a
  metadata-only `binding` clause is not represented as learner-content evidence.
- A complete A response whose only execution fault is rejected JSON
  serialization may receive one separately billed correction call. The original
  failed receipt remains failed. Length failures, HTTP failures, unknown calls
  and missing semantic content are not repaired or replayed.
- Calibration uses a fixed-seed, 2,000-iteration `source_group` cluster
  bootstrap but separately requires at least 16 clusters, 35 expert positives
  and 9 expert negatives. `calibration-certificate.v1` binds scope, implementation
  and protocol hashes, plan and criterion identities, prompts, model/tool
  versions and a real anchor; any drift yields `stale`.
- Final export consumes a single `delivery-decision.v1`. Only C3 and G2 may be
  listed as soft items; structure, coverage, materials, evidence boundaries,
  binding and hard checks cannot be waived. A certificate must cover every
  unwaived claim class. A waiver is created only by an explicit user action and
  is stored separately from quality/calibration. Revocation is persistent and
  never auto-recreated. Export正文, file names and version-level quality fields
  remain unchanged; authorization is recorded only in manifest/audit data.
- Public research is requested separately from evidence obtained. Index or
  fulltext insufficiency freezes an explicit `local_materials_only` degradation
  with attempted indexes, failures and citation boundaries, then continues with
  selected local materials. Query/schema/privacy contract errors still fail.
- A owns the task-specific integration decision. `integration_plan` records
  whether cross-chapter synthesis, part summaries or a whole-tutorial summary
  are warranted, with each section bound to exactly one `book_level` unit whose
  `depends_on_titles` equal its `covers_titles` and whose position follows the
  covered units. B writes each section from the actual generated upstream
  content after the parallel chapter pass; the wrapper never invents a summary
  or applies a template heading. A whole-tutorial summary may consume earlier
  cross-chapter/part-summary units and must cover every non-summary unit. A
  missing or schema/contract-invalid arrangement gets at most one explicit A
  correction request, not a wrapper-generated substitute.
- Provider and check concurrency is a global, user-configurable setting bounded
  to 1-5 (default 5), persisted through the model-settings CAS and exposed in the
  settings UI. Independent unit checks, L4 findings and independent research
  scope reviews may run in parallel up to that bound. Dependency edges,
  perturbation pairing, reducers and evidence binding remain ordered; no
  parallel worker retries an existing unknown or ignores a failure.
- Model output limits use the registered model capacity. A profile
  `output_limit_tokens` may only reduce that capacity; null means no additional
  application cap. Per-call budget hints are planning metadata and never become
  an internal cap. A settled length failure at the active ceiling stops with
  `OUTPUT_CAPACITY_EXHAUSTED` instead of re-billing the identical request;
  raising a historical ceiling keeps successful ancestral results reusable.
  Unknown capacity refuses dispatch and the actual wire parameter plus effective
  reserve enter request identity.
- When A's own scene proposal resolves an equivalent domain profile, quality
  target refs may be deterministically rebound only if every source ref matched
  the pre-A profile and the target has exactly one equivalent rule. The rebind
  is persisted in the plan and A audit.
- Chapter entities requested as tutorials are projected under the requested
  `tutorial` role; chapter is an internal composition role, not a missing
  required artifact.

Consequences:

- New plans intentionally receive new check-plan and quality-protocol hashes.
  Historical plans, findings, unknown calls and exports keep their identities.
- Hard failures remain failures. Provider HTTP 5xx errors are not retried,
  resumed or converted into success.
- A valid technical validation may still end as an explicitly uncalibrated
  draft. Professional truth, measured difficulty and learning benefit remain
  unclaimed.

Verification:

- Backend full regression passed with 2,400 tests and no failures. Contracts
  (98 schemas / 69 routes), architecture regeneration, spec-preview sync,
  TypeScript, ESLint and the production web build also pass.
- Workbench unknown/quarantine, delivery-waiver, settings and responsive browser
  regressions pass on an isolated Next port.
- A real DeepSeek run completed A+B+C and exported a readable two-chapter draft
  with zero missing required artifacts. All 25 calls settled successfully,
  C4 was model-free `not_applicable`, and one bounded criterion-contract
  correction completed. The saved DeepSeek review executed with isolated input;
  it is recorded as `same_family`, while cross-family independence remains
  `not_run/MODEL_FAMILY_NOT_INDEPENDENT`.
- Final delivery remained blocked because model observations found real
  alignment, assessment and evidence-boundary defects and no calibration
  certificate exists. The final export correctly returned HTTP 422; this
  technical completion is not a professional or final-delivery claim.
- Earlier GLM HTTP 502 runs and later failed DeepSeek/C4 or JSON-contract runs
  retain their original failed receipts and were not resumed or replayed.

## ADR-2026-11-27-01: Bind A0 strategy, A1 blueprint, B deviations and repair directives

Status: accepted.

Context: A research, detailed planning, B execution deviations and C repair
guidance were present in separate fragments. A did not persist one strategy
that research queries and screening both consumed; B could generate without a
machine-readable blueprint execution status; C optimization packages did not
require one directive per confirmed finding; candidates were bound to a package
but not to concrete repair directives; and candidate rechecks still ran the full
semantic scope.

Decision:

- A configured new run accepts the user research switch as permission, then
  calls A0 once to decide research necessity. A0 records user requirements,
  autonomous additions, directions, public search strategy, source selection,
  evidence extraction and stop conditions. This strategy is the only input to
  research queries and screening.
- A1 receives the frozen A0 strategy and actual research receipts. It returns
  model-authored Evidence records and a versioned blueprint. The wrapper binds
  decision evidence, arrangement titles, source identities, strategy hash,
  evidence hash, arrangement hash and context hash before B can run.
- B consumes the blueprint and returns `blueprint_execution`. Local low-risk
  deviations are permitted only for non-`must_follow` decisions. Unknown
  decisions, core or medium/high-risk changes, or an unexecutable blueprint stop
  the run with an explicit human-decision failure.
- C checks frozen blueprint decisions through existing criterion rows. New
  blueprint optimization packages require one RepairDirective per confirmed
  finding. Directive modes are limited to executable `whole_item`, `whole_unit`
  and `related_units` modes; deterministic assertions are limited to
  `maximum_codepoints` and `required_literals`.
- Directive-bearing candidates must map every directive at the top level and
  each changed unit. Unknown, missing, duplicate or target-inconsistent mappings
  are rejected. Package `directives`, not a new candidate schema version,
  distinguishes new and legacy behavior.
- A RepairLedger binds finding, directive, candidate, recheck and lifecycle
  status. Unchanged checks are reused only with the same plan and input identity;
  deterministic tests run first; semantic checks rerun only for changed units
  and their dependency closure. Missing dependency edges fall back to full
  semantic recheck.
- Final delivery follows the 2026-11-26 ruling: completed tasks use the frozen
  policy's non-disabled required checks. A missing optional calibration
  certificate does not manufacture a hard blocker and never changes
  `not_calibrated` or professional wording into a pass.

Consequences:

- New runs carry A0, A1 blueprint, B execution and C directive identities in
  plan, version and quality audit data. Historical runs without these fields
  remain readable under their original contracts.
- New prompt and quality protocol hashes intentionally differ. A0, A1, directive
  planning and scope-aware recheck add bounded calls or reduce recheck calls
  according to the frozen execution policy.
- Scope-aware recheck is an engineering control, not proof of professional
  correctness. Unsupported or unavailable evidence remains undecidable.

Verification:

- `tests/test_s11_research_blueprint.py` covers A0/A1 separation, disabled
  strategy, Evidence binding, blueprint hashes, B deviation boundaries and C
  blueprint rows.
- `tests/test_s11_repair_directives.py` covers executable modes, deterministic
  assertion whitelists, directive coverage, candidate mappings, deterministic
  first, scope merge and ledger lifecycle.
- Existing A/B/C, optimization, delivery, contract and frontend regressions must
  remain green before live generation and export.

## ADR-2026-11-27-02: Layer-scoped repair and fail-closed actionable findings

Status: implemented and verified in the working tree.

Context: The three quality layers existed as check annotations, but several
downstream paths still consumed the legacy unlayered report shape. A disabled
layer could reappear in criterion requests, scope-aware rechecks, candidate
completion or optimization acceptance. A failed check without a located
confirmed finding could also fall through to an unrelated teaching optimization.

Decision:

- `quality_layer_for()` classifies every row exactly. New or unrecognized rows
  default to `quality_specific`; they never default to the user-disabled
  completeness layer.
- A quality finding is actionable only when it is confirmed, belongs to an
  enabled layer, binds to the frozen plan and carries a unit/version/hash/span
  location. A violated enabled check without such a finding stops before any
  C→B provider dispatch with `ACTIONABLE_FINDING_REQUIRED`.
- Enabled checks that are incomplete stop with `QUALITY_CHECK_INCOMPLETE`.
  When every enabled required check is satisfied or honestly not applicable,
  optimization is skipped with `optimization_not_needed`; the delivery gate then
  decides final eligibility from the frozen policy.
- Disabled findings remain audit evidence but are filtered by the reducer,
  scope-aware recheck and candidate completion. They cannot create a blocking
  reason, regression, directive or repair attempt.
- Derived checks (for example C3 from Q1/Q2) may be covered by a source-check
  finding, but an unbound derived violation cannot start a repair.
- A and imported-profile observations are bound to aggregate plan checks so a
  violated observation cannot remain a diagnostic-only result. Q5 difficulty
  observations become plan checks and findings, not a permanent `not_run` row.
- New configured tasks freeze a default repair policy of at most two attempts
  per finding and two rounds per run. This is a bounded ceiling, not a claim that
  two rounds are sufficient for every task.
- Material `source` mappings expand to all chunks of that source; explicit chunk
  mappings define a task subset. Manifest byte/hash/offset integrity remains
  mandatory and unmapped chunks are recorded as out of scope.

Consequences:

- A correctness-only task can final after its enabled required checks pass, even
  though completeness and quality-specific rows remain honest `not_applicable`
  policy skips. It cannot silently consume quality-specific criteria.
- Existing unlayered runs keep their legacy policy behavior. New runs carry the
  exact frozen `quality_layers` into both check compilation and recheck.
- A C failure is either actionable or explicitly blocked; it is no longer
  converted into a generic teaching rewrite.

Verification:

- Backend full regression: `2563 passed, 133 warnings` after a clean isolated
  test database. Focused layer/optimization/assessment/material tests were run
  separately during implementation.
- `scripts/generate_v2_contracts.py --check` reports `100 schemas / 72 routes`;
  frontend production build, TypeScript, targeted ESLint and spec preview sync
  pass.
- Real instance verification reloaded 8010/3001 and validated the new file
  removal and absent legacy quality-loop entry. The fresh quality restart did
  not reach final: one run stopped on incomplete required correctness checks,
  and the following run was explicitly stopped by provider HTTP 429. Those
  failures remain recorded; no failed run was retried or signed final.

## ADR-2026-11-28-01: Lossless repair of provider wire-shape and immutable package metadata

Status: implemented and verified; live comparison ended without final delivery.

Context:

DeepSeek Flash produced complete semantic observations that differed from the
wire contract in narrow, deterministic ways: an extra nested closer, flat
criterion clause rows, a directive layer copied incorrectly from the finding,
missing frozen optimization metadata, and planner notes mixed into the
executable directive package. Treating all of these as unparseable output
prevented valid findings and repairs from reaching the bounded next stage.

Decision:

- Recover only complete JSON values. An extra nested closer is removed one
  token at a time only outside strings and only when the resulting full JSON
  parses. Flat clause rows are grouped by request ID without changing result,
  reason or evidence. Missing fields, duplicate identities, truncation and
  semantic changes remain failures.
- A directive layer is metadata of its confirmed finding. If the model labels
  it differently, normalize it to the finding's frozen `quality_layer` and
  record the previous value. The target, required change and acceptance
  assertion are not rewritten.
- Q6 `support=undecidable` may cite the exact source catalog and literal-tool
  non-coverage as a complete unknown boundary. This never becomes satisfied
  and does not relax other Q6 clauses.
- Free-form `optimizations` and `unverified_hypotheses` are archived in
  `non_executable_planner_notes` when directives are present. B receives only
  executable directives.
- Only an omitted frozen skill identity or empty `scope.unit_ids` may be
  injected from request metadata or the frozen plan. Present-but-wrong values
  remain hard failures.

Consequences:

- The provider raw bytes, receipts and original failure outcomes remain
  immutable; normalization is separately audited.
- The live DeepSeek comparison reached a real B candidate and change-scope
  recheck, but the candidate was rejected and the second package exhausted the
  configured two-attempt budget before another B dispatch. No final was signed.
- The second real package passes offline validation after metadata injection,
  but that code path was not live-rerun after the attempt budget was exhausted.

Verification:

- Focused provider, criterion and repair-directive tests: 124 passed.
- Backend full suite: 2572 passed, 133 warnings.
- Frontend TypeScript, targeted ESLint, isolated production build and
  integration-entry 21/21 passed.
- Contract generation reports 100 schemas / 72 routes; spec preview sync passes.

## ADR-2026-11-28-02: Correctness-only execution with scoped A/B evidence

Status: implemented; one isolated real run reached final eligibility.

Context:

The prior layered suite still ran Criterion assessment and broad semantic
checks after a user selected only correctness. It also exposed the full task
arrangement to every B unit, omitted the actual blueprint from B's request,
and could not complete repair because finding/check method names, dependency
scope and protocol manifests disagreed. Long external sources also exceeded
the A1 provider capacity, and repeated wrapper validation rejected
`output_design` metadata that the wrapper itself had added.

Decision:

- New web tasks freeze `correctness_only.v1`, explicitly set
  `criterion_assessment=false`, and compile only `Q.item_correctness`.
  Requests without `quality_layers` retain `full_v1` compatibility.
- The correctness checker evaluates only `stem_markdown`, `answer.final` and
  `answer.reasoning`. A located error creates a RepairDirective; B repairs
  within the target unit; the changed questions are rechecked. A successful
  target recheck stops with `correctness_only_completed`, while exhaustion
  stops with `correctness_only_repair_failed`.
- C report directives and the B repair package share the same canonical
  directive identity. Candidate validation enforces directive coverage,
  allowed target ordinals, item count, unrelated-item preservation and target
  field changes.
- B receives only the current unit's blueprint structure, relevant decisions
  and evidence. Repair B receives the same scoped projection for all directive
  target units instead of the complete plan.
- A1 research input uses exact query-centered source excerpts with original
  source identity, byte/character location, full-text length and hashes.
  Research discovery is never embedded wholesale into A1.
- The full quality implementation is frozen under
  `services/api/quality_suite_archive/full_v1` with a recomputed SHA-256
  manifest and the source commit. Runtime selection is isolated in
  `app/v2/quality_suite`.

Consequences:

- Correctness-only final means every generated item was reviewed and no item
  was marked incorrect. It does not claim professional certification,
  measured difficulty, learning gain or completion of the archived full suite.
- Failed and unknown historical calls remain immutable. New deterministic
  normalizations are recorded separately and do not rewrite provider bytes.
- The reader distinguishes a new question start from continuation paragraphs
  and options, so the three-line inter-question rhythm no longer creates a
  large blank between a stem and its A/B/C/D options.

Verification:

- Isolated real run `46b8630d-78df-4b9c-9477-86e9ddb36b73` reached
  `quality_profile=correctness_only.v1`, one plan item `Q.item_correctness`,
  six reviewed items, no findings, `tqi_verdict=pass`,
  `calibration_status=not_calibrated` and `final_allowed=true`.
- The version binds one A1 blueprint with 3 evidence records and 7 decisions,
  6 coupled judgment/choice items, empty method overview after an audited
  blueprint-based suppression, and no Criterion call.
- Earlier failed live runs from the same validation series remain recorded for
  quantity scope, A0 query limits, A1 capacity, nested evidence aliases,
  derived-design idempotency and knowledge-chain endpoint normalization.

## ADR-2026-11-28-03: Correctness repair termination, full-v2 archive and source-span fidelity

Status: implemented; requires final live verification after reload.

Context:

The first correctness-only live run proved the happy path but an independent
audit found four remaining risks: A0's newly persisted strategy was not passed
to the research executor; Evidence records could cite byte ranges and quote
hashes that did not match the read source; B's blueprint compliance was only a
self-report; and the reader forced Markdown soft line breaks into hard breaks,
changing option layout. The full quality implementation also needed a
maintainable frozen snapshot after the correctness-only cut.

Decision:

- Reload task state immediately after A0 freezes its strategy and pass that
  state to `execute_research`. A0 queries are no longer capped at three;
  execution is bounded by the existing network round/request policy and records
  the declared indexes, executed indexes and request budget.
- A1 receives only source spans that overlap its exact bounded excerpts. When
  a source contains spans, every Evidence location is normalized to a unique
  actual span or rejected with `BLUEPRINT_EVIDENCE_LOCATION_UNBOUND`. The
  normalization records before/after locations without changing source bytes.
- B item normalization compares actual question forms with the frozen
  `question_blueprint` quantities. A mismatch is a hard contract error.
- New item tasks that explicitly require answers and explanations in the same
  item freeze `answer_placement=item_inline`; rendering places each answer and
  concise explanation after its item and omits a separate answer section.
- Correctness-only first-pass success skips optimization entirely. After one
  failed repair, a second B candidate is finalized without a third C call; the
  report stores `rechecked_after_final_repair=false`, `Q.item_correctness=not_run`
  and the frozen repair policy. This is a process requirement, not a claim that
  the second candidate was rechecked.
- Built-in format specifications are code-owned. Startup synchronizes a stale
  built-in row from the current seed, increments its version only when fields
  differ, records the changed field names, and never mutates user-created specs.
- The modified full quality system is frozen under
  `services/api/quality_suite_archive/full_v2`; a verifier test recomputes every
  manifest size, SHA-256 and tree hash. `full_v1` remains a historical snapshot.
- The reader preserves authored Markdown hard breaks and does not synthesize
  `<br>` elements for soft line breaks. The exercise specification's 4/2/1
  width-based option-layout rule is unchanged.
- A v7 live verification exposed a complete provider response with one extra
  final mapping closer (`}`), not truncation. The lossless JSON recovery now
  removes one outside-string closing `}` or `]` only when the entire candidate
  parses as one object; missing closers and all other malformed output still
  fail. Per the user's instruction, the failed live task was not retried.

Consequences:

- A final signed after a second B repair remains explicitly marked as not
  rechecked by C. It must not be described as a third-pass correctness success.
- Evidence provenance now fails closed when a source is readable but the cited
  span is ambiguous or nonexistent.
- Existing built-in formats receive code corrections on the next controlled
  backend startup; user-created specifications are unaffected.
- Historical full-v1 runs remain readable and immutable.

## ADR-2026-11-30-01: Summary delta, guarded schema migration and offline-only storage pruning

Status: implemented in code; live production prune remains user-confirmed and offline-only.

Context: the production SQLite file is about 46 GiB because legacy `migration_delta_log` rows contain full before/after JSON. The large-table trigger path had v2 summary code, but legacy rows and an unguarded `payload_state` column left schema and operational gaps. The settings surface had no storage-domain view, and the prune CLI required the whole database to be stopped but still performed an in-place `VACUUM`.

Decision:

- Keep v1 lossless rows for ordinary tables. Large, high-churn tables write v2 summary rows containing entity identity, operation, changed-column names and changed-value byte counts; row payloads are intentionally absent.
- Use a static summary-table allowlist. Unknown/new tables stay on the lossless path.
- Verify schema-owned triggers after installation so a stale definition fails startup instead of silently writing full payloads.
- Add a startup guard that rejects NULL `payload_state` on migrated databases; new databases declare `NOT NULL DEFAULT 'full'`.
- Treat legacy NULL `created_at` rows as eligible for the explicit 14-day retention window by default, while retaining the latest 500 rows and latest 24 hours. `--exclude-untimestamped` remains available.
- Quarantined historical unknown calls do not block maintenance. Only active `sent/authorized/unknown` dispatches and active jobs/leases do.
- The web API exposes read-only usage/preview and retention settings. It must not delete rows or VACUUM the live primary database. The operator stops the service and runs the CLI, which verifies a protected-table backup, restore copy, integrity, table counts, archive manifest and a `VACUUM INTO` replacement before atomic install.
- The default backup intentionally excludes `migration_delta_log`, whose metadata is archived separately. This avoids creating another 46 GB database copy for the sole purpose of deleting that table. `--backup-mode full` remains available for explicit whole-database replay needs.
- Retention defaults to one `delta-prune-*.db` backup. After a later prune produces and verifies a replacement, older delta-prune backups beyond the configured count are removed. This bounds repeat maintenance at roughly one current backup plus the compact main database, while other historical backups remain untouched.
- Compaction failure is reported as a non-zero CLI result with a receipt; it is never printed as an unqualified success.

Consequences:

- The first controlled backend start after this change rebuilds schema-owned triggers and adds the NULL guard. Existing large historical rows are not rewritten; they are removed only by the explicit offline prune.
- The settings page can explain storage pressure and prepare a command without pretending the live web process performed a destructive maintenance operation.
- Storage usage splits are conservative estimates for database content and exact for filesystem directories. A full offline scan remains the authority for deletion planning.
- `production_restore=not_run` remains explicit until a real restore drill is performed.

## ADR-2026-12-03-01: Quote-only, section and chapter reader-chat context

Status: implemented in code; reader E2E and focused backend tests pass.

Context:

The reader chat exposed `current_unit`, whole-document and arbitrary selected-unit
scopes. A selected quote was sent together with the entire current unit, and the
screen only said that a quote had been captured. In a real tutorial a short
question such as "what does this mean?" could therefore be answered from a
different nearby topic even though the user had selected a specific sentence.
On mobile, the system back gesture consumed browser history and left the reader
instead of dismissing the open Q&A sheet.

Decision:

- The UI exposes exactly three scopes: `current_quote`, `current_section` and
  `current_chapter`. Whole-document and arbitrary multi-unit selection are no
  longer UI choices. The backend keeps the legacy enum values only for older
  saved clients.
- `current_quote` sends `context_units: []` and only `selected_quote`. The API
  rejects a quote scope that carries background units, and the service also
  clears units defensively. Quote text preserves selected whitespace and is
  bound to the reading context where it was captured.
- `current_section` is the level-2 directory section containing the current
  reading heading, sliced from that heading to the next level-2-or-higher
  heading. `current_chapter` is exactly the current version unit. Neither scope
  sends other chapters.
- Opening the phone Q&A sheet pushes a same-document history sentinel. A system
  back/edge gesture first consumes that sentinel and closes the sheet; only a
  later back gesture can navigate away from the reader.
- The reader-chat system prompt states that `current_quote` uses only
  `selected_quote` as material evidence and must say when that quote is
  insufficient.

Consequences:

- A short question about a selected sentence cannot accidentally receive the
  whole chapter as competing evidence. Switching scope is explicit, and the
  removed quote is not silently reused by section/chapter questions.
- Section extraction is a presentation-level source slice over frozen unit
  bytes; it does not create a new version, citation or quality claim.
- Legacy API callers remain accepted, but current web clients cannot request
  whole-document or arbitrary selected-unit context.
- Browser back handling applies to normal web history/edge gestures. A native
  wrapper that intercepts the gesture before the webview history is outside
  this implementation and remains unverified.

## ADR-2026-12-03-03: Workflow model separation, `medium` effort and physical capacity ceilings

Status: implemented in code and private model configuration; live authenticated gateway probes passed.

Context:

The user assigned different models and reasoning efforts to the four visible workflow
roles. The gateway accepted `medium` for `qwen3.7-flash`, but the local profile schema
and settings UI exposed only `low/high/max`. The user also required the connected
model capacity registry to use physical input/output ceilings rather than generic
application caps.

Decision:

- Keep each workflow role on an explicit private profile. The four role choices are
  understanding/planning on `deepseek-flash` with `max`, generation/repair on
  `deepseek-flash` with `high`, quality on `DeepSeek-V4.1-Flash-HS` with `high`, and
  chat on `qwen3.7-flash` with `medium`.
- Derive model-family labels from the upstream model identity plus `-wk`, not from the
  workflow function. `deepseek-flash` and `DeepSeek-V4.1-Flash-HS` share
  `deepseek-v4.1-flash-wk`; qwen3.7-flash uses `qwen3.7-flash-wk`. Encoding the role
  in the family would hide same-family coupling and weaken independence checks.
- Accept `medium` as a provider reasoning-effort value in the backend profile schema
  and settings UI. This records what the configured gateway actually accepts; it does
  not claim every model supports every effort value.
- Register the connected aliases at their physical ceilings:
  `deepseek-flash` and `DeepSeek-V4.1-Flash-HS` use 1,048,576 context and 393,216
  output; `qwen3.7-flash` uses 1,000,000 context and 131,072 output. Authenticated
  boundary probes accepted each registered output maximum and rejected one token
  above it. The input ceilings are operator-authorized upstream physical limits for
  these gateway routes.
- Keep `output_limit_tokens` as an optional user reduction; null continues to use the
  registered physical ceiling. Unknown capacity still refuses dispatch.

Consequences:

- The settings surface can save and transmit the requested `medium` value without a
  false validation failure.
- Capacity tests fail if a connected alias is changed to a smaller application cap or
  loses its physical-boundary evidence.
- Gateway metadata still does not independently certify upstream identity or input
  capacity; that residual provenance is explicit rather than rewritten as provider
  certification.

## ADR-2026-12-03-04: Server-authored version bindings for reader chat and export

Status: implemented in code; isolated backend and fixture-backed browser tests pass. Live production integration is not run.

Context:

Reader chat used `version_id` as `artifact_id`, accepted reader-supplied text without
binding it to a frozen version, and had no server receipt for a repeated action key.
Export built, waived, declined and revoked actions mixed the current run's fields with
the immutable version. That made a historical version look eligible for final delivery
by coincidence and could duplicate an export after an unknown response.

Decision:

- The version read response is the sole authority for `VersionBinding`: task, artifact,
  version, owner run, owner-run CAS, checkpoint hash, content hash, quality hash,
  current-version id and `is_current` all come from stored server records. The owner
  plan hash must agree with the version content plan hash.
- New reader-chat clients send artifact, version, content, unit/body and quote hashes.
  Any binding intent triggers complete strict validation; only a request with no new
  binding fields may be recorded as `legacy_unverified`.
- Chat messages persist nullable artifact/version/content identity and binding status.
  The chat action key and canonical request hash reuse a durable completed response
  without a second model call or message write; `actions/receipt` can return it.
- Export and waiver actions re-read the version before every request. Stable binding
  fields must match, while `state_revision` is refreshed as the CAS value. Unknown
  outcomes retain their original key and offer receipt lookup; only a definite 4xx
  permits a new decision key.
- Historical versions are draft-only. The backend `current_version_id` waiver gate is
  unchanged, and no historical final-delivery rule is introduced by this ADR.

Consequences:

- A partial or stale client binding fails closed instead of silently falling back to an
  unverified model context.
- The version owner's revision and checkpoint cannot be replaced by the currently
  executing run's revision.
- Existing chat rows remain readable with null identity. Startup adds nullable columns;
  no historical row is rewritten.
- Existing user SQLite migration, live 3001/8010 integration and multi-process same-key
  contention remain explicit verification gaps.

## ADR-2026-12-11-01: Local-first knowledge-need research and additive knowledge base

Status: implemented in code; focused backend regression, fixture-backed frontend E2E, a real no-paid page check and one real configured task completed. The real task completed with `partial` research and `final_ready`; research gaps did not become delivery blockers.

Context:

The previous A0 research strategy and rubric path was not connected to the final
request's concrete knowledge gaps. Research gaps could become quality-plan
blockers, while successful research artifacts were fragmented across legacy
source, concept, proposal, principle and framework records. The result was
neither a reliable knowledge conversion path nor a reusable local knowledge
base.

Decision:

- New tasks freeze `research_pipeline_version=knowledge-need-local-first.v1`.
  Historical runs keep their old A0/rubric path and are never silently migrated.
- A-intent authors `task_common`, profile-bound artifact contracts and
  `knowledge_need_map`. It may not author research permission, material IDs,
  spec hashes, quality authority or model roles.
- Each frozen `SpecBinding` receives an independent `spec-extraction.v1`
  profile for knowledge tutorial, practical tutorial, exercise, exam paper or
  reading guide. `default_tutorial` is a compatibility alias of knowledge
  tutorial; exercise and exam contracts require question blueprints.
- Research resolves task-local materials and the local KB first. External
  retrieval is attempted only for unresolved needs and only when the frozen
  user switch is enabled. The current external capability is academic index
  discovery plus validated direct public URL reads, not a general web search
  API.
- Every need produces a structured Research Report. Evidence deficiency,
  unavailable sources, partial reports and conflicts remain auditable gaps and
  do not enter run stop reasons, correctness checks, blocking reasons or final
  delivery hard blockers. Unknown calls, cancellation, lease loss, actual
  private-data transmission and database integrity/write failures remain hard
  failures.
- A1 receives the frozen A task contract and a sanitized Research Bundle. Raw
  web bodies, source URLs, unbounded source lists and source identities used for
  retrieval are not forwarded to B.
- The additive KB uses `kb_sources`, `kb_evidence`, `kb_assets`,
  `kb_asset_versions`, `kb_conflicts`, `kb_research_reports` and FTS-backed
  search documents. Asset families are stable; content versions are immutable;
  truth conflicts keep both sides and pedagogical/example variants can coexist
  by scope. Legacy tables are read-only projections and are not promoted to
  validated/professional truth.
- `/api/v2/knowledge/*` exposes read-only summary, search, assets and report
  views. The web library adds only that read-only surface; the new-task page has
  one “允许联网研究” switch.

Consequences:

- A partial or empty research result is an explicit limitation, not a reason to
  ask the user a second question or stop delivery.
- The old research-rubric quality items remain only for historical frozen
  tasks. New tasks do not compile research gaps into the correctness-only check
  plan.
- The first live configured task completed with 8 model calls, 4 units,
  `research_status=partial`, no blocking reasons and `delivery_decision.final_allowed=true`; it produced an exportable Markdown file without quality-report
  text. Pricing remained unknown and no professional calibration is claimed.
- The current KB can produce contested versions when claims share a field family
  but differ semantically. Conflict retention is intentional; retrieval and
  summarization quality still needs later evaluation.
- `knowledge-acceptance.v1` is a strict deterministic gate. Only high-confidence
  claims with a complete source/evidence/quote/hash chain enter the active KB;
  metadata-only, abstract-only, incomplete, empty and uncalibrated limitation
  claims are rejected. Rejected claims remain report audit data but are not
  added to A's Research Bundle or active asset search.
- A completed configured tutorial automatically promotes only structured
  `knowledge_chain` and `misconceptions` fields from its frozen plan into KB
  assets, bound to the final `TutorialVersion` content hash and field-level
  evidence. The promotion is idempotent, requires no manual confirmation, and
  may accept zero claims. Test/build tasks can set
  `execution_policy.kb_promotion=false`; such conclusions must not be imported.
- Build-process/test-run KB rows are not product knowledge. They must be purged
  by explicit task/run provenance and the KB must retain zero active assets when
  no claim passes the gate.

## ADR-2026-12-20-01: Zero-key subscription channels — local_cli transport abstraction and the local WorkBuddy bridge

Status: accepted (2026-12-20 user ruling). Implemented in code
(`services/api/app/llm/transports.py`, provider/profile/inference wiring, and the
productized `services/bridge/`), with the two-channel live task validation still
in progress; evidence directory:
`评测/运行记录/2026-12-20-zero-key-transports/`.

Context:

The user ruled that subscription-account channels (ZCode account quota,
WorkBuddy credits, and the same-shaped codex account) must be usable without API
keys while execution stays 100% inside AI Edu. The provider layer was an
OpenAI-compatible HTTP client only; key-less profiles already ran end to end via
`allow_no_key`, and the capacity registry keys are plain
`base_url|model` strings, so a `cli://` route needed no scheme migration. Earlier
"bridge gateway" and "MCP stage driver" designs were replaced by the S12
three-task plan. The plan also forbids encoding any account-measured concurrency
value (such as "about 3 concurrent tasks") as a code or test constant.

Decision:

- The execution side is unchanged. The native workflow (A-intent → Research →
  A-plan → A1 → B generation → C `correctness_only.v1` → repair → final), frozen
  contracts, per-call authorize/settle accounting, lease/concurrency/cancel,
  capacity gates and deterministic repair directives all stay exactly as they
  are. The only change is the last mile from frozen prompt to model behind
  `OpenAICompatibleProvider._post`.
- `transport` is a pluggable profile field: `http` (default, byte-identical
  behavior) or `local_cli`, plus `cli_command` (full startup command override)
  and `cli_provider_id`. A `local_cli` profile uses `base_url="cli://<backend>"`,
  validated as `cli://<slug>` (lowercase slug, no credentials, no query or
  fragment). Implemented backends: `cli://zcode` drives the ZCode CLI
  `app-server --stdio` and sends one `workspace/generateText` frame per call
  (prompt inside the protocol frame, never in argv, because AI Edu prompts can
  exceed the Windows ~32K argv limit); `cli://codex` drives `codex exec --json`
  with the prompt on stdin, `-o` for the last message, and
  `response_format.json_schema` mapped to `--output-schema`. WorkBuddy credits
  do not need new transport code: they ride the unchanged `http` transport
  through the local bridge `services/bridge/bridge.py` (OpenAI-compatible
  non-streaming chat/completions job queue bound to 127.0.0.1; no result is a
  non-2xx response, so AI Edu records a real failure; usage is passed through
  only when the backend reports it; bridge timeout must stay below the profile
  timeout and the 1800 s generation ceiling).
- CLI failure mapping aligns with the existing retry semantics and invents no
  new ones: quota/rate-limit exits become `http_status=429` (existing persistent
  cooldown, no auto retry); authentication/login failures become
  `http_status=401` (only explicit fallback chains transfer); other crashes and
  empty output are retryable 5xx-class failures; a killed or timed-out process
  becomes `LLMError(outcome_unknown=True)` — the outcome is unknown and the call
  is quarantined, never auto-retried, because upstream quota may already have
  been consumed. Protocol parameter rejections are non-retryable local config
  errors.
- Honest annotation is persisted with every local_cli call in
  `call_request["transport"]`: `mode` (`local_cli`), the configured timeout,
  `cli_provider_id` and `harness_wrapped=true` plus
  `upstream_identity_not_verified=true`. The backend slug is carried by the
  dispatch `provider` field (`cli://zcode`). CLI-injected harness instructions
  are not stripped or hidden; their effect is quantified through the efficiency
  comparison instead. The account model identity is operator-declared — the
  upstream model behind the CLI registry is not independently verified through
  this route, and the capacity registry entry
  (`cli://zcode|GLM-5.3-Flash`, 1,000,000 context / 128,000 output, copied from
  the documented glm-5.3-flash ceilings) carries the same operator-declared
  wording as the gateway entries. No `cli://codex` capacity entry exists yet;
  unknown capacity refuses dispatch until an authenticated model identity can be
  probed after codex login.
- Usage is only persisted when the CLI really reports tokens (provider-reported
  usage on the v1 log row); missing CLI usage is not fabricated — the existing
  v1 estimation path marks `estimated`, and dispatch rows without usage keep
  their unknown/absent state. Prices are never written: `price_json` stays null
  for subscription consumption and price-based budgets keep failing with
  `AMOUNT_BUDGET_PRICE_UNKNOWN`. Subscription consumption is recorded as
  price-unknown quota use, never as 0 or "free".
- Concurrency is runtime configuration only: the existing resolution order
  (`AIEDU_PROVIDER_CONCURRENCY` override, persisted `max_concurrency`, active
  profile `provider_concurrency`) and the frozen per-run
  `execution_policy.provider_concurrency` stay authoritative; no account-measured
  value is written into code, tests or documentation as a constant.
- ToS boundary: headless CLI entry points (`zcode -p`/`app-server`, `codex exec`)
  are the official automation interfaces and are the only local-CLI channels;
  web automation is out of scope and not implemented.
- Independence rules are unchanged: workflow roles remain user-assigned via
  `workflow_roles`; family labels follow the operator-declared upstream model
  identity; same-family quality reviews keep the
  `MODEL_FAMILY_NOT_INDEPENDENT` audit fact and are not promoted to independent
  verification.

Consequences:

- Every native stage can now run on subscription quota without keys, with the
  same durability, audit and failure semantics as HTTP providers. The account
  quota consumed by a killed process stays unknown; quarantined historical calls
  remain immutable.
- A CLI upgrade that changes output shapes is a new backend behavior and is
  surfaced by re-running the probe tooling; transport metadata currently records
  the backend slug but not a CLI/backend version stamp, which remains a small
  honest gap until added.
- codex is implemented but unverified: without login it cannot be capacity-
  registered, and dispatch refuses on unknown capacity rather than guessing.
- The zcode route requires one `zcode login` authorization; the missing-login
  failure is a real 401-class record, not a silent fallback.

Verification:

- `tests/test_local_cli_transport.py`: 13 passed (2026-12-20 run, isolated test
  suffix database, pytest temp redirected into the workspace). Covers slug
  parsing and `cli://` validation, the codex success/empty/rate-limit/auth/
  crash/timeout-kill paths, large-prompt stdin fidelity, the zcode
  `workspace/generateText` roundtrip including `provider_not_found` → 401 and
  timeout → unknown, usage passthrough, profile snapshot injection and the
  honest `transport_meta` flags.
- `services/bridge/test_bridge.py`: 4/4 protocol paths passed (2026-12-20 run,
  temp redirected into the workspace).
- Single-call probe evidence:
  `评测/运行记录/2026-12-20-zero-key-transports/probe-zcode.jsonl` records a real
  zcode probe ending in `outcome=error`, `http_status=401`
  (`provider_not_found`, login not yet completed) — kept as an honest failure,
  not retried. Follow-up probe attempts the same day
  (`probe-zcode-envfix.jsonl`, 17:53-17:56) ended the same way plus one
  retryable bundled-release error, so the zcode route is still pre-login as of
  this ADR's evidence snapshot.
- Accounting verification tooling:
  `评测/运行记录/2026-12-20-zero-key-transports/tools/verify_accounting.py`
  introspects the actual database schema read-only and self-tests 18 checks
  against a fixture database (`verify_accounting-selftest.json`), including
  price-absent-never-zero and missing-field honesty; it has not yet run against
  a real task database.
- The two-channel live configured-task end-to-end runs and the same-caliber
  efficiency comparison are still pending; their rows are explicit placeholders
  in `评测/运行记录/2026-12-20-zero-key-transports/efficiency-comparison.md` and
  must be backfilled by the main agent from real run receipts only.

## ADR-2026-12-22-01 隔离评测与训练包复核

复用 Wasmtime 支持 C17/C++17，标准 Python 3 与 Java 21 使用本机预置的 Linux 容器。两条路径都执行单点标准输入输出判定，使用固定的输出比较规则。历史整数解释器保留既有语义。判题通过有界的进程内队列返回结果，便于编辑器在冷启动或编译期间继续工作。

包校验值用于确认内容是否对应本机已有复核。外来包由本机隔离环境重放输入和期望输出，然后在用户显式启动时调用 C 盲解。模型和判题程序的运行权限、用量空间及证据来源各自记录。接口、配套镜像要求与版本见 [训练文档](training.md)。
