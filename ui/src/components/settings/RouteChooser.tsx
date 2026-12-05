/**
 * The one control for choosing, or inheriting, a model.
 *
 * Every routing surface in the product uses this and nothing else — Verdell's
 * own model, the global default, a project, an orchestration role, a Collective
 * member. One control means one set of words for inheritance, one readout for
 * "what is this actually using", and one place a mistake would have to be fixed.
 *
 * It shows the *effective* route, not the configured one, because those differ
 * exactly when the question matters: a level that inherits has nothing written
 * at it and everything to explain.
 */
import React, { useEffect, useState } from 'react';
import type { EffectiveRoute, ExecutionBackend, ProviderDescription } from '../../lib/api';
import { originLabel, providerReadiness, refusalMessage } from '../../lib/routing';
import type { ProviderModel } from '../../lib/api';
import { asProviderModels, type ModelsStatus } from '../../lib/models';
import { ModelPicker } from './ModelPicker';

export interface RouteChoice {
  account: string;
  model: string;
  fallback: string;
  fallbackModel: string;
  backend: ExecutionBackend;
}

export interface RouteChooserProps {
  label: string;
  /** One sentence saying what this level decides. */
  description?: string;
  providers: ProviderDescription[];
  /** What is written at this level, or null when this level inherits. */
  configured: {
    account: string;
    model: string;
    fallback?: string;
    fallbackModel?: string;
    backend?: ExecutionBackend;
  } | null;
  /** What actually answers, and where it came from. Null while loading. */
  effective: EffectiveRoute | null;
  /** Absent at the top level, which has nothing above it to inherit from. */
  inheritLabel?: string;
  /** Fallback lives on a route row; an agent record has nowhere to hold one. */
  allowFallback?: boolean;
  /** Said in place of a fallback control where one cannot be stored. */
  fallbackNote?: string;
  projectName?: string;
  agentName?: string;
  busy?: boolean;
  onChoose: (choice: RouteChoice) => void;
  onInherit?: () => void;
  /** Model ids this provider published, if it publishes any. */
  modelsFor: (accountId: string) => Array<ProviderModel | string>;
  /** Rich metadata is optional; bare provider lists keep their existing control. */
  modelCatalogFor?: (accountId: string) => ProviderModel[];
  modelStatusFor?: (accountId: string) => ModelsStatus;
  onNeedModels?: (accountId: string) => void;
  /** When true, show Provider / Claude Code / Codex backend control. */
  allowBackend?: boolean;
  /** Models discoverable for the Codex CLI runtime. */
  codexModels?: string[];
}

