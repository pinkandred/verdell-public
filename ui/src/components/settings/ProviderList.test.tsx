import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ProviderList } from './ProviderList';
import type { ProviderDescription } from '../../lib/api';

const KEY = 'sk-must-never-be-kept-anywhere';

const providers: ProviderDescription[] = [
  {
    id: 'deepseek',
    label: 'DeepSeek',
    family: 'deepseek',
    base_url: 'https://api.deepseek.com',
    enabled: true,
    credential_required: true,
    credential_present: false,
  },
  {
    id: 'local',
    label: 'Local Ollama',
    family: 'ollama',
    base_url: 'http://127.0.0.1:11434',
    enabled: true,
    credential_required: false,
    credential_present: true,
    default_model: 'qwen3.8:27b',
  },
  {
    id: 'anthropic',
    label: 'Anthropic',
    family: 'anthropic',
    enabled: true,
    credential_required: true,
    credential_present: true,
    adapter_available: false,
  },
];

const text = (element: HTMLElement) => element.textContent || '';

function setup(over: Partial<React.ComponentProps<typeof ProviderList>> = {}) {
  const handlers = {
    onPutCredential: vi.fn().mockResolvedValue(undefined),
    onClearCredential: vi.fn().mockResolvedValue(undefined),
    onSetEnabled: vi.fn().mockResolvedValue(undefined),
    onSetDefaultModel: vi.fn().mockResolvedValue(undefined),
    onAddProvider: vi.fn().mockResolvedValue(undefined),
    onRemoveProvider: vi.fn().mockResolvedValue(undefined),
  };
  const result = render(
    <ProviderList providers={providers} modelsFor={() => []} {...handlers} {...over} />
  );
  return { ...handlers, ...result };
}

