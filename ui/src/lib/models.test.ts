import { describe, expect, it } from 'vitest';
import { formatContext, formatPricing, searchModels } from './models';

const models = [
  { id: 'openrouter/free', name: 'Free Models Router', price_kind: 'free' as const, router: true },
  { id: 'vendor/alpha:free', name: 'Alpha', price_kind: 'free' as const, context_length: 131072 },
  { id: 'vendor/beta', name: 'Beta', price_kind: 'paid' as const, pricing_prompt: '0.000003', pricing_completion: '0.000015' },
  { id: 'vendor/gamma', name: 'Gamma', price_kind: 'variable' as const },
];

describe('OpenRouter model presentation', () => {
  it('searches ids and display names and can restrict to free pricing', () => {
    expect(searchModels(models, 'alpha').map((model) => model.id)).toEqual(['vendor/alpha:free']);
    expect(searchModels(models, '', true).map((model) => model.id)).toEqual([
      'openrouter/free', 'vendor/alpha:free',
    ]);
  });

  it('formats context and prompt/completion pricing without inferring from ids', () => {
    expect(formatContext(131072)).toBe('128K');
    expect(formatPricing(models[2])).toBe('$3.00 in / $15.00 out per 1M');
    expect(formatPricing(models[1])).toBeNull();
  });
});
