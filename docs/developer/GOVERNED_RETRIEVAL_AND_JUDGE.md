# Retrieval and LLM judge on `/v1/execute`

Both are set on a prompt version, with `rag_policy` and `judge_policy` in
`POST /admin/api/prompt-versions`. Both are off by default.

## Retrieval (RAG)

Set `ENABLE_RAG=true`, then:

1. Create a domain and add documents in **Risk → RAG Domains**, or with
   `/admin/api/rag-domains`. Send the text as `content` (up to 500,000 characters) on a
   source with `source_type: "document"`.
2. Someone with `rag:approve` reads the text, approves the source and activates the
   domain. Both need step-up verification. Text cannot be changed after it is added: add
   a new source and revoke the old one.
3. Create a prompt version that names the domain:

```json
{
  "rag_policy": {
    "enabled": true,
    "domain_ids": ["hr"],
    "top_k": 4,
    "require_citations": true,
    "query_variable": "question"
  }
}
```

The search text is `query_variable`, or all variables when it is not set. The passages
found replace `{rag_context}` in the template, or go at the end when the template does
not have it. A caller cannot set `rag_context` itself.

The answer comes from the `RAI_AI_*` model, unless the prompt version names a provider in
`model_policy`. See `docs/MULTI_PROVIDER_SETUP.md`.

The answer must cite a passage we sent, as `[1]`. `citations_refs` in the response lists
the cited sources. An answer without a valid citation is blocked with
`rag_citations_missing`, unless `require_citations` is `false`.

Limits to know:

- Search is by words, in any language, with common Arabic spelling differences folded.
  It does not understand synonyms and there is no vector index.
- Sources of type `web`, `database` or `api` are listed but not read or crawled.
- `leakage_risk_level: "high"`, or any `redaction_rules`, masks personal data before the
  model sees the passage.
- A citation shows which source the model pointed to. It does not prove that the source
  supports the claim.
- Domains belong to the whole installation, not to one tenant. Only platform
  administrators manage them.
- Answers that use retrieval are never cached.

## LLM judge

Set `ENABLE_JUDGE=true` and the `RAI_AI_*` provider, then:

```json
{
  "judge_policy": {
    "enabled": true,
    "criteria": ["Answers the question", "Makes no promise about refunds"],
    "threshold": 0.7
  }
}
```

After the output guard allows an answer, a second model scores it from 0 to 1. The
answer is blocked when:

| Reason code | Meaning |
|---|---|
| `judge_score_below_threshold` | The score is too low. A case is opened when cases are on. |
| `judge_unavailable` | No provider, an error, or a reply that is not a score. |
| `judge_required_disabled` | The prompt needs a judge and `ENABLE_JUDGE` is off. |

The input variables and the answer are sent to the `RAI_AI_*` provider. The judge adds
one model call to each request that is not served from the cache. A judge is a model and
can be wrong: use it next to the rule-based guards, not in place of them.
