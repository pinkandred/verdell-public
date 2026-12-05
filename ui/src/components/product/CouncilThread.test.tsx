import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { CouncilThread, councilLines } from './CouncilThread';
import { CouncilRecord, ProductMember } from '../../lib/api';

const members = [
  { id: 'mara', name: 'Mara', role: 'Engineer' },
  { id: 'june', name: 'June', role: 'Visual specialist' },
] as ProductMember[];
const now = () => Date.now() / 1000;
const round = (id: string, question: string, created_at: number, messages: CouncilRecord['messages'], status = 'complete'): CouncilRecord => ({
  id, project_id: 'shadow', chapter_id: '', job_id: '', question, status, recommendation: '', created_at, updated_at: created_at,
  participants: [{ agent_id: 'mara', name: 'Mara' }, { agent_id: 'june', name: 'June' }], messages,
});
const said = (id: string, speaker: string, body: string, kind = 'perspective') => ({ id, agent_id: '', speaker, body, kind, created_at: 0 });
const first = round('c1', 'Warm or cold shadows?', now() - 100, [
  said('m1', 'Mara', 'Cold reads better at night.'), said('m2', 'June', 'Warm, for the mood.'), said('m3', 'Verdell', 'Go warm.', 'recommendation')]);
const second = round('c2', 'What about the menus?', now() - 50, [
  said('m4', 'Mara', 'Keep menus flat.'), said('m5', 'June', 'Paper textures.'), said('m6', 'Verdell', 'Paper, sparingly.', 'recommendation')]);

/** happy-dom does no layout; give the thread the geometry a real one would have. */
function geometry(el: HTMLElement, box: { scrollHeight: number; clientHeight: number }) {
  Object.defineProperty(el, 'scrollHeight', { configurable: true, get: () => box.scrollHeight });
  Object.defineProperty(el, 'clientHeight', { configurable: true, get: () => box.clientHeight });
}
const texts = () => within(screen.getByRole('list', { name: 'Council messages' })).getAllByRole('listitem').map(li => li.querySelector('p')!.textContent);

