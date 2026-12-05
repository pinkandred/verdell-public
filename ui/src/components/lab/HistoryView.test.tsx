import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { HistoryView } from './LabShell';
import { verdellApi } from '../../lib/api';

vi.mock('../../hooks/useBackend', () => ({ useBackend: () => ({ connection: 'connected', reportFailure: () => undefined }) }));
vi.mock('../../lib/api', () => ({
  verdellApi: { historyAsk: vi.fn(), historyEvent: vi.fn(), historyRestorePlan: vi.fn(), historyRestoreConfirm: vi.fn(),
    historyRestoreUndo: vi.fn(), respondAttention: vi.fn() },
  VerdellApiError: class VerdellApiError extends Error { humanMessage = ''; },
}));

const api = verdellApi as unknown as Record<string, ReturnType<typeof vi.fn>>;
const event = (over = {}) => ({ id: 'pev_1', at: 1, when: 'yesterday 14:05', kind: 'work.proven', weight: 2,
  summary: 'Proven: Soften the landing squash', who: 'Verdell', system: 'lab', precision: 'exact', ref: { kind: 'turn', id: 'ltn_1' },
  restorable: true, ...over });

beforeEach(() => { vi.clearAllMocks(); });
afterEach(() => cleanup());

describe('Time Machine', () => {
  it('answers in words, with the records behind a disclosure', async () => {
    api.historyAsk.mockResolvedValue({ intent: 'why', answer: 'Recorded reason: it clipped the feet into the floor.',
      events: [event({ role: 'implementation' })], provenance: [{ kind: 'turn', id: 'ltn_1', at: 1, label: 'Proven: Soften the landing squash' }] });
    render(<HistoryView projectId="p1" onError={() => undefined} onChanged={() => undefined} />);
    fireEvent.change(screen.getByLabelText("Ask the project's history"), { target: { value: 'Why did we change the landing squash?' } });
    fireEvent.click(screen.getByText('Ask'));
    await waitFor(() => expect(screen.getByText(/clipped the feet/)).toBeTruthy());
    expect(api.historyAsk).toHaveBeenCalledWith('p1', 'Why did we change the landing squash?');
    expect(screen.getByText('How do you know?')).toBeTruthy();
  });

  it('shows exactly what a restore changes, and puts the code back only when confirmed', async () => {
    api.historyAsk.mockResolvedValue({ intent: 'restore', answer: 'Putting the code back changes 1 file.', restore: {
      plan_id: 'rpl_1', target: { label: 'before “Proven: Soften the landing squash”', checkpoint: 'abc123', when: 'yesterday 14:05' },
      files: [{ path: 'player.gd', action: 'restore', lines_removed: 1, lines_restored: 1 }], diff: '-0.85\n+0.6',
      uncommitted: [], unrecorded: [], at_risk: [], proof: ['Game check'], running: false,
      knowledge: 'Only files change. What the project knows stays as it is now.' } });
    api.historyRestoreConfirm.mockResolvedValue({ event: event({ id: 'pev_9', kind: 'restore.performed', summary: 'Code put back to before the landing change' }),
      restored: ['player.gd'], removed: [], proof: { passed: true } });
    render(<HistoryView projectId="p1" onError={() => undefined} onChanged={() => undefined} />);
    fireEvent.change(screen.getByLabelText("Ask the project's history"), { target: { value: 'put the code back to before the landing change' } });
    fireEvent.click(screen.getByText('Ask'));
    await waitFor(() => expect(screen.getByText('player.gd')).toBeTruthy());
    expect(api.historyRestoreConfirm).not.toHaveBeenCalled();
    expect(screen.getByText(/What the project knows stays/)).toBeTruthy();
    fireEvent.click(screen.getByText('Put it back'));
    await waitFor(() => expect(screen.getByText(/Proof passed/)).toBeTruthy());
    expect(api.historyRestoreConfirm).toHaveBeenCalledWith('rpl_1', false);
    fireEvent.click(screen.getByText('Undo restore'));
    await waitFor(() => expect(api.historyRestoreUndo).toHaveBeenCalledWith('pev_9'));
  });

  it('asks which point when more than one fits', async () => {
    api.historyAsk.mockResolvedValue({ intent: 'restore', answer: 'That fits more than one change. Which one?',
      clarify: { item_id: 'att_1', options: ['1. yesterday — before “Soften”', '2. today — before “Soften more”'] } });
    api.respondAttention.mockResolvedValue({ reply: 'Putting the code back…' });
    render(<HistoryView projectId="p1" onError={() => undefined} onChanged={() => undefined} />);
    fireEvent.change(screen.getByLabelText("Ask the project's history"), { target: { value: 'put it back before the landing change' } });
    fireEvent.click(screen.getByText('Ask'));
    await waitFor(() => expect(screen.getByText(/2. today/)).toBeTruthy());
    fireEvent.click(screen.getByText(/2. today/));
    await waitFor(() => expect(api.respondAttention).toHaveBeenCalledWith('att_1', '2'));
  });
});
