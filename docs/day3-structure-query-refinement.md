# B03 structure hint refinement

Follow-up to #67, offline only. No change to legacy requirements, ranking,
fallback, model recognition or production activation.

- Korean direction boundaries with particle allowance; require physical
  context for dimension axes. Resolution axes are separate, print artifacts
  do not imply dimensions. Mixed physical and resolution axes are ambiguous.
- Explicit reference label lists and guide branch labels. No inferred
  figure/step relationships. Unqualified number in mixed figure/note context
  remains unbound.
- Explicit region expressions, preserving the literal qualification and
  never inferring country/group membership. Bracket boundaries prevent
  dangling fragments in structure conditions.
- Additive optional fields `resolution_axes`, `region_conditions` and
  intent labels; `structure_query_v1` remains compatible. `step` references
  require independent guide verification. `production_enabled=False`.
- Evidence type translation into G03 records remains the B08 loader's
  responsibility. No actual retrieval/answer quality claim.

Tests use generalized synthetic cases; no official hidden examples, API
calls, embedding or index mutation.

## Review follow-up

Add Hong Kong and Taiwan to explicit region names. Preserve combined regional expressions. No country-group inference or production activation.
