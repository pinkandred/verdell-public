import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { verdellApi, type HomeView as HomeData } from '../../lib/api';
import { HomeView } from './HomeView';

vi.mock('../../hooks/useBackend', () => ({ useBackend: () => ({ reportFailure: vi.fn(), connection: 'connected' }) }));
vi.mock('../layout/ThemeControl', () => ({ ThemeControl: () => null }));
vi.mock('../../lib/api', () => ({
  VerdellApiError: class extends Error {},
  verdellApi: { home: vi.fn(), homeSay: vi.fn(), homeResume: vi.fn(), homeAnswer: vi.fn() },
}));

const poly = { id: 'prj_poly', name: 'Saltmarsh' };
const data = (over: Partial<HomeData> = {}): HomeData => ({
  now: { action: 'Approve Iris’s heavy-attack direction.', why: 'It is waiting on you.', blocking: true, project: poly,
    system: 'collective', kind: 'needs_you', can_wait: 2, item_id: 'att_1' },
  needs_you: [
    { id: 'att_1', kind: 'decision', project: poly, system: 'collective', question: 'Approve Iris’s heavy-attack direction',
      choices: [{ label: 'Approve', response: 'approve', primary: true }, { label: 'Reject', response: 'reject' }],
      answer: { via: 'attention', item_id: 'att_1' }, at: 1 },
    { id: 'att_2', kind: 'canon', project: poly, system: 'collective', question: 'Make the brass palette Canon?',
      choices: [{ label: 'Make it Canon', response: 'approve', primary: true }], answer: { via: 'attention', item_id: 'att_2' }, at: 1 },
  ],
  needs_you_more: 0,
  in_motion: [{ project: { id: 'prj_v', name: 'verdell-next' }, system: 'lab', what: 'Provider recovery check', state: 'proving', turn_id: 't' }],
  projects: [{ id: 'prj_poly', name: 'Saltmarsh', system: 'collective', systems: ['collective'], about: 'Combat animation pipeline',
    objective_confirmed: true, happening: '', needs_you: { count: 2, first: 'Approve Iris’s heavy-attack direction' }, next: '',
    momentum: 'needs_you', last_active: 1 }],
  quiet: 0, recently: [{ id: 'e', project: poly, summary: 'Practice captured: continuous takes', kind: 'practice.captured', when: 'today', at: 1 }],
  since: 0, adhd: false, ...over,
});

beforeEach(() => {
  vi.mocked(verdellApi.home).mockResolvedValue(data());
  vi.mocked(verdellApi.homeAnswer).mockResolvedValue({ ok: true, project_id: 'prj_poly' });
  vi.mocked(verdellApi.homeResume).mockResolvedValue({ lines: ['You were working on Northlight: launch copy.', 'Next: Record the demo.'],
    project: { id: 'prj_e', name: 'Northlight' }, system: 'lab' });
});
afterEach(() => cleanup());

describe('Home', () => {
  it('leads with one Now, shows it once, and answers it through the same backend call', async () => {
    const onOpen = vi.fn();
    render(<HomeView onOpen={onOpen} onSystem={vi.fn()} />);
    expect((await screen.findByRole('heading', { level: 1 })).textContent).toBe('Approve Iris’s heavy-attack direction.');
    expect(screen.getByText('Everything else can wait.')).toBeTruthy();
    const needs = screen.getByRole('region', { name: 'Needs you' });
    expect(needs.textContent).toContain('Make the brass palette Canon?');
    expect(needs.textContent).not.toContain('heavy-attack direction');  // Now is not repeated below
    fireEvent.click(screen.getAllByRole('button', { name: 'Approve' })[0]);
    await waitFor(() => expect(verdellApi.homeAnswer).toHaveBeenCalledWith('att_1', 'approve'));
    fireEvent.click(screen.getByRole('button', { name: /Open Saltmarsh/ }));
    expect(onOpen).toHaveBeenCalledWith('collective', 'prj_poly');
  });

  it('says so when nothing blocks, and Resume me gives a few lines', async () => {
    vi.mocked(verdellApi.home).mockResolvedValue(data({ now: { action: '', why: '', blocking: false, none: 'No single thing is blocking you right now.',
      resume: { project: { id: 'prj_e', name: 'Northlight' }, system: 'lab', line: 'Likely resume point: Northlight — record the demo' } },
      needs_you: [] }));
    render(<HomeView onOpen={vi.fn()} onSystem={vi.fn()} />);
    expect((await screen.findByRole('heading', { level: 1 })).textContent).toBe('No single thing is blocking you right now.');
    fireEvent.click(screen.getByRole('button', { name: /Resume me/ }));
    expect((await screen.findByRole('status')).textContent).toContain('Next: Record the demo.');
  });

  it('routes the universal input: open goes to the project, ask offers the projects', async () => {
    const onOpen = vi.fn();
    vi.mocked(verdellApi.homeSay).mockResolvedValueOnce({ kind: 'open', reply: 'Opening Saltmarsh.', project: poly, system: 'collective' })
      .mockResolvedValueOnce({ kind: 'ask', reply: 'Which project is this for — Northlight or Saltmarsh?', project: null,
        choices: [{ id: 'prj_e', name: 'Northlight' }, poly] });
    render(<HomeView onOpen={onOpen} onSystem={vi.fn()} />);
    const input = await screen.findByLabelText('Tell Verdell what you want');
    fireEvent.change(input, { target: { value: 'Open Saltmarsh' } });
    fireEvent.submit(input.closest('form')!);
    await waitFor(() => expect(onOpen).toHaveBeenCalledWith('collective', 'prj_poly'));
    fireEvent.change(input, { target: { value: 'fix the failing test' } });
    fireEvent.submit(input.closest('form')!);
    expect((await screen.findByRole('status')).textContent).toContain('Which project is this for');
    vi.mocked(verdellApi.homeSay).mockResolvedValueOnce({ kind: 'work', reply: '', project: { id: 'prj_e', name: 'Northlight' }, system: 'lab' });
    fireEvent.click(screen.getByRole('button', { name: 'Northlight' }));
    await waitFor(() => expect(verdellApi.homeSay).toHaveBeenLastCalledWith('fix the failing test (in Northlight)'));
  });
});
