/**
 * The words for "what model is this using, and why".
 *
 * Kept out of the components on purpose. These sentences are the whole answer
 * to the inheritance question, and they should be arguable without a DOM.
 *
 * Two rules run through all of it. A refusal never names a substitute, because
 * there is no silent fallback and suggesting one would imply there is. And a
 * backend detail string is never shown: it is written for an operator reading a
 * log, and a person in Settings needs the one sentence that says what to do.
 */
import type { ProviderDescription, RouteRefusal } from './api';

export interface OriginNames {
  projectName?: string;
  agentName?: string;
}

const CURLY = '’';

/** Where a resolved route came from, said the way a person would say it. */
export function originLabel(origin: string, names: OriginNames = {}): string {
  const base = origin.endsWith('_fallback') ? origin.slice(0, -'_fallback'.length) : origin;
  const fromFallback = base !== origin;
  const project = names.projectName ? `${names.projectName}${CURLY}s` : `this project${CURLY}s`;
  const agent = names.agentName || 'this member';

  const plain: Record<string, string> = {
    override: 'Set for this run',
    agent: `Chosen for ${agent}`,
    project_role: `From ${project} role settings`,
    project_default: `From ${project} default`,
    global_role: 'From the global role setting',
    global_default: 'From the global default',
  };
  const owner: Record<string, string> = {
    override: "From this run's fallback",
    agent: `From ${agent}'s fallback`,
    project_role: `From ${project} role fallback`,
    project_default: `From ${project} fallback`,
    global_role: "From the global role setting's fallback",
    global_default: "From the global default's fallback",
  };

  const table = fromFallback ? owner : plain;
  // An origin this build has never seen says nothing rather than guessing. A
  // wrong explanation of where a model came from is worse than no explanation.
  return table[base] ?? '';
}

function labelOf(accountId: string, providers: ProviderDescription[]): string {
  const found = providers.find((provider) => provider.id === accountId);
  return found?.label || accountId;
}

/** One sentence saying what is wrong and, where there is one, what to do. */
export function refusalMessage(
  refusal: RouteRefusal | undefined,
  providers: ProviderDescription[]
): string {
  if (!refusal) return '';
  const name = labelOf(refusal.account, providers);
  switch (refusal.category) {
    case 'credential_missing':
      return `${name} needs an API key.`;
    case 'provider_disabled':
      return `${name} is switched off.`;
    case 'model_missing':
      return `${name} has no model chosen.`;
    case 'model_unavailable':
      return refusal.detail || `${name} cannot use that model.`;
    case 'provider_unknown':
      return 'That provider is no longer configured.';
    default:
      // Deliberately bare. Naming a provider that happens to be reachable would
      // read as an offer, and nothing is going to answer this route until a
      // person chooses something.
      return 'Not configured.';
  }
}

export type ReadinessTone = 'ready' | 'attention' | 'off';

export interface Readiness {
  ready: boolean;
  label: string;
  tone: ReadinessTone;
}

/**
 * Whether this provider can serve, and the shortest true thing to say about it.
 *
 * Checked in the order a person would need to fix them: a build with no adapter
 * cannot be made to work here at all, a switched-off provider is a deliberate
 * state, and only then is a missing key worth asking for.
 */
export function providerReadiness(provider: ProviderDescription): Readiness {
  if (provider.adapter_available === false) {
    // A missing optional SDK is an execution blocker, not a missing family.
    // Claude Code in particular is in the catalog; it just cannot run yet.
    if (provider.family === 'claude-code' || provider.id === 'claude-code') {
      return { ready: false, label: 'Anthropic SDK is not installed', tone: 'off' };
    }
    return { ready: false, label: 'Not supported by this build', tone: 'off' };
  }
  if (provider.enabled === false) {
    return { ready: false, label: 'Switched off', tone: 'off' };
  }
  if (provider.auth_kind === 'subscription') {
    if (provider.credential_present) {
      return { ready: true, label: 'Authenticated', tone: 'ready' };
    }
    return { ready: false, label: 'Sign-in required', tone: 'attention' };
  }
  if (provider.credential_required === false) {
    if (provider.reachable === false) {
      return { ready: false, label: 'Unreachable', tone: 'attention' };
    }
    return { ready: true, label: 'Local · no key needed', tone: 'ready' };
  }
  if (!provider.credential_present) {
    return { ready: false, label: 'Needs an API key', tone: 'attention' };
  }
  return { ready: true, label: 'Connected', tone: 'ready' };
}

