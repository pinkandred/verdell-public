/**
 * The providers, their state, and the one place a key is typed.
 *
 * The credential rules this component holds, all of them testable:
 *
 * - the field is masked and autofill is off
 * - the value lives in one piece of component state and is cleared in a
 *   `finally`, so it goes even when the save fails
 * - it is never rendered back; after a save the row shows a readiness label
 * - nothing is written to localStorage or sessionStorage
 * - nothing is logged
 * - it never reaches a URL — the client puts it in the body
 * - clearing needs a second, deliberate action
 *
 * A provider is listed whatever state it is in. One that cannot serve says so
 * and says why; hiding it would leave a person wondering where their account
 * went, and a route pointing at it would refuse for reasons nothing explained.
 */
import React, { useState } from 'react';
import type { ProviderDescription } from '../../lib/api';
import type { ProviderModel } from '../../lib/api';
import { asProviderModels } from '../../lib/models';
import { providerReadiness } from '../../lib/routing';

const FAMILIES = [
  'deepseek',
  'openai-codex',
  'claude-code',
  'anthropic',
  'openai-api',
  'gemini',
  'xai',
  'openrouter',
  'ollama',
  'openai_compatible',
] as const;

export interface ProviderListProps {
  providers: ProviderDescription[];
  busy?: boolean;
  onPutCredential: (accountId: string, secret: string) => Promise<void> | void;
  onClearCredential: (accountId: string) => Promise<void> | void;
  onSetEnabled: (accountId: string, enabled: boolean) => Promise<void> | void;
  onSetDefaultModel: (accountId: string, model: string) => Promise<void> | void;
  onAddProvider?: (input: {
    family: string;
    label: string;
    baseUrl: string;
    secret: string;
  }) => Promise<void> | void;
  onRemoveProvider?: (accountId: string) => Promise<void> | void;
  modelsFor: (accountId: string) => Array<ProviderModel | string>;
}

