# Candidate rejection evidence (T23a)

The transport receipt remains in CallDispatch and the committed artifact remains
in TutorialVersion. The product records business rejections in the current
GenerationJob checkpoint. Entries are append-only by source call ID. They bind
the validator version, source response and request hashes, consumer and stage,
unit, input and plan digests, receiving run and epoch, parent job and base
version. A correction references the first rejected call. Rejected records have
no publication receipt. Successful validation and successful publication still
have separate stage and version checkpoints.

A current lease is required to record an observation. Repeated observations of
the same call under its frozen request are idempotent. Stages remain the legacy
transport projection. The existing run_metrics dictionary exposes the bounded
rejection evidence. Absence of an observation means no rejection was observed
by this validator and gives no positive evidence. Legacy checkpoints require no
rewrite. The new guard applies only to explicitly rejected durable responses.

Record stable error codes and, for arrangement schema errors, bounded types and
field/index paths. Unknown extra names are redacted. Source labels, model
responses, Pydantic messages, inputs and context stay out of diagnostic records.

New configured runs freeze a checkpoint protocol. For a unit accepted before
a commit interruption, the worker stores the normalized unit blob with the
existing accepted StageResult. Recovery requires an exact context, plan, base
version, unit, source call and artifact digest before using those bytes.
For a settled first unbatched response with no acceptance checkpoint, recovery
may reconstruct the current request and use its exact or already-supported
compatible identity to obtain the one frozen response. The owning unit
validator checks it again. This path cannot authorize a provider call, run
source tools, or request a correction. If identity cannot be established or a
continuation, batch or block requires its own recovery evidence, the worker
reports that validation is required. History without the checkpoint protocol
retains its frozen recovery behavior.
