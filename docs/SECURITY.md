# Security and Data Privacy

## Threat Model

Defends against:
1. LLM provider seeing client names or run IDs
2. Log dump exposing PII
3. Single compromised agent affecting others

NOT defended (documented):
- Malicious filesystem access
- Network MITM (TLS assumed)
- Provider data misuse (contract dependent)

## Redaction Flow

Agent calls SafeLLMClient.chat with redact_entities and redact_run_ids.
Redactor replaces APPLE_INC with ENTITY_01 token, apple_cf_v1 with RUN_01 token.
Inner LLMClient sends redacted prompt to provider.
SHA-256 hash of prompt and response stored in audit log.
No raw prompt or response anywhere.

## What Gets Redacted

- Entity names: YES (to ENTITY_NN tokens) - direct PII
- Run IDs: YES (to RUN_NN tokens) - indirect PII
- Amounts (paise): NO - would break Diagnostician math
- Dates: NO - not PII here
- Account codes: NO - no PII

Amounts limitation: scaling breaks arithmetic. Production strategy is
provider no-training contract plus whitelisted providers.

## Providers

Dev (current): DeepSeek via OpenRouter. NO training clause confirmed.
Never use in production.

Production options:
- Azure OpenAI EU (eu-west): no-training YES, SOC2 YES, GDPR YES
- Anthropic US: no-training YES, SOC2 YES, GDPR YES

Switch via src/fde/ai/security/provider.py

## Audit Log

Location: outputs/_audit/llm_calls.jsonl

Per call entry includes:
- timestamp, prompt_hash (SHA-256 first 16 chars), response_hash
- tokens_in, tokens_out, cost_usd
- entities_redacted count, run_ids_redacted count
- NO raw prompts, NO raw responses, NO PII

## Known Gaps

- Amounts not redacted (documented, provider contract compensates)
- Dev provider has no training clause (dev only, not for production)
- No on-prem option yet (future)
- English-only test coverage

## Verification

Run: FDE_SAFE_MODE=1 python dev/eval.py
Must stay at 38/38. Any drop means redaction broke a check.