export const ProviderList: React.FC<ProviderListProps> = ({
  providers,
  busy = false,
  onPutCredential,
  onClearCredential,
  onSetEnabled,
  onSetDefaultModel,
  onAddProvider,
  onRemoveProvider,
  modelsFor,
}) => {
  // The only place a raw key exists in this app, and only between a keystroke
  // and a submit. Never persisted, never logged, never rendered back.
  const [secrets, setSecrets] = useState<Record<string, string>>({});
  const [confirming, setConfirming] = useState<string>('');
  const [defaults, setDefaults] = useState<Record<string, string>>({});
  const [family, setFamily] = useState<string>('deepseek');
  const [label, setLabel] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [newSecret, setNewSecret] = useState('');

  const submit = async (accountId: string) => {
    const secret = secrets[accountId];
    if (!secret) return;
    try {
      await onPutCredential(accountId, secret);
    } catch {
      // Reporting belongs to the caller that owns the API client — in the
      // product that is `saveSettings`, which puts the failure in the error
      // banner. Swallowing it here stops a rejected save from surfacing as an
      // unhandled rejection and taking the panel down with it; the field is
      // cleared either way, so a key never sits in a form somebody walks away
      // from.
    } finally {
      setSecrets((current) => ({ ...current, [accountId]: '' }));
    }
  };

  return (
    <div className="space-y-3.5">
      <div>
        <h3 className="font-display text-base font-bold text-verdell-chocolate">Providers</h3>
        <p className="font-serif italic text-xs text-verdell-chocolate/75 mt-0.5">
          Paste a key once. Verdell keeps it in a file only this machine can read, never in the
          database and never in a reply — this page can only tell you whether one is there.
        </p>
      </div>

      <div className="space-y-2">
        {providers.map((provider) => {
          const readiness = providerReadiness(provider);
          const wantsKey = provider.credential_required !== false;
          const models = asProviderModels(modelsFor(provider.id));
          const name = provider.label || provider.id;
          return (
            <div
              key={provider.id}
              data-testid={`provider-${provider.id}`}
              className="p-3.5 rounded-xl border border-verdell-chocolate/20 bg-white/40 space-y-2"
            >
              <div className="flex items-center justify-between">
                <div>
                  <span className="font-sans font-bold text-sm block">{name}</span>
                  <span className="text-[11px] text-verdell-chocolate/70">
                    {provider.family}
                    {provider.base_url ? ` · ${provider.base_url}` : ''}
                  </span>
                </div>
                <span
                  data-testid={`provider-${provider.id}-state`}
                  className={`text-[10px] font-bold uppercase ${
                    readiness.tone === 'ready'
                      ? 'text-verdell-seafoam-dark'
                      : readiness.tone === 'attention'
                      ? 'text-verdell-coral'
                      : 'text-verdell-chocolate/60'
                  }`}
                >
                  {readiness.label}
                </span>
              </div>

              {provider.auth_kind === 'subscription' ? (
                <p className="text-[11px] font-serif italic text-verdell-chocolate/70">
                  Uses a local subscription, not an API key. The label above is the connection state.
                </p>
              ) : wantsKey ? (
                <div className="flex items-center gap-2">
                  <input
                    type="password"
                    autoComplete="off"
                    aria-label={`${name} API key`}
                    placeholder={provider.credential_present ? 'Replace the key' : 'Paste API key'}
                    value={secrets[provider.id] || ''}
                    disabled={busy}
                    onChange={(event) =>
                      setSecrets((current) => ({ ...current, [provider.id]: event.target.value }))
                    }
                    className="flex-1 px-2 py-1.5 rounded-lg border border-verdell-chocolate/20 bg-white text-xs"
                  />
                  <button
                    type="button"
                    aria-label={`Save ${name} key`}
                    disabled={busy || !secrets[provider.id]}
                    onClick={() => void submit(provider.id)}
                    className="px-2 py-1.5 rounded-lg border border-verdell-chocolate bg-verdell-mustard text-[10px] font-bold disabled:opacity-50"
                  >
                    Save key
                  </button>
                </div>
              ) : (
                <p className="text-[11px] font-serif italic text-verdell-chocolate/70">
                  Runs on this machine. No API key is needed.
                </p>
              )}

              {wantsKey && provider.credential_present && (
                // Two steps on purpose. Removing a key breaks every route that
                // names this provider, and those routes then refuse rather than
                // going somewhere else — so it must not be a stray click.
                <div className="flex items-center gap-2">
                  {confirming === provider.id ? (
                    <>
                      <span className="text-[11px] font-sans text-verdell-coral">
                        Remove the key? Routes using {name} will stop until you add another.
                      </span>
                      <button
                        type="button"
                        disabled={busy}
                        aria-label={`Yes, remove the ${name} key`}
                        onClick={async () => {
                          await onClearCredential(provider.id);
                          setConfirming('');
                        }}
                        className="px-2 py-1 rounded-lg border border-verdell-coral text-[10px] font-bold"
                      >
                        Yes, remove it
                      </button>
                      <button
                        type="button"
                        aria-label={`Keep the ${name} key`}
                        onClick={() => setConfirming('')}
                        className="text-[10px] font-bold text-verdell-chocolate/60"
                      >
                        Keep it
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      disabled={busy}
                      aria-label={`Remove the ${name} key`}
                      onClick={() => setConfirming(provider.id)}
                      className="px-2 py-1 rounded-lg border border-verdell-chocolate/30 text-[10px] font-bold"
                    >
                      Remove key
                    </button>
                  )}
                </div>
              )}

              <div className="flex items-center gap-2 flex-wrap">
                <label className="flex items-center gap-1.5 text-[11px] font-sans">
                  <input
                    type="checkbox"
                    aria-label={`${name} enabled`}
                    checked={provider.enabled !== false}
                    disabled={busy}
                    onChange={(event) => void onSetEnabled(provider.id, event.target.checked)}
                  />
                  Enabled
                </label>

                {models.length > 0 ? (
                  <select
                    aria-label={`${name} default model`}
                    value={defaults[provider.id] ?? provider.default_model ?? ''}
                    disabled={busy}
                    onChange={(event) => {
                      setDefaults((c) => ({ ...c, [provider.id]: event.target.value }));
                      void onSetDefaultModel(provider.id, event.target.value);
                    }}
                    className="px-2 py-1 rounded-lg border border-verdell-chocolate/20 bg-white text-xs"
                  >
                    <option value="">No default model</option>
                    {(() => {
                      const current = defaults[provider.id] ?? provider.default_model ?? '';
                      if (!current || models.some((model) => model.id === current)) return null;
                      const unavailable =
                        provider.family === 'openai-codex' || provider.id === 'openai-codex';
                      return (
                        <option value={current} disabled>
                          {unavailable
                            ? `${current} — Not available on this account`
                            : `${current} — Not verified`}
                        </option>
                      );
                    })()}
                    {models.map((model) => (
                      <option key={model.id} value={model.id}>
                        {model.name && model.name !== model.id ? `${model.name} — ${model.id}` : model.id}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    aria-label={`${name} default model id`}
                    placeholder="Default model id"
                    value={defaults[provider.id] ?? provider.default_model ?? ''}
                    disabled={busy}
                    onChange={(event) =>
                      setDefaults((c) => ({ ...c, [provider.id]: event.target.value }))
                    }
                    onBlur={(event) => void onSetDefaultModel(provider.id, event.target.value)}
                    className="px-2 py-1 rounded-lg border border-verdell-chocolate/20 bg-white text-xs"
                  />
                )}

                {onRemoveProvider && (
                  <button
                    type="button"
                    disabled={busy}
                    aria-label={`Remove the ${name} account`}
                    onClick={() => void onRemoveProvider(provider.id)}
                    className="text-[10px] font-bold uppercase text-verdell-chocolate/60 ml-auto"
                  >
                    Remove account
                  </button>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {onAddProvider && (
        <div className="p-3.5 rounded-xl border-1.5 border-verdell-chocolate bg-verdell-cream-warm space-y-2">
          <span className="text-[10px] font-bold uppercase text-verdell-coral">Add provider</span>
          <div className="grid grid-cols-2 gap-2">
            <select
              aria-label="New provider family"
              value={family}
              onChange={(event) => setFamily(event.target.value)}
              className="px-2 py-1.5 rounded-lg border border-verdell-chocolate/20 bg-white text-xs"
            >
              {FAMILIES.map((item) => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>
            <input
              aria-label="New provider label"
              value={label}
              onChange={(event) => setLabel(event.target.value)}
              placeholder="Label"
              className="px-2 py-1.5 rounded-lg border border-verdell-chocolate/20 bg-white text-xs"
            />
            <input
              aria-label="New provider base URL"
              value={baseUrl}
              onChange={(event) => setBaseUrl(event.target.value)}
              placeholder="Base URL (if custom)"
              className="px-2 py-1.5 rounded-lg border border-verdell-chocolate/20 bg-white text-xs col-span-2"
            />
            {family !== 'ollama' && (
              <input
                type="password"
                autoComplete="off"
                aria-label="New provider API key"
                value={newSecret}
                onChange={(event) => setNewSecret(event.target.value)}
                placeholder="API key (you can add this later)"
                className="px-2 py-1.5 rounded-lg border border-verdell-chocolate/20 bg-white text-xs col-span-2"
              />
            )}
          </div>
          <button
            type="button"
            disabled={busy}
            onClick={async () => {
              try {
                await onAddProvider({ family, label, baseUrl, secret: newSecret });
              } catch {
      // Reporting belongs to the caller that owns the API client — in the
      // product that is `saveSettings`, which puts the failure in the error
      // banner. Swallowing it here stops a rejected save from surfacing as an
      // unhandled rejection and taking the panel down with it; the field is
      // cleared either way, so a key never sits in a form somebody walks away
      // from.
              } finally {
                setLabel('');
                setBaseUrl('');
                setNewSecret('');
              }
            }}
            className="px-3 py-1.5 rounded-lg border-1.5 border-verdell-chocolate bg-verdell-mustard text-xs font-bold"
          >
            Add account
          </button>
        </div>
      )}
    </div>
  );
};
