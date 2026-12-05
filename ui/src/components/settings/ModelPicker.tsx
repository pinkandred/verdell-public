import React, { useMemo, useRef, useState } from 'react';
import type { ProviderModel } from '../../lib/api';
import {
  MAX_VISIBLE_MODELS,
  PRICE_LABEL,
  ROUTER_NOTE,
  asProviderModels,
  formatContext,
  formatPricing,
  isRichCatalog,
  searchModels,
  type ModelsStatus,
} from '../../lib/models';

export interface ModelPickerProps {
  value: string;
  onChange: (id: string) => void;
  onCommit?: (id: string) => void;
  models: Array<ProviderModel | string>;
  status?: ModelsStatus;
  onNeedModels?: () => void;
  ariaLabel: string;
  inputAriaLabel: string;
  placeholder?: string;
  emptyOptionLabel?: string;
  disabled?: boolean;
}

const FIELD = 'w-full px-2 py-1.5 rounded-lg border border-verdell-chocolate/20 bg-white text-xs';
const BADGE: Record<string, string> = {
  free: 'bg-emerald-100 text-emerald-900 border-emerald-700/30',
  paid: 'bg-amber-100 text-amber-900 border-amber-700/30',
  variable: 'bg-sky-100 text-sky-900 border-sky-700/30',
  unknown: 'bg-verdell-chocolate/10 text-verdell-chocolate/80 border-verdell-chocolate/20',
};

function ModelRow({ model }: { model: ProviderModel }) {
  const title = model.name && model.name !== model.id ? model.name : model.id;
  const context = formatContext(model.context_length);
  const pricing = formatPricing(model);
  return (
    <span className="block">
      <span className="flex items-center gap-1.5">
        <span className="font-bold truncate">{title}</span>
        {model.price_kind && (
          <span className={`shrink-0 px-1.5 rounded border text-[10px] font-bold ${BADGE[model.price_kind]}`}>
            {PRICE_LABEL[model.price_kind]}
          </span>
        )}
      </span>
      {title !== model.id && <span className="block text-[10px] text-verdell-chocolate/70 truncate">{model.id}</span>}
      {model.router && <span className="block text-[10px] font-bold text-verdell-chocolate/80">{ROUTER_NOTE}</span>}
      {model.catalog_missing && <span className="block text-[10px] text-verdell-coral">Saved, not in the current catalog</span>}
      {(context || pricing || model.input_modalities?.length || model.output_modalities?.length) && (
        <span className="block text-[10px] text-verdell-chocolate/70">
          {[context && `${context} context`, pricing, (model.input_modalities?.length || model.output_modalities?.length)
            ? `${(model.input_modalities || []).join(', ')} → ${(model.output_modalities || []).join(', ')}` : '']
            .filter(Boolean).join(' · ')}
        </span>
      )}
      {model.supported_parameters?.length ? (
        <span className="block text-[10px] text-verdell-chocolate/60 truncate" title={model.supported_parameters.join(', ')}>
          Supports: {model.supported_parameters.join(', ')}
        </span>
      ) : null}
    </span>
  );
}

