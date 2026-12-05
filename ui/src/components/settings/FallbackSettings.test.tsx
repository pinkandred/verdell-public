import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { verdellApi, type FallbackView } from '../../lib/api';
import { FallbackSettings } from './FallbackSettings';

vi.mock('../../lib/api', () => ({ verdellApi: { fallback: vi.fn(), putFallback: vi.fn() } }));

const view = (preferences = {}): FallbackView => ({
  preferences: { mode: 'auto', rules: [], never: [], ask_costlier: true, allow_openrouter: true, ...preferences }, health: [],
});

beforeEach(() => {
  vi.mocked(verdellApi.fallback).mockResolvedValue(view());
  vi.mocked(verdellApi.putFallback).mockImplementation(async patch => ({
    ...view(patch.text ? { rules: [{ when: 'claude', use: 'codex' }] } : patch),
    said: patch.text ? "Noted: if Claude is unavailable, I'll continue with Codex." : '' }));
});
afterEach(() => cleanup());

describe('Automatic fallback', () => {
  it('has three modes, two switches and rules said in words', async () => {
    render(<FallbackSettings />);
    const auto = await screen.findByRole('radio', { name: 'Continue automatically' });
    expect(auto.getAttribute('aria-checked')).toBe('true');
    fireEvent.click(screen.getByRole('radio', { name: 'Ask me first' }));
    await waitFor(() => expect(verdellApi.putFallback).toHaveBeenCalledWith({ mode: 'ask' }));
    const words = screen.getByRole('textbox');
    fireEvent.change(words, { target: { value: 'If Claude is unavailable, just use Codex.' } });
    fireEvent.keyDown(words, { key: 'Enter' });
    await waitFor(() => expect(screen.getByText(/If Claude is unavailable → Codex/)).toBeTruthy());
    expect(screen.getByRole('status').textContent).toMatch(/continue with Codex/);
    fireEvent.click(screen.getByRole('button', { name: 'Remove rule for claude' }));
    await waitFor(() => expect(verdellApi.putFallback).toHaveBeenCalledWith({ rules: [] }));
  });
});
