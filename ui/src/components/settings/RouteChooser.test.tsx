import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { RouteChooser } from './RouteChooser';
import type { EffectiveRoute, ProviderDescription } from '../../lib/api';

/** No jest-dom in this project, so the DOM is read directly. */
const text = (element: HTMLElement) => element.textContent || '';
const checked = (name: string) =>
  (screen.getByRole('radio', { name }) as HTMLInputElement).checked;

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
  {
    id: 'openai',
    label: 'OpenAI',
    family: 'openai',
    enabled: true,
    credential_required: true,
    credential_present: false,
  },
];

const effective = (over: Partial<EffectiveRoute> = {}): EffectiveRoute => ({
  role: 'worker',
  considered: [],
  resolved: { account: 'local', model: 'qwen3.8:27b', origin: 'global_default', fallback: '' },
  ...over,
});

function setup(props: Partial<React.ComponentProps<typeof RouteChooser>> = {}) {
  const onChoose = vi.fn();
  const onInherit = vi.fn();
  render(
    <RouteChooser
      label="Verdell Model"
      providers={providers}
      configured={null}
      effective={effective()}
      onChoose={onChoose}
      onInherit={onInherit}
      modelsFor={() => []}
      {...props}
    />
  );
  return { onChoose, onInherit };
}

describe('RouteChooser', () => {
  it('shows the effective model and where it came from', () => {
    setup();
    const readout = text(screen.getByTestId('verdell-model-effective'));
    expect(readout).toContain('Local Ollama · qwen3.8:27b');
    expect(readout).toContain('From the global default');
  });

  it('names the member a route was chosen for', () => {
    setup({
      agentName: 'Theo',
      effective: effective({
        resolved: { account: 'deepseek', model: 'deepseek-chat', origin: 'agent', fallback: '' },
      }),
    });
    expect(text(screen.getByTestId('verdell-model-effective'))).toContain('Chosen for Theo');
  });

  it('shows an actionable line instead of a model when the route refuses', () => {
    setup({
      effective: effective({
        resolved: null,
        refusal: {
          role: 'worker',
          category: 'credential_missing',
          account: 'openai',
          needs_user: true,
          detail: 'internal detail that must not be shown',
        },
      }),
    });
    const readout = text(screen.getByTestId('verdell-model-effective'));
    expect(readout).toContain('OpenAI needs an API key.');
    expect(readout).not.toContain('internal detail');
  });

  it('says Not configured, and offers no substitute, when nothing is set', () => {
    setup({
      effective: effective({
        resolved: null,
        refusal: {
          role: 'reviewer',
          category: 'no_route',
          account: '',
          needs_user: false,
          detail: '',
        },
      }),
    });
    const readout = text(screen.getByTestId('verdell-model-effective'));
    expect(readout).toContain('Not configured.');
    expect(readout).not.toContain('Ollama');
  });

  it('offers inheritance only where there is something above to inherit from', () => {
    setup();
    expect(screen.queryByRole('radio', { name: /inherit/i })).toBeNull();
  });

  it('starts on the mode that is actually in force', () => {
    setup({ inheritLabel: 'Inherit the global default' });
    expect(checked('Inherit the global default')).toBe(true);
    expect(checked('Choose a model')).toBe(false);
  });

  it('starts on the explicit mode when a route is written at this level', () => {
    setup({
      inheritLabel: 'Inherit the global default',
      configured: { account: 'deepseek', model: 'deepseek-chat' },
    });
    expect(checked('Choose a model')).toBe(true);
    expect((screen.getByLabelText('Verdell Model provider') as HTMLSelectElement).value).toBe(
      'deepseek'
    );
  });

  it('reports a choice to its caller', () => {
    const { onChoose } = setup();
    fireEvent.change(screen.getByLabelText('Verdell Model provider'), {
      target: { value: 'deepseek' },
    });
    fireEvent.change(screen.getByLabelText('Verdell Model model id'), {
      target: { value: 'deepseek-chat' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save verdell model' }));
    expect(onChoose).toHaveBeenCalledWith({
      account: 'deepseek',
      model: 'deepseek-chat',
      fallback: '',
      fallbackModel: '',
      backend: 'provider',
    });
  });

  it('asks the caller to clear the route when inheritance is picked', () => {
    const { onInherit, onChoose } = setup({
      inheritLabel: 'Inherit the global default',
      configured: { account: 'deepseek', model: 'deepseek-chat' },
    });
    fireEvent.click(screen.getByRole('radio', { name: 'Inherit the global default' }));
    expect(onInherit).toHaveBeenCalledTimes(1);
    expect(onChoose).not.toHaveBeenCalled();
  });

  it('offers published models as a list and never invents one', () => {
    setup({ modelsFor: (id) => (id === 'deepseek' ? ['deepseek-chat', 'deepseek-reasoner'] : []) });
    fireEvent.change(screen.getByLabelText('Verdell Model provider'), {
      target: { value: 'deepseek' },
    });
    const select = screen.getByLabelText('Verdell Model model');
    expect(select).toBeInstanceOf(HTMLSelectElement);
    expect(screen.getByRole('option', { name: 'deepseek-reasoner' })).toBeTruthy();
  });

  it('offers a plain field when the provider publishes nothing', () => {
    setup({ modelsFor: () => [] });
    fireEvent.change(screen.getByLabelText('Verdell Model provider'), {
      target: { value: 'local' },
    });
    expect(screen.getByLabelText('Verdell Model model id')).toBeInstanceOf(HTMLInputElement);
  });

  it('marks a cloud provider that needs a key, and a local one that does not', () => {
    setup();
    expect(
      screen.getByRole('option', { name: 'OpenAI — Needs an API key' })
    ).toBeTruthy();
    expect(
      screen.getByRole('option', { name: 'Local Ollama — Local · no key needed' })
    ).toBeTruthy();
  });

  it('warns before saving when the chosen provider cannot serve', () => {
    setup();
    fireEvent.change(screen.getByLabelText('Verdell Model provider'), {
      target: { value: 'openai' },
    });
    expect(text(screen.getByTestId('verdell-model-warning'))).toBe('OpenAI — Needs an API key');
  });

  it('hides fallback where the level cannot hold one, and says why', () => {
    setup({ allowFallback: false, fallbackNote: 'A fallback is set for the project.' });
    expect(screen.queryByLabelText('Verdell Model fallback provider')).toBeNull();
    expect(screen.getByText('A fallback is set for the project.')).toBeTruthy();
  });

  it('offers fallback under Advanced where the level supports it', () => {
    const { onChoose } = setup({ allowFallback: true });
    fireEvent.change(screen.getByLabelText('Verdell Model provider'), {
      target: { value: 'deepseek' },
    });
    fireEvent.change(screen.getByLabelText('Verdell Model fallback provider'), {
      target: { value: 'local' },
    });
    fireEvent.change(screen.getByLabelText('Verdell Model fallback model id'), {
      target: { value: 'qwen3.8:27b' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save verdell model' }));
    expect(onChoose).toHaveBeenCalledWith({
      account: 'deepseek',
      model: '',
      fallback: 'local',
      fallbackModel: 'qwen3.8:27b',
      backend: 'provider',
    });
  });

  it('will not save without a provider', () => {
    setup();
    expect(
      (screen.getByRole('button', { name: 'Save verdell model' }) as HTMLButtonElement).disabled
    ).toBe(true);
  });
});
