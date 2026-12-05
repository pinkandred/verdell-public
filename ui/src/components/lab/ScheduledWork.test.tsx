import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { verdellApi, type ScheduledWork } from '../../lib/api';
import { ScheduledWorkList } from './LabShell';

vi.mock('../../lib/api', () => ({
  VerdellApiError: class extends Error {},
  verdellApi: { unattended: vi.fn(), changeUnattended: vi.fn(), patchSchedule: vi.fn(), deleteSchedule: vi.fn() },
}));

const base = { project: { id: 'prj_1', name: 'shop' }, system: 'lab', when: '', next_at: 0, waiting_on: '', action: 'check',
  scope: 'Check and report only; nothing is changed', repeats: '', if_it_fails: 'Tell you', last_result: '', last_run_at: 0, runs: 0 };
const items: ScheduledWork[] = [
  { ...base, id: 'una_1', kind: 'unattended', words: 'Run the tests tonight', state: 'active', next: 'tonight at 10 PM', controls: ['pause', 'cancel'] },
  { ...base, id: 'sch_1', kind: 'cron', words: 'Morning brief', state: 'paused', next: '', controls: ['resume', 'cancel'] },
];
afterEach(() => cleanup());

describe('Scheduled', () => {
  it('lists both schedulers once and sends each control to its own scheduler', async () => {
    vi.mocked(verdellApi.unattended).mockResolvedValue({ scheduled: items, settings: { enabled: true, continue_approved: true } });
    const run = vi.fn(async (fn: () => Promise<unknown>) => { await fn(); });
    render(<ScheduledWorkList projectId="prj_1" onChange={run} />);
    expect(await screen.findByText('Run the tests tonight')).toBeTruthy();
    expect(screen.getAllByText('Morning brief')).toHaveLength(1);
    fireEvent.click(screen.getByText('Morning brief'));
    fireEvent.click(screen.getByRole('button', { name: 'Resume' }));
    await waitFor(() => expect(verdellApi.patchSchedule).toHaveBeenCalledWith('sch_1', { paused: false }));
    fireEvent.click(screen.getAllByRole('button', { name: 'Cancel' })[1]);
    await waitFor(() => expect(verdellApi.deleteSchedule).toHaveBeenCalledWith('sch_1'));
    fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
    await waitFor(() => expect(verdellApi.changeUnattended).toHaveBeenCalledWith('una_1', 'pause'));
    expect(screen.queryAllByRole('button', { name: 'Pause' })).toHaveLength(1);  // no faked pause on a paused job
  });
});
