# Preview Generation Diagnosis

Date: 2026-05-24

## Findings

1. Dashboard preview could effectively run final-grade work when the selected/default mode was not enforced end to end. The intended preview model is now `QUIZ_PREVIEW_MODEL=deepseek-v4-flash`; final/enhance uses `QUIZ_FINAL_MODEL=deepseek-v4-pro`.
2. Preview could inherit provider settings from `.env`, including `DEEPSEEK_THINKING_ENABLED=true` and `DEEPSEEK_REASONING_EFFORT=max`. Preview now explicitly disables thinking and clears reasoning effort on the provider.
3. Final-grade critic/repair stages were available in the shared generator. Preview now takes a separate fast path and does not call `self_review`, multi critics, or `repair`; it only records lightweight local programmatic validation.
4. Final questions use small batches (`QUESTION_BATCH_SIZE=2`), so 15-18 questions can become 8-9 serial LLM calls. Preview now calls `question_writer` once for 15 questions.
5. Final result profiles use per-profile details (`PROFILE_BATCH_SIZE=1` / `result_profile_detail_N`), so 6-10 profiles can become 6-10 serial LLM calls. Preview now calls one compact result profile writer for 6 short profiles.
6. Job timeout existed mostly as a status-expiry check. A polling/status read could mark a job timed out, but an in-flight HTTP request could continue until its provider timeout returned. Preview now uses `QUIZ_PREVIEW_JOB_TIMEOUT_SECONDS=300` plus per-stage `LLM_STAGE_TIMEOUT_SECONDS=90`.
7. Cancel marked the in-memory job as cancelled and stops later stages through the progress callback. It cannot abort an already in-flight HTTP socket, but the next progress/stage boundary raises and prevents later stages from starting.
8. LLM stage timeout was not a hard preview contract before. Preview now wraps each LLM stage with the configured stage timeout and uses wrapper-level retry so `LLM_STAGE_MAX_RETRIES=1` means at most one stage retry.
9. Degraded artifacts existed for some failures, but not consistently as the normal preview path. Preview now degrades topic/product/questions/profiles/promotion independently and continues assembling a valid `QuizProductSpec`.
10. Jobs could stay `running` for 800s/3000s because the work could use pro/final behavior: thinking/max reasoning, batched questions, per-profile profile details, provider retries, and no visible worker-side stop until a later boundary.
11. Live Dashboard debugging showed an additional operational cause: the local uvicorn processes on `8000`/`8001` were started without `--reload`, so they kept old imported code after the preview fix. They also read a local `.env` where `QUIZ_GENERATION_MODEL=deepseek-v4-pro` and the new preview/final config keys were missing.
12. Code review found `STRICT_PREVIEW` was inverted: if enabled, it bypassed the preview fast path and ran the shared final-style staged path. Preview now always uses the preview fast path when `generation_mode=preview`.
13. Live preview generation then exposed a schema-normalization issue: `question_writer` returned `scores`, but with dimension names that did not exactly match the product plan. The normalizer filtered those scores out and reported `option.scores` as missing. Score normalization now maps unknown score keys onto the declared dimensions, keeps options at 2-3 dimensions, and degraded questions are generated against the current plan dimensions.
14. A later preview run completed all five LLM stages but failed at assemble because `compact_result_profile_writer` returned an `advice` field shorter than the schema minimum. Preview profile normalization now pads short `detailed_description` and `advice` text before validation while still keeping them within preview-length limits.
15. Preview needed a schema-safe boundary rather than one-off field patches. A local pre-assemble repair layer now normalizes questions, profiles, and promotion packages against the current plan dimensions and fills required profile arrays (`why_you_match`, `strengths`, `blind_spots`) before `QuizProductSpec` validation. If validation still fails, the same local repair runs again from the assembled payload.
16. Supabase production schema may not include the optional `quiz_products.generation_metadata` column even though local SQL defines it. Because the preview path must not require a Supabase migration, `insert_rows` now retries `quiz_products` inserts without `generation_metadata` when PostgREST returns `PGRST204` for that column.

## Fixed Preview Contract

Preview is a fast path with at most five LLM stages:

1. `topic_strategist`
2. `product_designer`
3. `question_writer` once for 15 questions
4. `compact_result_profile_writer` once for 6 short profiles
5. `xhs_promotion_writer`

Each preview stage retries at most once. If it still fails, the generator records a degraded artifact, uses local structured fallback content for that section, and continues. Final mode keeps the slower `deepseek-v4-pro` path with longer output, self review, quality gate, and repair.
