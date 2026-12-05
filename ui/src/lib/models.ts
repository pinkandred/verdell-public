import type { PriceKind, ProviderModel } from './api';

export const MAX_VISIBLE_MODELS = 100;
export type ModelsStatus = 'idle' | 'loading' | 'ready' | 'error';

export const PRICE_LABEL: Record<PriceKind, string> = {
  free: 'Free', paid: 'Paid', variable: 'Variable', unknown: 'Unknown',
};

export const ROUTER_NOTE = 'Router — model varies per call';

export function asProviderModels(items: Array<ProviderModel | string> | undefined): ProviderModel[] {
  return (items || []).map((item) => typeof item === 'string' ? { id: item, name: item } : item);
}

export function isRichCatalog(models: ProviderModel[]): boolean {
  return models.some((model) => model.price_kind !== undefined);
}

export function searchModels(models: ProviderModel[], query: string, freeOnly = false): ProviderModel[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  return models.filter((model) => {
    if (freeOnly && model.price_kind !== 'free') return false;
    const haystack = `${model.id} ${model.name || ''}`.toLowerCase();
    return words.every((word) => haystack.includes(word));
  });
}

export function formatContext(length: number | undefined): string | null {
  if (!Number.isFinite(length) || !length || length <= 0) return null;
  const binary = Number.isInteger(length) && (length & (length - 1)) === 0;
  const unit = binary ? 1024 : 1000;
  if (length >= unit * unit) return `${trim((length / (unit * unit)).toFixed(1))}M`;
  if (length >= unit) return `${Math.round(length / unit)}K`;
  return String(length);
}

function trim(value: string): string {
  return value.includes('.') ? value.replace(/\.?0+$/, '') : value;
}

export function pricePerMillion(value: string | number | undefined): string | null {
  if (value === undefined || value === '') return null;
  const dollars = Number(value) * 1_000_000;
  if (!Number.isFinite(dollars) || dollars < 0) return null;
  if (dollars >= 100) return `$${Math.round(dollars)}`;
  const fixed = dollars.toFixed(3);
  return `$${fixed.endsWith('0') ? fixed.slice(0, -1) : fixed}`;
}

export function formatPricing(model: ProviderModel): string | null {
  if (model.price_kind !== 'paid') return null;
  const input = pricePerMillion(model.pricing_prompt);
  const output = pricePerMillion(model.pricing_completion);
  if (input && output) return `${input} in / ${output} out per 1M`;
  if (input) return `${input} in per 1M`;
  if (output) return `${output} out per 1M`;
  return null;
}
