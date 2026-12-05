import { describe, expect, it, vi, beforeEach } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { RouteChooser } from './RouteChooser';
import type { EffectiveRoute } from '../../lib/api';

/**
 * A level that inherits still has to open onto the truth.
 *
 * The readout said "Codex · gpt-6-astra" and the controls underneath opened on
 * "Choose a provider" and a blank "Model id", because starting to edit an
 * inheriting level reset the backend to `provider`. Reading that screen, the
 * only sane conclusion is that Verdell does not know what it is running.
 */

const codexModels = ['gpt-6-astra', 'gpt-5.6-luna', 'gpt-5.6-sol'];

const effective = (backend: string, model: string, account = ''): EffectiveRoute =>
  ({
    role: 'worker',
    considered: [],
    resolved: { account, model, origin: 'global_default', fallback: '', backend },
  }) as unknown as EffectiveRoute;

function chooser(props: Partial<React.ComponentProps<typeof RouteChooser>> = {}) {
  return render(
    <RouteChooser
      label="Doing the work"
      providers={[]}
      configured={null}
      effective={effective('codex', 'gpt-6-astra')}
      inheritLabel="Inherit"
      onChoose={vi.fn()}
      onInherit={vi.fn()}
      modelsFor={() => []}
      allowBackend
      codexModels={codexModels}
      {...props}
    />
  );
}

beforeEach(cleanup);

describe('an inheriting level that is about to be configured', () => {
  it('opens on the backend that is actually in force, not on Provider', () => {
    chooser();
    fireEvent.click(screen.getByRole('radio', { name: 'Choose a model' }));
    expect((screen.getByLabelText('Doing the work backend') as HTMLSelectElement).value).toBe(
      'codex'
    );
  });

  it('offers the Codex models rather than a bare model-id box', () => {
    chooser();
    fireEvent.click(screen.getByRole('radio', { name: 'Choose a model' }));
    const control = screen.getByLabelText('Doing the work model');
    expect(control.tagName).toBe('SELECT');
    expect((control as HTMLSelectElement).value).toBe('gpt-6-astra');
  });

  it('still opens on Provider when a provider is what is in force', () => {
    chooser({ effective: effective('provider', 'deepseek-chat', 'deepseek') });
    fireEvent.click(screen.getByRole('radio', { name: 'Choose a model' }));
    expect((screen.getByLabelText('Doing the work backend') as HTMLSelectElement).value).toBe(
      'provider'
    );
  });

  it('lets a person move the level onto another backend from there', () => {
    chooser();
    fireEvent.click(screen.getByRole('radio', { name: 'Choose a model' }));
    fireEvent.change(screen.getByLabelText('Doing the work backend'), {
      target: { value: 'claude-code' },
    });
    expect((screen.getByLabelText('Doing the work backend') as HTMLSelectElement).value).toBe(
      'claude-code'
    );
  });

  it('offers Claude Code catalog ids rather than a bare model-id box', () => {
    chooser({
      modelsFor: (id) => (id === 'claude-code' ? ['sonnet', 'opus', 'haiku'] : []),
    });
    fireEvent.click(screen.getByRole('radio', { name: 'Choose a model' }));
    fireEvent.change(screen.getByLabelText('Doing the work backend'), {
      target: { value: 'claude-code' },
    });
    const control = screen.getByLabelText('Doing the work model');
    expect(control.tagName).toBe('SELECT');
    expect(within(control).getByRole('option', { name: 'sonnet' })).toBeTruthy();
    expect(within(control).queryByRole('option', { name: 'deepseek-flash' })).toBeNull();
  });

  it('does not overwrite a level that already has its own route', () => {
    chooser({
      configured: { account: '', model: 'gpt-5.6-luna', backend: 'codex' },
      effective: effective('codex', 'gpt-5.6-luna'),
    });
    expect((screen.getByLabelText('Doing the work model') as HTMLSelectElement).value).toBe(
      'gpt-5.6-luna'
    );
  });

  it('does not offer gpt-5.4-mini as a normal Codex choice', () => {
    chooser({
      configured: { account: '', model: 'gpt-5.6-luna', backend: 'codex' },
      effective: effective('codex', 'gpt-5.6-luna'),
    });
    const control = screen.getByLabelText('Doing the work model') as HTMLSelectElement;
    const enabled = [...control.querySelectorAll('option:not([disabled])')].map(
      (option) => (option as HTMLOptionElement).value
    );
    expect(enabled).toContain('gpt-5.6-luna');
    expect(enabled).not.toContain('gpt-5.4-mini');
  });

  it('marks a saved unavailable Codex model as disabled and will not save it', () => {
    const onChoose = vi.fn();
    chooser({
      configured: { account: '', model: 'gpt-5.4-mini', backend: 'codex' },
      effective: effective('codex', 'gpt-5.4-mini'),
      onChoose,
    });
    const control = screen.getByLabelText('Doing the work model') as HTMLSelectElement;
    const stale = [...control.querySelectorAll('option')].find(
      (option) => (option as HTMLOptionElement).value === 'gpt-5.4-mini'
    ) as HTMLOptionElement;
    expect(stale).toBeTruthy();
    expect(stale.disabled).toBe(true);
    expect(stale.textContent).toContain('Not available on this account');
    expect(
      (screen.getByRole('button', { name: 'Save doing the work' }) as HTMLButtonElement).disabled
    ).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: 'Save doing the work' }));
    expect(onChoose).not.toHaveBeenCalled();
  });
});