describe('ProviderList', () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
  });

  it('renders every configured provider', () => {
    setup();
    expect(screen.getByTestId('provider-deepseek')).toBeTruthy();
    expect(screen.getByTestId('provider-local')).toBeTruthy();
    expect(screen.getByTestId('provider-anthropic')).toBeTruthy();
  });

  it('shows a cloud provider’s credential state', () => {
    setup();
    expect(text(screen.getByTestId('provider-deepseek-state'))).toBe('Needs an API key');
  });

  it('shows a connected cloud provider as connected, not as a key', () => {
    setup({
      providers: [{ ...providers[0], credential_present: true }],
    });
    expect(text(screen.getByTestId('provider-deepseek-state'))).toBe('Connected');
  });

  it('does not ask a local provider for an API key', () => {
    setup();
    expect(screen.queryByLabelText('Local Ollama API key')).toBeNull();
    expect(text(screen.getByTestId('provider-local-state'))).toBe('Local · no key needed');
    expect(text(screen.getByTestId('provider-local'))).toContain('No API key is needed');
  });

  it('does not pretend Claude Code needs an API key, and names the SDK gap', () => {
    setup({
      providers: [
        {
          id: 'claude-code',
          label: 'Claude Code',
          family: 'claude-code',
          auth_kind: 'subscription',
          credential_required: false,
          credential_present: true,
          enabled: true,
          adapter_available: false,
        },
      ],
    });
    expect(screen.queryByLabelText('Claude Code API key')).toBeNull();
    expect(text(screen.getByTestId('provider-claude-code-state'))).toBe(
      'Anthropic SDK is not installed'
    );
    expect(text(screen.getByTestId('provider-claude-code'))).toContain('local subscription');
  });

  it('shows Claude Code as authenticated when the adapter can execute', () => {
    setup({
      providers: [
        {
          id: 'claude-code',
          label: 'Claude Code',
          family: 'claude-code',
          auth_kind: 'subscription',
          credential_required: false,
          credential_present: true,
          enabled: true,
          adapter_available: true,
        },
      ],
    });
    expect(text(screen.getByTestId('provider-claude-code-state'))).toBe('Authenticated');
  });

  it('does not pretend Codex needs an API key', () => {
    setup({
      providers: [
        {
          id: 'openai-codex',
          label: 'Codex',
          family: 'openai-codex',
          auth_kind: 'subscription',
          credential_required: false,
          credential_present: true,
          enabled: true,
        },
      ],
    });
    expect(screen.queryByLabelText('Codex API key')).toBeNull();
    expect(text(screen.getByTestId('provider-openai-codex-state'))).toBe('Authenticated');
    expect(text(screen.getByTestId('provider-openai-codex'))).toContain('local subscription');
  });

  it('submits a pasted key to the credential handler and nowhere else', async () => {
    const { onPutCredential } = setup();
    fireEvent.change(screen.getByLabelText('DeepSeek API key'), { target: { value: KEY } });
    fireEvent.click(screen.getByRole('button', { name: 'Save DeepSeek key' }));
    await waitFor(() => expect(onPutCredential).toHaveBeenCalledWith('deepseek', KEY));
  });

  it('clears the field and never renders the key back after saving', async () => {
    setup();
    const field = screen.getByLabelText('DeepSeek API key') as HTMLInputElement;
    fireEvent.change(field, { target: { value: KEY } });
    fireEvent.click(screen.getByRole('button', { name: 'Save DeepSeek key' }));
    await waitFor(() => expect(field.value).toBe(''));
    expect(document.body.innerHTML).not.toContain(KEY);
  });

  it('clears the field, and stays standing, when the save fails', async () => {
    // Reporting is the caller's — in the product `saveSettings` puts it in the
    // error banner. What must not happen is the key surviving in the form, or
    // a rejection escaping and taking the panel down.
    setup({ onPutCredential: vi.fn().mockRejectedValue(new Error('daemon is down')) });
    const field = screen.getByLabelText('DeepSeek API key') as HTMLInputElement;
    fireEvent.change(field, { target: { value: KEY } });
    fireEvent.click(screen.getByRole('button', { name: 'Save DeepSeek key' }));
    await waitFor(() => expect(field.value).toBe(''));
    expect(screen.getByTestId('provider-deepseek')).toBeTruthy();
    expect(document.body.innerHTML).not.toContain(KEY);
  });

  it('masks the field and turns autofill off', () => {
    setup();
    const field = screen.getByLabelText('DeepSeek API key') as HTMLInputElement;
    expect(field.type).toBe('password');
    expect(field.autocomplete).toBe('off');
  });

  it('puts nothing in localStorage or sessionStorage', async () => {
    const { onPutCredential } = setup();
    fireEvent.change(screen.getByLabelText('DeepSeek API key'), { target: { value: KEY } });
    fireEvent.click(screen.getByRole('button', { name: 'Save DeepSeek key' }));
    await waitFor(() => expect(onPutCredential).toHaveBeenCalled());
    expect(Object.keys(localStorage)).toHaveLength(0);
    expect(Object.keys(sessionStorage)).toHaveLength(0);
    expect(JSON.stringify({ ...localStorage, ...sessionStorage })).not.toContain(KEY);
  });

  it('needs a second, deliberate action to remove a key', async () => {
    const { onClearCredential } = setup({
      providers: [{ ...providers[0], credential_present: true }],
    });
    fireEvent.click(screen.getByRole('button', { name: 'Remove the DeepSeek key' }));
    expect(onClearCredential).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Yes, remove the DeepSeek key' }));
    await waitFor(() => expect(onClearCredential).toHaveBeenCalledWith('deepseek'));
  });

  it('says what removing a key will break before it happens', () => {
    setup({ providers: [{ ...providers[0], credential_present: true }] });
    fireEvent.click(screen.getByRole('button', { name: 'Remove the DeepSeek key' }));
    expect(text(screen.getByTestId('provider-deepseek'))).toContain(
      'Routes using DeepSeek will stop'
    );
  });

  it('switches a provider off and on', () => {
    const { onSetEnabled } = setup();
    fireEvent.click(screen.getByLabelText('DeepSeek enabled'));
    expect(onSetEnabled).toHaveBeenCalledWith('deepseek', false);
  });

  it('shows a switched-off provider as off rather than hiding it', () => {
    setup({ providers: [{ ...providers[0], enabled: false, credential_present: true }] });
    expect(text(screen.getByTestId('provider-deepseek-state'))).toBe('Switched off');
  });

  it('shows a family this build has no adapter for, and says so', () => {
    setup();
    expect(text(screen.getByTestId('provider-anthropic-state'))).toBe(
      'Not supported by this build'
    );
  });

  it('sets a default model from the published list when there is one', () => {
    const { onSetDefaultModel } = setup({
      modelsFor: (id) => (id === 'deepseek' ? ['deepseek-chat', 'deepseek-reasoner'] : []),
    });
    fireEvent.change(screen.getByLabelText('DeepSeek default model'), {
      target: { value: 'deepseek-reasoner' },
    });
    expect(onSetDefaultModel).toHaveBeenCalledWith('deepseek', 'deepseek-reasoner');
  });

  it('takes a typed model id when the provider publishes nothing', () => {
    const { onSetDefaultModel } = setup();
    const field = screen.getByLabelText('DeepSeek default model id');
    fireEvent.change(field, { target: { value: 'deepseek-chat' } });
    fireEvent.blur(field);
    expect(onSetDefaultModel).toHaveBeenCalledWith('deepseek', 'deepseek-chat');
  });

  it('adds an account and forgets the key it was given', async () => {
    const { onAddProvider } = setup();
    fireEvent.change(screen.getByLabelText('New provider label'), { target: { value: 'My xAI' } });
    const field = screen.getByLabelText('New provider API key') as HTMLInputElement;
    fireEvent.change(field, { target: { value: KEY } });
    fireEvent.click(screen.getByRole('button', { name: 'Add account' }));
    await waitFor(() =>
      expect(onAddProvider).toHaveBeenCalledWith({
        family: 'deepseek',
        label: 'My xAI',
        baseUrl: '',
        secret: KEY,
      })
    );
    await waitFor(() => expect(field.value).toBe(''));
    expect(document.body.innerHTML).not.toContain(KEY);
  });

  it('does not offer a key field for a new local provider', () => {
    setup();
    fireEvent.change(screen.getByLabelText('New provider family'), {
      target: { value: 'ollama' },
    });
    expect(screen.queryByLabelText('New provider API key')).toBeNull();
  });
});
