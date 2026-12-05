import { describe, expect, it, vi, beforeEach } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { ModelsPanel } from './ModelsPanel';
import type { ConfiguredRoute, EffectiveRoute } from '../../lib/api';

/**
 * Choosing an Executive Brain is choosing a backend AND a model.
 *
 * The control offered three backends and no model, so "Verdell Executive =
 * Codex" meant Codex with whatever model the CLI happened to default to. One
 * Codex installation has Astra, Luna and Sol in it; picking the runtime does
 * not pick the mind.
 */

const codexStatus = {
  installed: true,
  authenticated: true,
  subscription: 'ChatGPT',
  ready: true,
  reason: '',
  models: ['gpt-6-astra', 'gpt-5.6-luna', 'gpt-5.6-sol'],
};

const effective = (backend: string, model: string): EffectiveRoute =>
  ({
    role: 'planning',
    considered: [],
    resolved: { account: '', model, origin: 'global_role', fallback: '', backend },
  }) as unknown as EffectiveRoute;

const planningRoute = (model: string): ConfiguredRoute =>
  ({
    scope: 'global',
    scope_id: '',
    role: 'planning',
    account: '',
    model,
    fallback: '',
    backend: 'codex',
  }) as unknown as ConfiguredRoute;

function panel(props: Partial<React.ComponentProps<typeof ModelsPanel>> = {}) {
  return render(
    <ModelsPanel
      providers={[]}
      routes={[]}
      effective={{ planning: effective('codex', 'gpt-6-astra') }}
      onSetRoute={vi.fn()}
      onClearRoute={vi.fn()}
      modelsFor={() => []}
      executiveBackend="codex"
      codexStatus={codexStatus}
      {...props}
    />
  );
}

beforeEach(cleanup);

describe('the Executive Brain', () => {
  it('offers the models the Codex runtime actually reports', () => {
    panel();
    const chooser = screen.getByLabelText('Executive model');
    for (const model of codexStatus.models) {
      expect(within(chooser).getByRole('option', { name: model })).toBeTruthy();
    }
  });

  it('writes the chosen model onto the planning route, with the backend', () => {
    const onSetRoute = vi.fn();
    panel({ onSetRoute });

    fireEvent.change(screen.getByLabelText('Executive model'), {
      target: { value: 'gpt-6-astra' },
    });

    expect(onSetRoute).toHaveBeenCalledWith(
      'global',
      '',
      'planning',
      expect.objectContaining({ backend: 'codex', model: 'gpt-6-astra' })
    );
  });

  it('shows the model the planning route already names', () => {
    panel({ routes: [planningRoute('gpt-5.6-sol')] });
    expect((screen.getByLabelText('Executive model') as HTMLSelectElement).value).toBe(
      'gpt-5.6-sol'
    );
  });

  it('invents no model list for Claude Code', () => {
    /* The Claude CLI publishes no machine-readable model list, so the field is
       one a person types an alias into rather than a menu of guesses. */
    panel({ executiveBackend: 'claude-code', effective: { planning: effective('claude-code', '') } });
    const control = screen.getByLabelText('Executive model');
    expect(control.tagName).toBe('INPUT');
  });

  it('offers no CLI model control when the executive is a provider', () => {
    panel({ executiveBackend: 'provider', effective: { planning: effective('provider', 'x') } });
    expect(screen.queryByLabelText('Executive model')).toBeNull();
  });

  it('says which model will actually do the executive work', () => {
    panel({ routes: [planningRoute('gpt-6-astra')] });
    expect(screen.getByTestId('executive-effective').textContent).toMatch(/gpt-6-astra/);
  });
});
