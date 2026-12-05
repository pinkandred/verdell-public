import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { verdellApi, type InteractionView } from '../../lib/api';
import { VerdellStyle } from './VerdellStyle';
import { FocusStrip } from '../lab/LabShell';

vi.mock('../../lib/api', () => ({ verdellApi: { interaction: vi.fn(), putInteraction: vi.fn(), clearProjectInteraction: vi.fn() } }));

const dimensions = { length: ['concise', 'balanced', 'detailed'], tone: ['restrained', 'warm', 'playful'],
  formality: ['casual', 'neutral', 'formal'], candor: ['gentle', 'direct', 'challenging'], initiative: ['reactive', 'balanced', 'proactive'] };
const base = { length: 'balanced', tone: 'warm', formality: 'neutral', candor: 'direct', initiative: 'balanced' };
const view = (global = {}, override = {}): InteractionView => ({
  global: { ...base, instruction: '', adhd_mode: false, ...global }, override,
  effective: { ...base, instruction: '', adhd_mode: false, ...global, ...override } as InteractionView['effective'],
  overridden: Object.keys(override), dimensions: dimensions as InteractionView['dimensions'],
  presets: { balanced: { label: 'Balanced', values: base as never }, technical_partner: { label: 'Calm technical partner',
    values: { ...base, length: 'concise', tone: 'restrained' } as never } },
});

beforeEach(() => {
  vi.mocked(verdellApi.interaction).mockResolvedValue(view());
  vi.mocked(verdellApi.putInteraction).mockImplementation(async patch => view(patch as object));
});
afterEach(() => cleanup());

describe('Verdell style', () => {
  it('offers a few styles, three choices and the attention mode, and saves each change globally', async () => {
    render(<VerdellStyle />);
    expect(within(await screen.findByRole('radiogroup', { name: 'Style' })).getByRole('radio', { name: 'Balanced' }).getAttribute('aria-checked')).toBe('true');
    expect(screen.getAllByRole('radiogroup').map(g => g.getAttribute('aria-label'))).toEqual(['Style', 'Length', 'Candor', 'Initiative', 'Tone', 'Register']);
    fireEvent.click(screen.getByRole('radio', { name: 'Concise' }));
    await waitFor(() => expect(verdellApi.putInteraction).toHaveBeenCalledWith({ length: 'concise' }, ''));
    fireEvent.click(screen.getByRole('checkbox', { name: /ADHD-friendly mode/ }));
    await waitFor(() => expect(verdellApi.putInteraction).toHaveBeenCalledWith({ adhd_mode: true }, ''));
    expect(screen.getByText(/never changes what is true/)).toBeTruthy();
  });

  it('can apply only to one project, which inherits everything it does not change', async () => {
    vi.mocked(verdellApi.interaction).mockImplementation(async project => project ? view({}, { tone: 'restrained' }) : view());
    render(<VerdellStyle projectId="prj_1" projectName="Saltmarsh" />);
    fireEvent.click(await screen.findByRole('radio', { name: 'Only Saltmarsh' }));
    await waitFor(() => expect(verdellApi.interaction).toHaveBeenCalledWith('prj_1'));
    await waitFor(() => expect(screen.getByRole('radio', { name: 'Restrained' }).getAttribute('aria-checked')).toBe('true'));
    expect(screen.getByText('Tone').textContent).toContain('this project');
    fireEvent.click(screen.getByRole('radio', { name: 'Detailed' }));
    await waitFor(() => expect(verdellApi.putInteraction).toHaveBeenCalledWith({ length: 'detailed' }, 'prj_1'));
  });
});

describe('Focus strip', () => {
  it('shows one next thing, keeps what can wait folded, and never claims an inferred objective', () => {
    render(<FocusStrip focus={{ next: { key: 'needs:1', kind: 'needs_you', action: 'Approve the new character reference', why: 'it is waiting on you' },
      later: ['Pick up: tidy the README'], waiting: 1, objective: { text: 'Pulse markdown rendering', confirmed: false, source: 'inferred' },
      recovery: 'Last time: fix the LAB populated-state display.' }} />);
    expect(screen.getByText('Approve the new character reference')).toBeTruthy();
    expect(screen.getByText('LIKELY OBJECTIVE')).toBeTruthy();
    expect(screen.getByText(/Last time: fix the LAB/)).toBeTruthy();
    expect(screen.getByText('1 can wait').closest('details')!.hasAttribute('open')).toBe(false);
  });
});