beforeEach(() => { vi.stubGlobal('navigator', { clipboard: { writeText: vi.fn().mockResolvedValue(undefined) } }); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('Council thread', () => {
  it('reads every round oldest first, whatever order the daemon lists them in', () => {
    render(<CouncilThread councils={[second, first]} members={members} blocked="" onSend={vi.fn()} />);
    expect(texts()).toEqual(['Warm or cold shadows?', 'Cold reads better at night.', 'Warm, for the mood.', 'Go warm.',
      'What about the menus?', 'Keep menus flat.', 'Paper textures.', 'Paper, sparingly.']);
  });

  it('renders the chair\'s lists and emphasis as text, never raw asterisks or markup', () => {
    const md = round('c3', 'Scope?', now(), [said('m7', 'Verdell', 'Proceed.\n\n- **Consensus:** keep the frame.\n- <b>Ivo</b> quiet edges.', 'recommendation')]);
    render(<CouncilThread councils={[md]} members={members} blocked="" onSend={vi.fn()} />);
    const chair = within(screen.getByRole('list', { name: 'Council messages' })).getAllByRole('listitem')[1];
    expect(chair.textContent).not.toContain('**');
    expect(chair.querySelector('.lab-text li b')?.textContent).toBe('Consensus:');
    expect(chair.textContent).toContain('<b>Ivo</b> quiet edges.');
  });

  it('names each speaker with their role, and tells Chris apart from the Collective and the chair', () => {
    const lines = councilLines([first], members);
    expect(lines.map(l => [l.speaker, l.role, l.kind])).toEqual([
      ['Chris', '', 'chris'], ['Mara', 'Engineer', 'member'], ['June', 'Visual specialist', 'member'], ['Verdell', 'Chair · recommendation', 'chair']]);
  });

  it('puts the composer after the transcript, outside the scrolling thread', () => {
    render(<CouncilThread councils={[first, second]} members={members} blocked="" onSend={vi.fn()} />);
    const view = screen.getByRole('region', { name: 'Council conversation' });
    const thread = screen.getByTestId('council-thread');
    const composer = screen.getByRole('textbox', { name: 'Message the Council' }).closest('form')!;
    expect(view.lastElementChild).toBe(composer);
    expect(thread.contains(composer)).toBe(false);
    expect(thread.compareDocumentPosition(composer) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('copies only the message text', async () => {
    render(<CouncilThread councils={[first]} members={members} blocked="" onSend={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: "Copy June's message" }));
    await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenCalledWith('Warm, for the mood.'));
    expect(await screen.findByText('Copied')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Copy conversation' }));
    await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenLastCalledWith(
      'Chris:\nWarm or cold shadows?\n\nMara (Engineer):\nCold reads better at night.\n\nJune (Visual specialist):\nWarm, for the mood.\n\nVerdell (Chair · recommendation):\nGo warm.'));
  });

  it('sends on Enter, keeps Shift+Enter as a newline, and shows the words at once', async () => {
    let settle!: () => void;
    const onSend = vi.fn(() => new Promise<void>(resolve => { settle = resolve; }));
    render(<CouncilThread councils={[first]} members={members} blocked="" onSend={onSend} />);
    const box = screen.getByRole('textbox', { name: 'Message the Council' }) as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: 'And the ending?' } });
    fireEvent.keyDown(box, { key: 'Enter', shiftKey: true });
    expect(onSend).not.toHaveBeenCalled();
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(onSend).toHaveBeenCalledWith('And the ending?');
    expect(box.value).toBe('');
    expect(texts().at(-1)).toBe('And the ending?');
    expect(document.activeElement).toBe(box);
    await act(async () => settle());
  });

  it('holds a second send while the Council is still answering, but keeps the transcript and the box usable', () => {
    const answering = round('c2', 'What about the menus?', now(), [said('m4', 'Mara', 'Keep menus flat.')], 'considering');
    const onSend = vi.fn().mockResolvedValue(undefined);
    render(<CouncilThread councils={[first, answering]} members={members} blocked="" onSend={onSend} />);
    expect(screen.getByRole('status').textContent).toContain('June is responding');
    const box = screen.getByRole('textbox', { name: 'Message the Council' }) as HTMLTextAreaElement;
    expect(box.disabled).toBe(false);
    fireEvent.change(box, { target: { value: 'One more thing' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(onSend).not.toHaveBeenCalled();
    expect(box.value).toBe('One more thing');
    expect(screen.getByText('Cold reads better at night.')).toBeTruthy();
  });

  it('does not let a round orphaned by a daemon restart hold the composer forever', () => {
    const orphan = round('c2', 'Lost round', now() - 3 * 3600, [], 'considering');
    render(<CouncilThread councils={[first, orphan]} members={members} blocked="" onSend={vi.fn()} />);
    expect(screen.queryByRole('status')).toBeNull();
    fireEvent.change(screen.getByRole('textbox', { name: 'Message the Council' }), { target: { value: 'Hello' } });
    expect((screen.getByRole('button', { name: /SEND/ }) as HTMLButtonElement).disabled).toBe(false);
  });

  it('gives the words back when the Council could not be convened', async () => {
    const onSend = vi.fn().mockRejectedValue(new Error('no'));
    render(<CouncilThread councils={[]} members={members} blocked="" onSend={onSend} />);
    const box = screen.getByRole('textbox', { name: 'Message the Council' }) as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: 'Is this worth it?' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(box.value).toBe('Is this worth it?'));
    expect(screen.queryByText('Is this worth it?', { selector: 'p' })).toBeNull();
  });

  it('follows new messages at the bottom, but leaves Chris reading when scrolled up', () => {
    const { rerender } = render(<CouncilThread councils={[first]} members={members} blocked="" onSend={vi.fn()} />);
    const thread = screen.getByTestId('council-thread');
    const box = { scrollHeight: 1000, clientHeight: 400 };
    geometry(thread, box);

    // At the bottom: a new answer keeps the view on the newest content.
    thread.scrollTop = 600; fireEvent.scroll(thread);
    box.scrollHeight = 1300;
    const answering = round('c2', 'What about the menus?', now(), [said('m4', 'Mara', 'Keep menus flat.')], 'considering');
    rerender(<CouncilThread councils={[first, answering]} members={members} blocked="" onSend={vi.fn()} />);
    expect(thread.scrollTop).toBe(1300);
    expect(screen.queryByRole('button', { name: 'New messages ↓' })).toBeNull();

    // Scrolled up to read: the next answer does not yank the view away.
    thread.scrollTop = 100; fireEvent.scroll(thread);
    box.scrollHeight = 1600;
    rerender(<CouncilThread councils={[first, second]} members={members} blocked="" onSend={vi.fn()} />);
    expect(thread.scrollTop).toBe(100);
    fireEvent.click(screen.getByRole('button', { name: 'New messages ↓' }));
    expect(thread.scrollTop).toBe(1600);
  });

  it('explains why nothing can be sent without a project or Collective', () => {
    render(<CouncilThread councils={[]} members={[]} blocked="Open a project to talk with its Council." onSend={vi.fn()} />);
    const box = screen.getByRole('textbox', { name: 'Message the Council' }) as HTMLTextAreaElement;
    expect(box.placeholder).toBe('Open a project to talk with its Council.');
    fireEvent.change(box, { target: { value: 'Hi' } });
    expect((screen.getByRole('button', { name: /SEND/ }) as HTMLButtonElement).disabled).toBe(true);
  });
});