/** A rich OpenRouter catalog is searchable, but the catalog never becomes a gate. */
export const ModelPicker: React.FC<ModelPickerProps> = ({
  value, onChange, onCommit, models: rawModels, status = 'idle', onNeedModels,
  ariaLabel, inputAriaLabel, placeholder = 'Model id', emptyOptionLabel = 'Choose a model', disabled,
}) => {
  const models = useMemo(() => asProviderModels(rawModels), [rawModels]);
  const rich = isRichCatalog(models);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [freeOnly, setFreeOnly] = useState(false);
  const [typing, setTyping] = useState(false);
  const container = useRef<HTMLDivElement>(null);
  const matches = useMemo(() => searchModels(models, typing ? query : '', freeOnly), [models, query, typing, freeOnly]);
  const typed = query.trim();
  const listed = models.some((model) => model.id === typed);
  const options = [
    ...(emptyOptionLabel && !typing ? [{ kind: 'clear' as const }] : []),
    ...matches.slice(0, MAX_VISIBLE_MODELS).map((model) => ({ kind: 'model' as const, model })),
    ...(typing && typed && !listed ? [{ kind: 'manual' as const, id: typed }] : []),
  ];

  if (!rich && models.length > 0) {
    return (
      <select aria-label={ariaLabel} value={value} disabled={disabled}
        onChange={(event) => { onChange(event.target.value); onCommit?.(event.target.value); }} className={FIELD}>
        <option value="">{emptyOptionLabel}</option>
        {models.map((model) => <option key={model.id} value={model.id}>{model.id}</option>)}
      </select>
    );
  }

  if (!rich) {
    return (
      <input aria-label={inputAriaLabel} placeholder={placeholder} value={value} disabled={disabled}
        onFocus={() => { onNeedModels?.(); }} onChange={(event) => onChange(event.target.value)}
        onBlur={(event) => onCommit?.(event.target.value)} className={FIELD} />
    );
  }

  const commit = (id: string) => {
    onChange(id); onCommit?.(id); setOpen(false); setTyping(false); setQuery('');
  };
  const onBlur = (event: React.FocusEvent<HTMLDivElement>) => {
    if (container.current?.contains(event.relatedTarget as Node | null)) return;
    setOpen(false); setTyping(false); setQuery('');
  };
  return (
    <div ref={container} className="relative" onBlur={onBlur}>
      <input role="combobox" aria-label={ariaLabel} aria-expanded={open} aria-autocomplete="list"
        autoComplete="off" spellCheck={false} placeholder={placeholder} disabled={disabled}
        value={typing ? query : value}
        onFocus={() => { setOpen(true); if (models.length === 0) onNeedModels?.(); }}
        onChange={(event) => { setQuery(event.target.value); setTyping(true); setOpen(true); }}
        onKeyDown={(event) => {
          if (event.key === 'Escape') { event.preventDefault(); setOpen(false); setTyping(false); setQuery(''); }
          if (event.key === 'Enter' && open && options[0]) {
            event.preventDefault();
            const option = options[0];
            commit(option.kind === 'model' ? option.model.id : option.kind === 'manual' ? option.id : '');
          }
        }} className={FIELD} />
      {open && (
        <div className="absolute z-30 mt-1 w-full min-w-64 rounded-lg border border-verdell-chocolate/30 bg-white shadow-lg"
          onMouseDown={(event) => event.preventDefault()}>
          <div className="flex items-center justify-between gap-2 px-2 py-1.5 border-b border-verdell-chocolate/10">
            <button type="button" aria-pressed={freeOnly} onClick={() => setFreeOnly((current) => !current)}
              className={`px-2 py-0.5 rounded border text-[10px] font-bold ${freeOnly ? BADGE.free : 'border-verdell-chocolate/20'}`}>
              Free only
            </button>
            <span className="text-[10px] text-verdell-chocolate/60">{status === 'loading' ? 'Loading models…' : `${matches.length} models`}</span>
          </div>
          <div role="listbox" aria-label={`${ariaLabel} options`} className="max-h-64 overflow-y-auto">
            {options.map((option, index) => (
              <div key={option.kind === 'model' ? option.model.id : option.kind === 'manual' ? option.id : 'clear'} role="option"
                aria-selected={option.kind === 'model' ? option.model.id === value : option.kind === 'clear' && value === ''}
                onClick={() => commit(option.kind === 'model' ? option.model.id : option.kind === 'manual' ? option.id : '')}
                className={`px-2 py-1.5 text-xs cursor-pointer ${index === 0 ? 'bg-verdell-mustard/20' : ''}`}>
                {option.kind === 'clear' ? emptyOptionLabel : option.kind === 'manual' ? <>Use <b>{option.id}</b></> : <ModelRow model={option.model} />}
              </div>
            ))}
          </div>
          {!options.length && <p className="px-2 py-1 text-[10px] text-verdell-chocolate/70">No model matches. Type an id to use it manually.</p>}
        </div>
      )}
    </div>
  );
};
