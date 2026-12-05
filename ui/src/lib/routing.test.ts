import { describe, expect, it } from 'vitest';
import { originLabel, providerReadiness, refusalMessage } from './routing';
import type { ProviderDescription, RouteRefusal } from './api';

const providers: ProviderDescription[] = [
  {
    id: 'deepseek',
    label: 'DeepSeek',
    family: 'deepseek',
    enabled: true,
    credential_required: true,
    credential_present: false,
  },
  {
    id: 'local',
    label: 'Local Ollama',
    family: 'ollama',
    enabled: true,
    credential_required: false,
    credential_present: true,
  },
];

describe('originLabel', () => {
  it('names each layer in the reader’s own terms', () => {
    expect(originLabel('agent', { agentName: 'Theo' })).toBe('Chosen for Theo');
    expect(originLabel('project_role', { projectName: 'Saltmarsh' })).toBe(
      'From Saltmarsh’s role settings'
    );
    expect(originLabel('project_default', { projectName: 'Saltmarsh' })).toBe(
      'From Saltmarsh’s default'
    );
    expect(originLabel('global_role')).toBe('From the global role setting');
    expect(originLabel('global_default')).toBe('From the global default');
    expect(originLabel('override')).toBe('Set for this run');
  });

  it('falls back to a generic name when no project or agent is known', () => {
    expect(originLabel('agent')).toBe('Chosen for this member');
    expect(originLabel('project_default')).toBe('From this project’s default');
  });

  it('says so plainly when a configured fallback answered', () => {
    expect(originLabel('global_default_fallback')).toBe("From the global default's fallback");
    expect(originLabel('agent_fallback', { agentName: 'Theo' })).toBe(
      "From Theo's fallback"
    );
  });

  it('says nothing rather than inventing a label for an origin it has never seen', () => {
    expect(originLabel('')).toBe('');
    expect(originLabel('something_new')).toBe('');
  });
});

const refusal = (over: Partial<RouteRefusal>): RouteRefusal => ({
  role: 'worker',
  category: 'no_route',
  account: '',
  needs_user: false,
  detail: '',
  ...over,
});

describe('refusalMessage', () => {
  it('asks for the key by the provider’s name', () => {
    expect(
      refusalMessage(refusal({ category: 'credential_missing', account: 'deepseek' }), providers)
    ).toBe('DeepSeek needs an API key.');
  });

  it('says a provider is switched off', () => {
    expect(
      refusalMessage(refusal({ category: 'provider_disabled', account: 'deepseek' }), providers)
    ).toBe('DeepSeek is switched off.');
  });

  it('says no model is chosen', () => {
    expect(
      refusalMessage(refusal({ category: 'model_missing', account: 'local' }), providers)
    ).toBe('Local Ollama has no model chosen.');
  });

  it('says nothing is configured, without naming a substitute', () => {
    const message = refusalMessage(refusal({ category: 'no_route' }), providers);
    expect(message).toBe('Not configured.');
    expect(message).not.toContain('Ollama');
    expect(message).not.toContain('DeepSeek');
  });

  it('never repeats a backend detail string', () => {
    expect(
      refusalMessage(
        refusal({
          category: 'provider_unknown',
          account: 'ghost',
          detail: "'worker' is routed to provider 'ghost', which is not configured",
        }),
        providers
      )
    ).toBe('That provider is no longer configured.');
  });

  it('falls back to the account id when the provider is gone from the listing', () => {
    expect(
      refusalMessage(refusal({ category: 'credential_missing', account: 'ghost' }), providers)
    ).toBe('ghost needs an API key.');
  });

  it('is empty when there is nothing to refuse', () => {
    expect(refusalMessage(undefined, providers)).toBe('');
  });

  it('names an unavailable Codex model rather than offering a substitute', () => {
    const message = refusalMessage(
      refusal({
        category: 'model_unavailable',
        account: 'openai-codex',
        detail: 'gpt-5.4-mini is not available on this Codex account.',
      }),
      [
        ...providers,
        { id: 'openai-codex', label: 'Codex', family: 'openai-codex' },
      ]
    );
    expect(message).toBe('gpt-5.4-mini is not available on this Codex account.');
    expect(message).not.toContain('DeepSeek');
    expect(message).not.toContain('Ollama');
  });
});