export const RouteChooser: React.FC<RouteChooserProps> = ({
  label,
  description,
  providers,
  configured,
  effective,
  inheritLabel,
  allowFallback = false,
  fallbackNote,
  projectName,
  agentName,
  busy = false,
  onChoose,
  onInherit,
  modelsFor,
  modelCatalogFor,
  modelStatusFor,
  onNeedModels,
  allowBackend = false,
  codexModels = [],
}) => {
  const [account, setAccount] = useState(configured?.account || '');
  const [model, setModel] = useState(configured?.model || '');
  const [fallback, setFallback] = useState(configured?.fallback || '');
  const [fallbackModel, setFallbackModel] = useState(configured?.fallbackModel || '');
  const [backend, setBackend] = useState<ExecutionBackend>(configured?.backend || 'provider');
  const [explicit, setExplicit] = useState(Boolean(configured));

  // A route changed elsewhere — another panel, another tab — is the truth. The
  // form follows it rather than holding a stale draft the user never typed.
  useEffect(() => {
    setAccount(configured?.account || '');
    setModel(configured?.model || '');
    setFallback(configured?.fallback || '');
    setFallbackModel(configured?.fallbackModel || '');
    setBackend(configured?.backend || 'provider');
    setExplicit(Boolean(configured));
  }, [
    configured?.account,
    configured?.model,
    configured?.fallback,
    configured?.fallbackModel,
    configured?.backend,
  ]);

  const knownItems =
    backend === 'codex'
      ? codexModels
      : backend === 'claude-code'
        ? modelsFor('claude-code')
        : modelsFor(account);
  const known = asProviderModels(knownItems).map((item) => item.id);
  const catalog = modelCatalogFor?.(backend === 'provider' ? account : backend) || [];
  const chosen = providers.find((item) => item.id === account);
  const pickerEnabled = Boolean(modelCatalogFor && chosen);
  const catalogModels = pickerEnabled ? catalog : [];
  const catalogStatus = modelStatusFor?.(backend === 'provider' ? account : backend) || 'idle';
  const modelMissingFromList = Boolean(model) && known.length > 0 && !known.includes(model);
  const modelOptions = [
    ...(modelMissingFromList
      ? [
          {
            id: model,
            label:
              backend === 'codex' || account === 'openai-codex' || account === 'codex'
                ? `${model} — Not available on this account`
                : `${model} — Not verified`,
            disabled: true,
          },
        ]
      : []),
    ...known.map((id) => ({ id, label: id, disabled: false })),
  ];
  const resolved = effective?.resolved || null;
  const refusal = refusalMessage(effective?.refusal, providers);
  const origin = resolved ? originLabel(resolved.origin, { projectName, agentName }) : '';
  const resolvedBackend = resolved?.backend || 'provider';
  const resolvedProvider =
    resolvedBackend === 'claude-code'
      ? 'Claude Code'
      : resolvedBackend === 'codex'
        ? 'Codex'
        : resolved
          ? providers.find((item) => item.id === resolved.account)?.label || resolved.account
          : '';
  const chosenState = chosen ? providerReadiness(chosen) : null;
  const canInherit = Boolean(inheritLabel && onInherit);
  const id = label.toLowerCase().replace(/[^a-z0-9]+/g, '-');
  const emit = (next: Partial<RouteChoice> & { backend?: ExecutionBackend } = {}) => {
    onChoose({
      account: next.account ?? account,
      model: next.model ?? model,
      fallback: next.fallback ?? fallback,
      fallbackModel: next.fallbackModel ?? fallbackModel,
      backend: next.backend ?? backend,
    });
  };

  return (
    <section
      className="space-y-2.5 p-4 rounded-xl border border-verdell-chocolate/20 bg-white/40"
      aria-labelledby={`${id}-heading`}
    >
      <div>
        <h4 id={`${id}-heading`} className="font-sans font-bold text-sm text-verdell-chocolate">
          {label}
        </h4>
        {description && (
          <p className="font-serif italic text-[11px] text-verdell-chocolate/75 mt-0.5">
            {description}
          </p>
        )}
      </div>

      {/* What is actually in force. Always present, so "why is it using that"
          never needs a second click to answer. */}
      <p
        className="text-[11px] font-sans"
        role="status"
        data-testid={`${id}-effective`}
      >
        {!effective ? (
          <span className="text-verdell-chocolate/50">Reading the current setting…</span>
        ) : resolved ? (
          <>
            <span className="font-bold text-verdell-chocolate">
              {resolvedProvider} · {resolved.model}
            </span>
            {origin && <span className="text-verdell-chocolate/70"> — {origin}</span>}
            {resolved.actual_model && resolved.actual_model !== resolved.model && (
              <span className="text-verdell-chocolate/70">{` · runtime used ${resolved.actual_model}`}</span>
            )}
            {resolved.fallback && (
              <span className="text-verdell-chocolate/70">
                {' '}
                · falls back to {resolved.fallback}
              </span>
            )}
          </>
        ) : (
          <span className="font-bold text-verdell-coral">{refusal}</span>
        )}
      </p>

      {canInherit && (
        <div className="flex gap-4 text-[11px] font-sans" role="radiogroup" aria-label={label}>
          <label className="flex items-center gap-1.5">
            <input
              type="radio"
              name={`${id}-mode`}
              checked={!explicit}
              disabled={busy}
              onChange={() => {
                setExplicit(false);
                onInherit?.();
              }}
            />
            {inheritLabel}
          </label>
          <label className="flex items-center gap-1.5">
            <input
              type="radio"
              name={`${id}-mode`}
              checked={explicit}
              disabled={busy}
              onChange={() => {
                setExplicit(true);
                // Open on what is actually in force. This level has nothing
                // written at it, so the only honest starting point is the route
                // it is inheriting -- otherwise the readout says "Codex ·
                // gpt-6-astra" while the controls underneath offer to choose a
                // provider, and the screen contradicts itself.
                if (!configured && resolved) {
                  setBackend((resolved.backend || 'provider') as ExecutionBackend);
                  setAccount(resolved.account || '');
                  setModel(resolved.model || '');
                }
              }}
            />
            Choose a model
          </label>
        </div>
      )}

      {(!canInherit || explicit) && (
        <>
          {allowBackend && (
            <label className="block">
              <span className="sr-only">{`${label} backend`}</span>
              <select
                aria-label={`${label} backend`}
                value={backend}
                disabled={busy}
                onChange={(event) => {
                  const next = event.target.value as ExecutionBackend;
                  setBackend(next);
                  setAccount(next === 'provider' ? account : '');
                  setModel('');
                  setFallback('');
                  setFallbackModel('');
                }}
                className="w-full px-2 py-1.5 rounded-lg border border-verdell-chocolate/20 bg-white text-xs mb-2"
              >
                <option value="provider">Provider</option>
                <option value="claude-code">Claude Code</option>
                <option value="codex">Codex</option>
              </select>
            </label>
          )}

          <div className="grid grid-cols-2 gap-2">
            {backend === 'provider' ? (
              <label className="contents">
                <span className="sr-only">{`${label} provider`}</span>
                <select
                  aria-label={`${label} provider`}
                  value={account}
                  disabled={busy}
                  onChange={(event) => {
                    setAccount(event.target.value);
                    setModel('');
                  }}
                  className="px-2 py-1.5 rounded-lg border border-verdell-chocolate/20 bg-white text-xs"
                >
                  <option value="">Choose a provider</option>
                  {providers.map((provider) => {
                    const readiness = providerReadiness(provider);
                    return (
                      <option key={provider.id} value={provider.id}>
                        {`${provider.label || provider.id} — ${readiness.label}`}
                      </option>
                    );
                  })}
                </select>
              </label>
            ) : (
              <div className="px-2 py-1.5 rounded-lg border border-verdell-chocolate/10 bg-white/60 text-xs text-verdell-chocolate/70">
                {backend === 'claude-code' ? 'Claude Code runtime' : 'Codex runtime'}
              </div>
            )}
            {pickerEnabled ? (
              <ModelPicker
                value={model}
                onChange={setModel}
                models={catalogModels}
                status={catalogStatus}
                onNeedModels={() => onNeedModels?.(backend === 'provider' ? account : backend)}
                ariaLabel={`${label} model`}
                inputAriaLabel={`${label} model id`}
                placeholder={backend === 'claude-code' ? 'Optional model id' : 'Model id'}
                emptyOptionLabel={backend === 'claude-code' ? 'Default Claude model' : 'Choose a model'}
                disabled={busy}
              />
            ) : known.length > 0 || modelMissingFromList ? (
              <select
                aria-label={`${label} model`}
                value={model}
                disabled={busy}
                onChange={(event) => setModel(event.target.value)}
                className="px-2 py-1.5 rounded-lg border border-verdell-chocolate/20 bg-white text-xs"
              >
                <option value="">
                  {backend === 'claude-code' ? 'Default Claude model' : 'Choose a model'}
                </option>
                {modelOptions.map((item) => (
                  <option key={item.id} value={item.id} disabled={item.disabled}>
                    {item.label}
                  </option>
                ))}
              </select>
            ) : (
              // No invented list. A provider that publishes no models gets a
              // field for the id, because guessing model names in the frontend
              // is how a UI offers something the provider does not have.
              <input
                aria-label={`${label} model id`}
                placeholder={backend === 'claude-code' ? 'Optional model id' : 'Model id'}
                value={model}
                disabled={busy}
                onChange={(event) => setModel(event.target.value)}
                className="px-2 py-1.5 rounded-lg border border-verdell-chocolate/20 bg-white text-xs"
              />
            )}
          </div>

          {backend === 'provider' && chosenState && !chosenState.ready && (
            <p
              data-testid={`${id}-warning`}
              className="text-[11px] font-sans font-bold text-verdell-coral"
            >
              {chosen?.label || account} — {chosenState.label}
            </p>
          )}

          {modelMissingFromList && backend === 'codex' && (
            <p
              data-testid={`${id}-model-unavailable`}
              className="text-[11px] font-sans font-bold text-verdell-coral"
            >
              {backend === 'codex' || account === 'openai-codex' || account === 'codex'
                ? `${model} is not available on this Codex account.`
                : `${model} is not a verified model for this provider.`}
            </p>
          )}

          {allowFallback && backend === 'provider' && (
            <details className="text-[11px] font-sans">
              <summary className="cursor-pointer text-verdell-chocolate/70">Advanced</summary>
              <p className="font-serif italic text-verdell-chocolate/70 mt-1.5">
                A fallback is tried only when the first provider cannot serve, and only because
                you set one here. Verdell never looks for one on its own.
              </p>
              <div className="grid grid-cols-2 gap-2 mt-1.5">
                <select
                  aria-label={`${label} fallback provider`}
                  value={fallback}
                  disabled={busy}
                  onChange={(event) => {
                    setFallback(event.target.value);
                    setFallbackModel('');
                  }}
                  className="px-2 py-1.5 rounded-lg border border-verdell-chocolate/20 bg-white text-xs"
                >
                  <option value="">No fallback</option>
                  {providers.map((provider) => (
                    <option key={provider.id} value={provider.id}>
                      {provider.label || provider.id}
                    </option>
                  ))}
                </select>
                <input
                  aria-label={`${label} fallback model id`}
                  placeholder="Fallback model id"
                  value={fallbackModel}
                  disabled={busy || !fallback}
                  onChange={(event) => setFallbackModel(event.target.value)}
                  className="px-2 py-1.5 rounded-lg border border-verdell-chocolate/20 bg-white text-xs"
                />
              </div>
            </details>
          )}

          {!allowFallback && fallbackNote && (
            <details className="text-[11px] font-sans">
              <summary className="cursor-pointer text-verdell-chocolate/70">Advanced</summary>
              <p className="font-serif italic text-verdell-chocolate/70 mt-1.5">{fallbackNote}</p>
            </details>
          )}

          <button
            type="button"
            disabled={busy || (backend === 'provider' && !account) || (backend === 'codex' && modelMissingFromList)}
            onClick={() => emit()}
            className="px-3 py-1.5 rounded-lg border-1.5 border-verdell-chocolate bg-verdell-mustard text-xs font-bold disabled:opacity-50"
          >
            {`Save ${label.toLowerCase()}`}
          </button>
        </>
      )}
    </section>
  );
};
