import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { MemberModel } from './MemberModel';
import type { EffectiveRoute, ProviderDescription } from '../../lib/api';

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

const text = (element: HTMLElement) => element.textContent || '';

function setup(over: Partial<React.ComponentProps<typeof MemberModel>> = {}) {
  const onChoose = vi.fn().mockResolvedValue(undefined);
  const view = render(
    <MemberModel
      member={{ id: 'agt_theo', name: 'Theo' }}
      providers={providers}
      configured={null}
      effective={resolved('local', 'qwen3.8:27b', 'project_default')}
      projectName="Saltmarsh"
      onChoose={onChoose}
      modelsFor={() => []}
      {...over}
    />
  );
  return { onChoose, view };
}

describe('MemberModel', () => {
  it('shows the member inheriting, and where the inherited model comes from', () => {
    setup();
    const readout = text(screen.getByTestId('theo-s-model-effective'));
    expect(readout).toContain('Local Ollama · qwen3.8:27b');
    expect(readout).toContain('From Saltmarsh’s default');
    expect(
      (screen.getByRole('radio', { name: "Inherit Saltmarsh's model" }) as HTMLInputElement)
        .checked
    ).toBe(true);
  });

  it('shows a member that has been given a model of its own', () => {
    setup({
      configured: { account: 'deepseek', model: 'deepseek-chat' },
      effective: resolved('deepseek', 'deepseek-chat', 'agent'),
    });
    expect(text(screen.getByTestId('theo-s-model-effective'))).toContain('Chosen for Theo');
  });

  it('lets the member be given an explicit provider and model', () => {
    const { onChoose } = setup();
    fireEvent.click(screen.getByRole('radio', { name: 'Choose a model' }));
    fireEvent.change(screen.getByLabelText("Theo's model provider"), {
      target: { value: 'deepseek' },
    });
    fireEvent.change(screen.getByLabelText("Theo's model model id"), {
      target: { value: 'deepseek-chat' },
    });
    fireEvent.click(screen.getByRole('button', { name: "Save theo's model" }));
    expect(onChoose).toHaveBeenCalledWith('deepseek', 'deepseek-chat');
  });

  it('reports inherit as empty strings so the daemon clears the member’s route', () => {
    const { onChoose } = setup({
      configured: { account: 'deepseek', model: 'deepseek-chat' },
      effective: resolved('deepseek', 'deepseek-chat', 'agent'),
    });
    fireEvent.click(screen.getByRole('radio', { name: "Inherit Saltmarsh's model" }));
    expect(onChoose).toHaveBeenCalledWith('', '');
  });

  it('sends nothing but the route — never a name, role, personality or grant', () => {
    const { onChoose } = setup();
    fireEvent.click(screen.getByRole('radio', { name: 'Choose a model' }));
    fireEvent.change(screen.getByLabelText("Theo's model provider"), {
      target: { value: 'local' },
    });
    fireEvent.click(screen.getByRole('button', { name: "Save theo's model" }));
    expect(onChoose).toHaveBeenCalledTimes(1);
    const call = onChoose.mock.calls[0];
    expect(call).toHaveLength(2);
    expect(call.every((argument: unknown) => typeof argument === 'string')).toBe(true);
  });

  it('says the member’s name is not what is being edited', () => {
    setup();
    expect(text(screen.getByRole('region', { name: "Theo's model" }))).toContain(
      'does not change who they are, what they remember, or what they are allowed to do'
    );
  });

  it('does not offer a member-level fallback, and says where one is set', () => {
    setup();
    fireEvent.click(screen.getByRole('radio', { name: 'Choose a model' }));
    expect(screen.queryByLabelText("Theo's model fallback provider")).toBeNull();
    expect(
      screen.getByText('A fallback is set for the project or the installation, not for one member.')
    ).toBeTruthy();
  });

  it('lets two members visibly hold different effective routes', () => {
    const { view } = setup({
      member: { id: 'agt_theo', name: 'Theo' },
      configured: { account: 'deepseek', model: 'deepseek-chat' },
      effective: resolved('deepseek', 'deepseek-chat', 'agent'),
    });
    view.rerender(
      <>
        <MemberModel
          member={{ id: 'agt_theo', name: 'Theo' }}
          providers={providers}
          configured={{ account: 'deepseek', model: 'deepseek-chat' }}
          effective={resolved('deepseek', 'deepseek-chat', 'agent')}
          projectName="Saltmarsh"
          onChoose={vi.fn()}
          modelsFor={() => []}
        />
        <MemberModel
          member={{ id: 'agt_rae', name: 'Rae' }}
          providers={providers}
          configured={{ account: 'local', model: 'qwen3.8:27b' }}
          effective={resolved('local', 'qwen3.8:27b', 'agent')}
          projectName="Saltmarsh"
          onChoose={vi.fn()}
          modelsFor={() => []}
        />
      </>
    );
    expect(text(screen.getByTestId('theo-s-model-effective'))).toContain('DeepSeek · deepseek-chat');
    expect(text(screen.getByTestId('rae-s-model-effective'))).toContain(
      'Local Ollama · qwen3.8:27b'
    );
  });

  it('says a member’s provider needs a key rather than sending it elsewhere', () => {
    setup({
      configured: { account: 'deepseek', model: 'deepseek-chat' },
      effective: {
        role: 'worker',
        considered: [],
        resolved: null,
        refusal: {
          role: 'worker',
          category: 'credential_missing',
          account: 'deepseek',
          needs_user: true,
          detail: 'internal',
        },
      },
    });
    const region = screen.getByRole('region', { name: "Theo's model" });
    expect(text(within(region).getByTestId('theo-s-model-effective'))).toContain(
      'DeepSeek needs an API key.'
    );
    expect(text(within(region).getByTestId('theo-s-model-effective'))).not.toContain('Ollama');
  });
});
