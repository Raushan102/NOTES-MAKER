// Plain words for the short reason codes the backend sends when the AI fails.

const REASONS = {
  not_configured: "No AI key or model name is configured.",
  rate_limited: "The AI provider is rate limiting the requests right now.",
  provider_busy: "The AI provider is temporarily busy.",
  bad_key: "The AI provider rejected the API key.",
  model_not_found: "The AI provider does not know the configured model name.",
  timeout: "The AI did not answer in time.",
  invalid_output: "The AI returned data that did not pass the checks.",
  quota_exceeded: "The AI quota is used up for now.",
  no_seed_content: "There is no saved content to fall back to for this topic.",
  provider_error: "The AI provider request failed.",
  unknown: "The AI failed for an unknown reason.",
  narration_mismatch: "The narration did not match the recorded steps.",
  answers_disagreed: "The quiz answers did not agree between two checks.",
  review_rejected: "The AI reviewer did not accept the content.",
  checks_failed: "The generated content did not pass the checks.",
};

export function reasonText(code) {
  if (!code) return null;
  return REASONS[code] || `The AI failed (${code}).`;
}
