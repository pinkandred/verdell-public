import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ModelsPanel } from './ModelsPanel';
import type { ConfiguredRoute, EffectiveRoute, ProviderDescription } from '../../lib/api';

const providers: ProviderDescription[] = [
  {
    id: 'deepseek',
    label: 'DeepSeek',
    family: 'deepseek',
    enabled: true,
    credential_required: true,
    credential_present: true,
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

const resolved = (account: string, model: string, origin: string): EffectiveRoute => ({
  role: 'worker',
  considered: [],
  resolved: { account, model, origin, fallback: '' },
});

const refused = (category: string, account = ''): EffectiveRoute => ({
  role: 'reviewer',
  considered: [],
  resolved: null,
  refusal: { role: 'reviewer', category, account, needs_user: true, detail: 'internal' },
});

const route = (over: Partial<ConfiguredRoute>): ConfiguredRoute => ({
  scope: 'global',
  scope_id: '',
  role: '',
  account: 'local',
  model: 'qwen3.8:27b',
  origin: '',
  fallback: '',
  ...over,
});

const text = (element: HTMLElement) => element.textContent || '';

/** Every RouteChooser is a named region, which is how sibling controls with the
 *  same label — five "Inherit the global default" radios — stay distinguishable. */
const section = (name: string) => screen.getByRole('region', { name });

function setup(over: Partial<React.ComponentProps<typeof ModelsPanel>> = {}) {
  const onSetRoute = vi.fn().mockResolvedValue(undefined);
  const onClearRoute = vi.fn().mockResolvedValue(undefined);
  render(
    <ModelsPanel
      providers={providers}
      routes={[]}
      effective={{
        conversation: resolved('deepseek', 'deepseek-chat', 'global_role'),
        worker: resolved('local', 'qwen3.8:27b', 'global_default'),
      }}
      onSetRoute={onSetRoute}
      onClearRoute={onClearRoute}
      modelsFor={() => []}
      {...over}
    />
  );
  return { onSetRoute, onClearRoute };
}

describe('ModelsPanel', () => {
  it('lets the user choose Claude Code as the executive brain', () => {
    const onSetExecutiveBackend = vi.fn();
    setup({
      executiveBackend: 'provider',
      onSetExecutiveBackend,
      claudeStatus: {
        installed: true,
        authenticated: true,
        subscription: 'Claude Pro',
        ready: true,
        reason: '',
      },
    });
    expect(screen.getByRole('radiogroup', { name: 'Executive Brain' })).toBeTruthy();
    fireEvent.click(screen.getByRole('radio', { name: 'Claude Code' }));
    expect(onSetExecutiveBackend).toHaveBeenCalledWith('claude-code');
  });

  it('lets the user choose Codex as the executive brain', () => {
    const onSetExecutiveBackend = vi.fn();
    setup({
      executiveBackend: 'provider',
      onSetExecutiveBackend,
      codexStatus: {
        installed: true,
        authenticated: true,
        subscription: 'ChatGPT',
        ready: true,
        reason: '',
        models: ['gpt-5.6-luna', 'gpt-5.6-sol'],
      },
    });
    fireEvent.click(screen.getByRole('radio', { name: 'Codex' }));
    expect(onSetExecutiveBackend).toHaveBeenCalledWith('codex');
  });

  it('lets the user choose the existing provider as the executive brain', () => {
    const onSetExecutiveBackend = vi.fn();
    setup({ executiveBackend: 'claude-code', onSetExecutiveBackend });
    fireEvent.click(screen.getByRole('radio', { name: 'Provider' }));
    expect(onSetExecutiveBackend).toHaveBeenCalledWith('provider');
  });

  it('lists only the Codex models this account can use', () => {
    setup({
      executiveBackend: 'codex',
      codexStatus: {
        installed: true,
        authenticated: true,
        subscription: 'ChatGPT',
        ready: true,
        reason: '',
        models: ['gpt-5.6-luna', 'gpt-5.6-sol'],
        discovery: 'codex_cli_cache',
      },
    });
    const group = screen.getByRole('region', { name: 'Verdell Executive' });
    expect(text(group)).toContain('Available models: gpt-5.6-luna, gpt-5.6-sol');
    expect(text(group)).not.toContain('gpt-5.4-mini');
    const control = screen.getByLabelText('Executive model') as HTMLSelectElement;
    const enabled = [...control.querySelectorAll('option:not([disabled])')].map(
      (option) => (option as HTMLOptionElement).value
    );
    expect(enabled).toContain('gpt-5.6-luna');
    expect(enabled).not.toContain('gpt-5.4-mini');
  });

  it('shows Claude Code and Codex status without secrets', () => {
    setup({
      executiveBackend: 'claude-code',
      claudeStatus: {
        installed: true,
        authenticated: true,
        subscription: 'Claude Pro',
        ready: true,
        reason: '',
      },
      codexStatus: {
        installed: true,
        authenticated: true,
        subscription: 'ChatGPT',
        ready: true,
        reason: '',
        models: ['gpt-5.6-luna'],
      },
    });
    const group = screen.getByRole('region', { name: 'Verdell Executive' });
    expect(text(group)).toContain('Ready');
    expect(text(group)).toContain('Claude Pro');
    expect(text(group)).toContain('ChatGPT');
    expect(text(group)).not.toContain('sk-');
    expect(text(group)).not.toContain('token');
  });

  it('explains when Claude Code is unavailable rather than falling back', () => {
    setup({
      executiveBackend: 'claude-code',
      claudeStatus: {
        installed: false,
        authenticated: false,
        subscription: '',
        ready: false,
        reason: 'Claude Code is not installed.',
      },
    });
    expect(text(screen.getByRole('region', { name: 'Verdell Executive' }))).toContain(
      'Claude Code is not installed.'
    );
  });

  it('names a missing SDK as the Claude Code blocker', () => {
    setup({
      executiveBackend: 'claude-code',
      claudeStatus: {
        installed: true,
        authenticated: true,
        subscription: 'Claude',
        ready: false,
        reason: 'the anthropic SDK is not installed',
      },
    });
    const group = screen.getByRole('region', { name: 'Verdell Executive' });
    expect(text(group)).toContain('the anthropic SDK is not installed');
    expect(text(group)).not.toContain('Not supported by this build');
  });

  it('reflects the persisted executive brain after reload', () => {
    setup({ executiveBackend: 'claude-code' });
    expect((screen.getByRole('radio', { name: 'Claude Code' }) as HTMLInputElement).checked).toBe(
      true
    );
    expect((screen.getByRole('radio', { name: 'Provider' }) as HTMLInputElement).checked).toBe(
      false
    );
  });

  it('does not touch provider routing when the executive brain changes', () => {
    const onSetExecutiveBackend = vi.fn();
    const { onSetRoute, onClearRoute } = setup({ onSetExecutiveBackend });
    fireEvent.click(screen.getByRole('radio', { name: 'Claude Code' }));
    expect(onSetExecutiveBackend).toHaveBeenCalledTimes(1);
    expect(onSetRoute).not.toHaveBeenCalled();
    expect(onClearRoute).not.toHaveBeenCalled();
  });

  it('lets the user choose the model Verdell itself uses', () => {
    const { onSetRoute } = setup();
    fireEvent.change(screen.getByLabelText('Verdell Model provider'), {
      target: { value: 'deepseek' },
    });
    fireEvent.change(screen.getByLabelText('Verdell Model model id'), {
      target: { value: 'deepseek-chat' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save verdell model' }));
    expect(onSetRoute).toHaveBeenCalledTimes(1);
    expect(onSetRoute).toHaveBeenCalledWith('global', '', 'conversation', {
      account: 'deepseek',
      model: 'deepseek-chat',
      fallback_account: '',
      fallback_model: '',
      backend: 'provider',
    });
  });

  it('shows Verdell’s model and the global default as two separate settings', () => {
    setup();
    expect(text(screen.getByTestId('verdell-model-effective'))).toContain('DeepSeek');
    expect(text(screen.getByTestId('global-default-effective'))).toContain('Local Ollama');
  });

  it('does not touch any other role when the Verdell model is set', () => {
    const { onSetRoute, onClearRoute } = setup();
    fireEvent.change(screen.getByLabelText('Verdell Model provider'), {
      target: { value: 'local' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save verdell model' }));
    expect(onSetRoute.mock.calls.map((call) => call[2])).toEqual(['conversation']);
    expect(onClearRoute).not.toHaveBeenCalled();
  });

  it('lets the user set the global default', () => {
    const { onSetRoute } = setup();
    fireEvent.change(screen.getByLabelText('Global default provider'), {
      target: { value: 'local' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save global default' }));
    expect(onSetRoute).toHaveBeenCalledWith('global', '', '', {
      account: 'local',
      model: '',
      fallback_account: '',
      fallback_model: '',
      backend: 'provider',
    });
  });

  it('offers no project settings when no project is open', () => {
    setup();
    expect(screen.queryByText(/This project/)).toBeNull();
  });

  it('shows a project inheriting the global default', () => {
    setup({
      project: { id: 'prj_1', name: 'Saltmarsh' },
      projectEffective: { worker: resolved('local', 'qwen3.8:27b', 'global_default') },
    });
    const readout = text(screen.getByTestId('this-project-saltmarsh-effective'));
    expect(readout).toContain('Local Ollama · qwen3.8:27b');
    expect(readout).toContain('From the global default');
    const project = section('This project — Saltmarsh');
    expect(
      (within(project).getByRole('radio', {
        name: 'Inherit the global default',
      }) as HTMLInputElement).checked
    ).toBe(true);
  });

  it('lets a project override the global default, and says the override is the source', () => {
    const { onSetRoute } = setup({
      project: { id: 'prj_1', name: 'Saltmarsh' },
      routes: [route({ scope: 'project', scope_id: 'prj_1', account: 'deepseek' })],
      projectEffective: { worker: resolved('deepseek', 'deepseek-chat', 'project_default') },
    });
    expect(text(screen.getByTestId('this-project-saltmarsh-effective'))).toContain(
      'From Saltmarsh’s default'
    );
    fireEvent.click(screen.getByRole('button', { name: 'Save this project — saltmarsh' }));
    expect(onSetRoute).toHaveBeenCalledWith('project', 'prj_1', '', {
      account: 'deepseek',
      model: 'qwen3.8:27b',
      fallback_account: '',
      fallback_model: '',
      backend: 'provider',
    });
  });

  it('returns a project to inheritance by clearing its route', () => {
    const { onClearRoute } = setup({
      project: { id: 'prj_1', name: 'Saltmarsh' },
      routes: [route({ scope: 'project', scope_id: 'prj_1', account: 'deepseek' })],
      projectEffective: { worker: resolved('deepseek', 'deepseek-chat', 'project_default') },
    });
    fireEvent.click(
      within(section('This project — Saltmarsh')).getByRole('radio', {
        name: 'Inherit the global default',
      })
    );
    expect(onClearRoute).toHaveBeenCalledWith('project', 'prj_1', '');
  });

  it('keeps the orchestration roles behind a closed disclosure', () => {
    setup();
    const advanced = screen.getByText(/Advanced — how work is planned/).closest('details');
    expect(advanced).toBeTruthy();
    expect((advanced as HTMLDetailsElement).open).toBe(false);
  });

  it('overrides a single orchestration role without touching the others', () => {
    const { onSetRoute } = setup({
      effective: {
        conversation: resolved('deepseek', 'deepseek-chat', 'global_role'),
        worker: resolved('local', 'qwen3.8:27b', 'global_default'),
        reviewer: resolved('local', 'qwen3.8:27b', 'global_default'),
      },
    });
    // A role that inherits shows no controls until inheritance is turned off.
    // That is the point: the form cannot be half-filled and silently saved.
    const reviewer = section('Reviewing the work');
    expect(within(reviewer).queryByLabelText('Reviewing the work provider')).toBeNull();
    fireEvent.click(within(reviewer).getByRole('radio', { name: 'Choose a model' }));
    fireEvent.change(within(reviewer).getByLabelText('Reviewing the work provider'), {
      target: { value: 'deepseek' },
    });
    fireEvent.click(within(reviewer).getByRole('button', { name: 'Save reviewing the work' }));
    expect(onSetRoute.mock.calls).toEqual([
      [
        'global',
        '',
        'reviewer',
        { account: 'deepseek', model: '', fallback_account: '', fallback_model: '' , backend: 'provider' },
      ],
    ]);
  });

  it('shows where each role’s effective route came from', () => {
    setup({
      effective: {
        conversation: resolved('deepseek', 'deepseek-chat', 'global_role'),
        worker: resolved('local', 'qwen3.8:27b', 'global_default'),
        planning: resolved('deepseek', 'deepseek-chat', 'global_role'),
      },
    });
    expect(text(screen.getByTestId('planning-effective'))).toContain(
      'From the global role setting'
    );
  });

  it('shows Not configured for a role with no route, and offers no substitute', () => {
    setup({
      effective: {
        conversation: resolved('deepseek', 'deepseek-chat', 'global_role'),
        worker: resolved('local', 'qwen3.8:27b', 'global_default'),
        deliverable_review: refused('no_route'),
      },
    });
    const readout = text(screen.getByTestId('checking-what-was-delivered-effective'));
    expect(readout).toContain('Not configured.');
    expect(readout).not.toContain('Ollama');
    expect(readout).not.toContain('DeepSeek');
  });

  it('says a provider needs a key rather than routing around it', () => {
    setup({
      effective: {
        conversation: refused('credential_missing', 'deepseek'),
        worker: resolved('local', 'qwen3.8:27b', 'global_default'),
      },
    });
    const readout = text(screen.getByTestId('verdell-model-effective'));
    expect(readout).toContain('DeepSeek needs an API key.');
    expect(readout).not.toContain('Local Ollama');
  });

  it('offers an explicit fallback, and never sets one on its own', () => {
    const { onSetRoute } = setup();
    const section = screen.getByLabelText('Verdell Model provider').closest('section');
    fireEvent.change(screen.getByLabelText('Verdell Model provider'), {
      target: { value: 'deepseek' },
    });
    fireEvent.change(screen.getByLabelText('Verdell Model fallback provider'), {
      target: { value: 'local' },
    });
    fireEvent.click(
      within(section as HTMLElement).getByRole('button', { name: 'Save verdell model' })
    );
    expect(onSetRoute).toHaveBeenCalledWith('global', '', 'conversation', {
      account: 'deepseek',
      model: '',
      fallback_account: 'local',
      fallback_model: '',
      backend: 'provider',
    });
  });
});
