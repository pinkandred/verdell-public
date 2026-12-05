import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { IntegrationsPanel } from './IntegrationsPanel';
import type { IntegrationDescription } from '../../lib/api';

const TOKEN = 'pina-must-never-be-kept-anywhere';

const integrations: IntegrationDescription[] = [
  {
    id: 'pinterest',
    label: 'Pinterest',
    description:
      'Pins you hand Verdell resolve with attribution and no token at all. Open search needs an access token.',
    credential_ref: 'PINTEREST_ACCESS_TOKEN',
    credential_present: false,
    credential_required: true,
    state: 'needs_credential',
    reason: '',
  },
  {
    id: 'midjourney',
    label: 'Midjourney',
    description: 'Images you supply keep their source identity.',
    credential_ref: '',
    credential_present: false,
    credential_required: false,
    state: 'unavailable',
    reason: 'Midjourney answers 403 on every public surface it has.',
  },
];

const text = (element: HTMLElement) => element.textContent || '';

function setup(over: Partial<React.ComponentProps<typeof IntegrationsPanel>> = {}) {
  const handlers = {
    onPutCredential: vi.fn().mockResolvedValue(undefined),
    onClearCredential: vi.fn().mockResolvedValue(undefined),
  };
  render(<IntegrationsPanel integrations={integrations} {...handlers} {...over} />);
  return handlers;
}

describe('IntegrationsPanel', () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
  });

  it('offers Pinterest a token field and says what it is for', () => {
    setup();
    expect(screen.getByLabelText('Pinterest access token')).toBeTruthy();
    expect(text(screen.getByTestId('integration-pinterest-state'))).toBe('Needs a token');
    expect(text(screen.getByTestId('integration-pinterest'))).toContain('Open search needs');
  });

  it('never mentions the environment variable as something to set by hand', () => {
    setup();
    expect(text(screen.getByTestId('integration-pinterest'))).not.toContain('export');
  });

  it('saves a token and never renders it back', async () => {
    const { onPutCredential } = setup();
    const field = screen.getByLabelText('Pinterest access token') as HTMLInputElement;
    fireEvent.change(field, { target: { value: TOKEN } });
    fireEvent.click(screen.getByRole('button', { name: 'Save Pinterest token' }));
    await waitFor(() => expect(onPutCredential).toHaveBeenCalledWith('pinterest', TOKEN));
    await waitFor(() => expect(field.value).toBe(''));
    expect(document.body.innerHTML).not.toContain(TOKEN);
  });

  it('masks the token field and turns autofill off', () => {
    setup();
    const field = screen.getByLabelText('Pinterest access token') as HTMLInputElement;
    expect(field.type).toBe('password');
    expect(field.autocomplete).toBe('off');
  });

  it('puts no integration secret in browser storage', async () => {
    const { onPutCredential } = setup();
    fireEvent.change(screen.getByLabelText('Pinterest access token'), {
      target: { value: TOKEN },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save Pinterest token' }));
    await waitFor(() => expect(onPutCredential).toHaveBeenCalled());
    expect(Object.keys(localStorage)).toHaveLength(0);
    expect(Object.keys(sessionStorage)).toHaveLength(0);
  });

  it('shows a connected integration without offering the token back', () => {
    setup({
      integrations: [{ ...integrations[0], credential_present: true, state: 'connected' }],
    });
    expect(text(screen.getByTestId('integration-pinterest-state'))).toBe('Connected');
    expect((screen.getByLabelText('Pinterest access token') as HTMLInputElement).value).toBe('');
  });

  it('needs a second, deliberate action to remove a token', async () => {
    const { onClearCredential } = setup({
      integrations: [{ ...integrations[0], credential_present: true, state: 'connected' }],
    });
    fireEvent.click(screen.getByRole('button', { name: 'Remove the Pinterest token' }));
    expect(onClearCredential).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Yes, remove the Pinterest token' }));
    await waitFor(() => expect(onClearCredential).toHaveBeenCalledWith('pinterest'));
  });

  it('shows Midjourney as unavailable, asks for nothing, and says why', () => {
    setup();
    expect(text(screen.getByTestId('integration-midjourney-state'))).toBe('Unavailable');
    expect(screen.queryByLabelText('Midjourney access token')).toBeNull();
    expect(text(screen.getByTestId('integration-midjourney'))).toContain('403');
  });
});