describe('providerReadiness', () => {
  it('distinguishes a local provider from a cloud one', () => {
    expect(providerReadiness(providers[1])).toEqual({
      ready: true,
      label: 'Local · no key needed',
      tone: 'ready',
    });
  });

  it('asks for a key before it says anything else', () => {
    expect(providerReadiness(providers[0])).toEqual({
      ready: false,
      label: 'Needs an API key',
      tone: 'attention',
    });
  });

  it('reports a connected cloud provider', () => {
    expect(providerReadiness({ ...providers[0], credential_present: true })).toEqual({
      ready: true,
      label: 'Connected',
      tone: 'ready',
    });
  });

  it('reports switched off ahead of connected', () => {
    expect(
      providerReadiness({ ...providers[0], enabled: false, credential_present: true })
    ).toEqual({ ready: false, label: 'Switched off', tone: 'off' });
  });

  it('says a build with no adapter cannot be used, whatever else is true', () => {
    expect(
      providerReadiness({
        id: 'anthropic',
        label: 'Anthropic',
        family: 'anthropic',
        enabled: true,
        credential_required: true,
        credential_present: true,
        adapter_available: false,
      })
    ).toEqual({ ready: false, label: 'Not supported by this build', tone: 'off' });
  });

  it('names a missing Anthropic SDK on Claude Code rather than calling the family unsupported', () => {
    expect(
      providerReadiness({
        id: 'claude-code',
        label: 'Claude Code',
        family: 'claude-code',
        auth_kind: 'subscription',
        credential_required: false,
        credential_present: true,
        enabled: true,
        adapter_available: false,
      })
    ).toEqual({ ready: false, label: 'Anthropic SDK is not installed', tone: 'off' });
  });

  it('reports Claude Code as authenticated when the adapter can execute', () => {
    expect(
      providerReadiness({
        id: 'claude-code',
        label: 'Claude Code',
        family: 'claude-code',
        auth_kind: 'subscription',
        credential_required: false,
        credential_present: true,
        enabled: true,
        adapter_available: true,
      })
    ).toEqual({ ready: true, label: 'Authenticated', tone: 'ready' });
  });

  it('treats an older daemon that publishes no enabled flag as enabled', () => {
    expect(providerReadiness({ id: 'local', family: 'ollama', credential_required: false })).toEqual(
      { ready: true, label: 'Local · no key needed', tone: 'ready' }
    );
  });

  it('reports a subscription provider as authenticated rather than as local', () => {
    expect(
      providerReadiness({
        id: 'openai-codex',
        label: 'Codex',
        family: 'openai-codex',
        auth_kind: 'subscription',
        credential_required: false,
        credential_present: true,
        enabled: true,
      })
    ).toEqual({ ready: true, label: 'Authenticated', tone: 'ready' });
  });

  it('asks for sign-in when a subscription is not authenticated', () => {
    expect(
      providerReadiness({
        id: 'claude-code',
        label: 'Claude Code',
        family: 'claude-code',
        auth_kind: 'subscription',
        credential_required: false,
        credential_present: false,
        enabled: true,
      })
    ).toEqual({ ready: false, label: 'Sign-in required', tone: 'attention' });
  });

  it('says a local runtime is unreachable rather than ready', () => {
    expect(
      providerReadiness({
        id: 'ollama',
        label: 'Ollama',
        family: 'ollama',
        credential_required: false,
        reachable: false,
        enabled: true,
      })
    ).toEqual({ ready: false, label: 'Unreachable', tone: 'attention' });
  });
});
