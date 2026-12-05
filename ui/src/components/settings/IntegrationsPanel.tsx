/**
 * Credentials for the things Verdell connects to that are not model providers.
 *
 * The same discipline as `ProviderList`, for the same reason: this is the other
 * place a secret is typed, and a second set of rules would be a second thing to
 * get wrong. Masked, transient, never read back, never in browser storage, two
 * steps to clear.
 *
 * An integration that cannot work is shown saying so rather than hidden. A
 * missing Midjourney and an unimplemented Midjourney look identical to a person
 * who cannot find it.
 */
import React, { useState } from 'react';
import type { IntegrationDescription } from '../../lib/api';

export interface IntegrationsPanelProps {
  integrations: IntegrationDescription[];
  busy?: boolean;
  onPutCredential: (id: string, secret: string) => Promise<void> | void;
  onClearCredential: (id: string) => Promise<void> | void;
}

const STATE_LABEL: Record<IntegrationDescription['state'], string> = {
  connected: 'Connected',
  needs_credential: 'Needs a token',
  unavailable: 'Unavailable',
  optional: 'Optional',
};

export const IntegrationsPanel: React.FC<IntegrationsPanelProps> = ({
  integrations,
  busy = false,
  onPutCredential,
  onClearCredential,
}) => {
  // Between a keystroke and a submit, and nowhere else.
  const [secrets, setSecrets] = useState<Record<string, string>>({});
  const [confirming, setConfirming] = useState('');

  const submit = async (id: string) => {
    const secret = secrets[id];
    if (!secret) return;
    try {
      await onPutCredential(id, secret);
    } catch {
      // Reporting belongs to the caller that owns the API client — in the
      // product that is `saveSettings`, which puts the failure in the error
      // banner. Swallowing it here stops a rejected save from surfacing as an
      // unhandled rejection and taking the panel down with it; the field is
      // cleared either way, so a token never sits in a form somebody walks away
      // from.
    } finally {
      setSecrets((current) => ({ ...current, [id]: '' }));
    }
  };

  return (
    <div className="space-y-3.5">
      <div>
        <h3 className="font-display text-base font-bold text-verdell-chocolate">Integrations</h3>
        <p className="font-serif italic text-xs text-verdell-chocolate/75 mt-0.5">
          Keys for runtime capabilities beyond model providers. A token is kept the same way a
          provider key is, and is never shown again.
        </p>
      </div>

      <div className="space-y-2">
        {integrations.map((integration) => (
          <div
            key={integration.id}
            data-testid={`integration-${integration.id}`}
            className="p-3.5 rounded-xl border border-verdell-chocolate/20 bg-white/40 space-y-2"
          >
            <div className="flex items-start justify-between gap-3">
              <div>
                <span className="font-sans font-bold text-sm block">{integration.label}</span>
                <span className="font-serif italic text-[11px] text-verdell-chocolate/75">
                  {integration.description}
                </span>
              </div>
              <span
                data-testid={`integration-${integration.id}-state`}
                className={`text-[10px] font-bold uppercase whitespace-nowrap ${
                  integration.state === 'connected'
                    ? 'text-verdell-seafoam-dark'
                    : integration.state === 'needs_credential'
                    ? 'text-verdell-coral'
                    : 'text-verdell-chocolate/60'
                }`}
              >
                {STATE_LABEL[integration.state]}
              </span>
            </div>

            {integration.reason && (
              <p className="text-[11px] font-serif text-verdell-chocolate/70">
                {integration.reason}
              </p>
            )}

            {integration.credential_required && (
              <>
                <div className="flex items-center gap-2">
                  <input
                    type="password"
                    autoComplete="off"
                    aria-label={`${integration.label} access token`}
                    placeholder={
                      integration.credential_present ? 'Replace the token' : 'Paste access token'
                    }
                    value={secrets[integration.id] || ''}
                    disabled={busy}
                    onChange={(event) =>
                      setSecrets((current) => ({
                        ...current,
                        [integration.id]: event.target.value,
                      }))
                    }
                    className="flex-1 px-2 py-1.5 rounded-lg border border-verdell-chocolate/20 bg-white text-xs"
                  />
                  <button
                    type="button"
                    aria-label={`Save ${integration.label} token`}
                    disabled={busy || !secrets[integration.id]}
                    onClick={() => void submit(integration.id)}
                    className="px-2 py-1.5 rounded-lg border border-verdell-chocolate bg-verdell-mustard text-[10px] font-bold disabled:opacity-50"
                  >
                    Save token
                  </button>
                </div>

                {integration.credential_present &&
                  (confirming === integration.id ? (
                    <div className="flex items-center gap-2">
                      <span className="text-[11px] font-sans text-verdell-coral">
                        Remove the token? {integration.label} search will stop.
                      </span>
                      <button
                        type="button"
                        aria-label={`Yes, remove the ${integration.label} token`}
                        disabled={busy}
                        onClick={async () => {
                          await onClearCredential(integration.id);
                          setConfirming('');
                        }}
                        className="px-2 py-1 rounded-lg border border-verdell-coral text-[10px] font-bold"
                      >
                        Yes, remove it
                      </button>
                      <button
                        type="button"
                        aria-label={`Keep the ${integration.label} token`}
                        onClick={() => setConfirming('')}
                        className="text-[10px] font-bold text-verdell-chocolate/60"
                      >
                        Keep it
                      </button>
                    </div>
                  ) : (
                    <button
                      type="button"
                      aria-label={`Remove the ${integration.label} token`}
                      disabled={busy}
                      onClick={() => setConfirming(integration.id)}
                      className="px-2 py-1 rounded-lg border border-verdell-chocolate/30 text-[10px] font-bold"
                    >
                      Remove token
                    </button>
                  ))}
              </>
            )}
          </div>
        ))}
      </div>
    </div>
  );
};
