import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { LabShell, SystemSwitch } from './LabShell';
import { verdellApi, LabPulse, LabThread, LabTurn } from '../../lib/api';

vi.mock('../../hooks/useBackend', () => {
  const backend = { connection: 'connected', reportFailure: () => undefined };
  return { useBackend: () => backend };
});
vi.mock('../../lib/api', () => ({
  verdellApi: {
    labProjects: vi.fn(), labPulse: vi.fn(), labThread: vi.fn(), labSend: vi.fn(), labShape: vi.fn(),
    labTurnAction: vi.fn(), labStop: vi.fn(), labCloseSession: vi.fn(), labFolders: vi.fn(), labCreateProject: vi.fn(),
    labTurn: vi.fn(), labBrain: vi.fn(), labRemember: vi.fn(), respondAttention: vi.fn(), projectJoinCollective: vi.fn(), labKeepAgent: vi.fn(), labRoom: vi.fn(), labSayToAgent: vi.fn(),
    materials: vi.fn(), addMaterial: vi.fn(), labUseRecalled: vi.fn(), practice: vi.fn(), editPractice: vi.fn(),
    materialUrl: (m: { urls: { content: string; download: string } }, download = false) => `/api${download ? m.urls.download : m.urls.content}`,
  },
  VerdellApiError: class VerdellApiError extends Error { humanMessage = ''; },
}));

const api = verdellApi as unknown as Record<string, ReturnType<typeof vi.fn>>;
const card = { id: 'p1', name: 'tidewater', folder: '/home/user/Projects/tidewater', languages: ['Python'], status: 'idle', last_active: 1 };
const pulse = (over: Partial<LabPulse> = {}): LabPulse => ({
  project: { id: 'p1', name: 'tidewater', folder: card.folder, stack: { languages: ['Python'], markers: [], notes: [] }, missing: false },
  git: { git: true, branch: 'main', dirty: [], commits: [] }, state: '', threads: [], settled: [], working: null, needs_you: [],
  proposal: null, experiment: null, last_result: null, last_session: null, proof: [{ label: 'Tests', command: 'pytest' }], brain_size: 0,
  model: { automatic: { model: 'gpt-5.6-terra', provider: 'openai-codex' }, chosen: null },
  suggestions: ['Get to know this project and tell me how it fits together'], ...over,
});
const turn = (over: Partial<LabTurn>): LabTurn => ({
  id: 't1', mode: 'act', text: 'fix it', shaped_by: 'verdell', proposal: null, checkpoint: true, state: 'proven',
  created_at: 10, updated_at: 20, changes: {}, proof: {}, context: {}, experiment: null, parent_id: '', evidence: null,
  choice: null, ...over,
});
const thread = (over: Partial<LabThread> = {}): LabThread => ({ messages: [], turns: [], working: null, recalled: [], ...over });

beforeEach(() => {
  vi.clearAllMocks();
  const stored = new Map<string, string>();
  vi.stubGlobal('localStorage', { getItem: (k: string) => stored.get(k) ?? null, setItem: (k: string, v: string) => stored.set(k, v), removeItem: (k: string) => stored.delete(k) });
  Element.prototype.scrollIntoView = vi.fn();
  api.labProjects.mockResolvedValue([card]);
  api.labPulse.mockResolvedValue(pulse());
  api.labThread.mockResolvedValue(thread());
  api.labSend.mockResolvedValue({});
  api.labShape.mockResolvedValue({ mode: 'propose', reason: 'a substantial change' });
  api.labTurnAction.mockResolvedValue({});
  api.labFolders.mockResolvedValue([]);
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('LAB', () => {
  it('opens on the project pulse and sends a suggestion as a message', async () => {
    render(<LabShell system="LAB" onSystem={() => undefined} />);
    const suggestion = await screen.findByRole('button', { name: /Get to know this project/ });
    expect(screen.getByText(/main · clean/)).toBeTruthy();
    fireEvent.click(suggestion);
    await waitFor(() => expect(api.labSend).toHaveBeenCalledWith('p1', 'Get to know this project and tell me how it fits together', '', []));
  });

  it('says what sending will do before it is sent, and lets you choose otherwise', async () => {
    render(<LabShell system="LAB" onSystem={() => undefined} />);
    const box = await screen.findByLabelText('Message Verdell');
    fireEvent.change(box, { target: { value: 'implement currency formatting everywhere' } });
    expect(await screen.findByText('Verdell will say how it plans to do it first.')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Do it' }));
    expect(screen.getByText('Verdell will do it now, with a checkpoint, then prove it.')).toBeTruthy();
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(api.labSend).toHaveBeenCalledWith('p1', 'implement currency formatting everywhere', 'act', []));
  });

  it('shows a proposal that can be approved, and the composer then adjusts it', async () => {
    const proposed = turn({ mode: 'propose', state: 'proposed', proposal: {
      title: 'Currency formatting', summary: 'Prices print with `currency`.', approach: ['Add format_price()'], touches: ['price.py'],
      leaves_alone: [], proof: ['pytest'], risks: [], size: 'medium', note: '' } });
    api.labPulse.mockResolvedValue(pulse({ proposal: proposed }));
    api.labThread.mockResolvedValue(thread({ turns: [proposed] }));
    render(<LabShell system="LAB" onSystem={() => undefined} />);
    expect(await screen.findByText('Currency formatting')).toBeTruthy();
    expect(screen.getByText('currency').tagName).toBe('CODE');
    expect(screen.getByPlaceholderText('Go ahead, or adjust…')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /Go ahead/ }));
    await waitFor(() => expect(api.labTurnAction).toHaveBeenCalledWith('t1', 'approve'));
  });

  it('shows a proven result with its files and can put it back', async () => {
    const done = turn({ changes: { files: [{ path: 'price.py', added: 3, removed: 1, binary: false }] },
      proof: { passed: true, results: [{ label: 'Tests', command: 'pytest', passed: true, exit_code: 0, seconds: 1.2, output: '', timed_out: false }] } });
    api.labThread.mockResolvedValue(thread({ turns: [done], messages: [{ id: 'm1', role: 'user', content: 'fix it', at: 10.1 }] }));
    render(<LabShell system="LAB" onSystem={() => undefined} />);
    expect(await screen.findByText('Done and proven')).toBeTruthy();
    expect(screen.getByText('price.py')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /Put it back/ }));
    await waitFor(() => expect(api.labTurnAction).toHaveBeenCalledWith('t1', 'undo'));
  });

  it('marks a question as thinking, where nothing changes', async () => {
    api.labThread.mockResolvedValue(thread({ turns: [turn({ mode: 'think', state: 'answered' })] }));
    render(<LabShell system="LAB" onSystem={() => undefined} />);
    expect(await screen.findByText(/Thinking · nothing will change/)).toBeTruthy();
    expect(screen.queryByText('Done and proven')).toBeNull();
  });

  it('shows an open experiment as one action: keep it, show me, or set it aside', async () => {
    const tried = turn({ mode: 'try', state: 'proven', experiment: 'open', text: 'try a sticky header',
      changes: { files: [{ path: 'ui/Header.tsx', added: 4, removed: 1, binary: false }] } });
    api.labPulse.mockResolvedValue(pulse({ experiment: tried }));
    api.labThread.mockResolvedValue(thread({ turns: [tried] }));
    render(<LabShell system="LAB" onSystem={() => undefined} />);
    expect(await screen.findByText('Tried and proven in the copy')).toBeTruthy();
    expect(screen.getByText(/Trying it in a separate copy/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Put it back/ })).toBeNull();
    expect(screen.getByPlaceholderText('Keep going, keep it, or set it aside…')).toBeTruthy();
    fireEvent.click(screen.getAllByRole('button', { name: /Keep it/ })[0]);
    await waitFor(() => expect(api.labTurnAction).toHaveBeenCalledWith('t1', 'keep'));
  });

  it('shows evidence: the verdict and what was seen', async () => {
    const shown = turn({ mode: 'show', state: 'shown', evidence: { verdict: 'Shown: the header stays on scroll', shown: true,
      artifacts: [{ id: 'art_1', title: 'Header after scrolling', media_type: 'image/png', kind: 'image' }] } });
    api.labThread.mockResolvedValue(thread({ turns: [shown] }));
    (api as Record<string, unknown>).libraryContentUrl = (p: string, f: string) => `/api/v1/projects/${p}/library/${f}/content`;
    render(<LabShell system="LAB" onSystem={() => undefined} />);
    expect(await screen.findByText('Shown: the header stays on scroll')).toBeTruthy();
    expect((screen.getByAltText('Header after scrolling') as HTMLImageElement).src).toContain('/v1/materials/art_1/content');
  });

  it('offers Try it first on a proposal and Show me on a result', async () => {
    const proposed = turn({ id: 't2', mode: 'propose', state: 'proposed', proposal: { title: 'Sticky header', summary: 's',
      approach: ['a'], touches: [], leaves_alone: [], proof: [], risks: [], size: 'small', note: '' } });
    const done = turn({ changes: { files: [{ path: 'a.py', added: 1, removed: 0, binary: false }] }, proof: { passed: true, results: [] } });
    api.labThread.mockResolvedValue(thread({ turns: [done, proposed] }));
    render(<LabShell system="LAB" onSystem={() => undefined} />);
    fireEvent.click(await screen.findByRole('button', { name: /Try it first/ }));
    await waitFor(() => expect(api.labTurnAction).toHaveBeenCalledWith('t2', 'try'));
    fireEvent.click(screen.getByRole('button', { name: /Show me/ }));
    await waitFor(() => expect(api.labTurnAction).toHaveBeenCalledWith('t1', 'show'));
  });

  it('takes the same project to the Collective', async () => {
    api.projectJoinCollective.mockResolvedValue({ systems: ['collective', 'lab'] });
    const onMove = vi.fn();
    render(<LabShell system="LAB" onSystem={() => undefined} onMove={onMove} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Open in Collective' }));
    await waitFor(() => expect(onMove).toHaveBeenCalledWith('COLLECTIVE', 'p1'));
    expect(api.projectJoinCollective).toHaveBeenCalledWith('p1');
  });

  it('keeps the multi-agent machinery out of sight: a review is one line', async () => {
    const done = turn({ changes: { files: [{ path: 'a.py', added: 1, removed: 0, binary: false }],
      review: { by: 'opus', approved: false, fixed: true, findings: 2 } }, proof: { passed: true, results: [] },
      context: { team: { kind: 'review', names: [] } },
      agents: [{ id: 'g1', role: 'reviewer', label: 'opus', model: 'opus', account: 'claude-code', state: 'done', report: 'Changes needed: 2', created_at: 1, updated_at: 2, outcome: {} }] });
    api.labThread.mockResolvedValue(thread({ turns: [done] }));
    api.labRoom.mockResolvedValue({ turn: done, team: { kind: 'review', names: [] }, lead: null, agents: done.agents });
    render(<LabShell system="LAB" onSystem={() => undefined} />);
    expect(await screen.findByText('Reviewed by opus: 2 findings addressed')).toBeTruthy();
    expect(screen.queryByText('Changes needed: 2')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Agent Room' }));
    expect(await screen.findByText('Changes needed: 2')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Say to opus'), { target: { value: 'why?' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send to opus' }));
    await waitFor(() => expect(api.labSayToAgent).toHaveBeenCalledWith('g1', 'why?'));
  });

  it('shows two approaches side by side and keeps the chosen one', async () => {
    const agent = (id: string, model: string) => ({ id, role: 'contender' as const, label: model, model, account: 'x', state: 'proven',
      report: `${model} used a grid`, created_at: 1, updated_at: 2, outcome: { files: [{ path: 'a.css', added: 3, removed: 1, binary: false }] } });
    const contest = turn({ mode: 'try', state: 'contest_ready', experiment: 'open', context: { team: { kind: 'contest', names: [] } },
      agents: [agent('g1', 'opus'), agent('g2', 'deepseek-chat')] });
    api.labPulse.mockResolvedValue(pulse({ experiment: contest }));
    api.labThread.mockResolvedValue(thread({ turns: [contest] }));
    api.labKeepAgent.mockResolvedValue({ turn: contest });
    render(<LabShell system="LAB" onSystem={() => undefined} />);
    const keeps = await screen.findAllByRole('button', { name: /Keep this one/ });
    expect(keeps).toHaveLength(2);
    fireEvent.click(keeps[1]);
    await waitFor(() => expect(api.labKeepAgent).toHaveBeenCalledWith('t1', 'g2'));
  });

  it('shows a direction a member settled with the coding agent, and the member in the room as themselves', async () => {
    const settled = turn({ id: 't3', mode: 'propose', state: 'proposed', context: { team: { kind: 'together', names: [], stage: 'proposed' } },
      proposal: { title: 'Engraved brass price', summary: 's', approach: ['a'], touches: [], leaves_alone: [], proof: [], risks: [], size: 'small', note: '',
        team: { settled_by: 'Iris Vale', with: 'haiku', direction: 'Settled direction: engraved serif numerals on warm brass.' } },
      agents: [{ id: 'g1', role: 'designer', label: 'Iris Vale · concept artist', model: '', account: '', state: 'done', report: 'Settled direction: engraved',
        created_at: 1, updated_at: 2, outcome: { rounds: [{ stage: 'reading', text: 'Warm brass.' }, { stage: 'settling', text: 'Settled direction: engraved' }] } }] });
    api.labPulse.mockResolvedValue(pulse({ proposal: settled }));
    api.labThread.mockResolvedValue(thread({ turns: [settled] }));
    api.labRoom.mockResolvedValue({ turn: settled, team: { kind: 'together', names: [] }, lead: null, agents: settled.agents });
    render(<LabShell system="LAB" onSystem={() => undefined} />);
    expect(await screen.findByText('SETTLED BY IRIS VALE WITH HAIKU')).toBeTruthy();
  });

  it('shows a member speaking as themselves, and says who will answer before sending', async () => {
    api.labThread.mockResolvedValue(thread({
      turns: [turn({ mode: 'think', state: 'answered', context: { specialist: { member_id: 'm', name: 'Iris Vale', role: 'concept artist', craft: '' } } })],
      messages: [{ id: 'm1', role: 'user', content: 'Iris, the header?', at: 10.1 }, { id: 'm2', role: 'assistant', content: 'Make it an engraving.', at: 12, author: 'Iris Vale' }] }));
    api.labShape.mockResolvedValue({ mode: 'think', reason: 'Iris Vale answers as Iris; nothing changes', to: 'Iris Vale', builds: false });
    render(<LabShell system="LAB" onSystem={() => undefined} />);
    expect(await screen.findByText('Iris Vale · concept artist · a consultation, nothing changes')).toBeTruthy();
    expect(screen.getAllByText('Iris Vale').length).toBeGreaterThan(0);
    fireEvent.change(screen.getByLabelText('Message Verdell'), { target: { value: 'Iris, and the footer?' } });
    expect(await screen.findByText('Iris Vale answers as Iris; nothing changes.')).toBeTruthy();
    expect(api.labShape).toHaveBeenCalledWith('Iris, and the footer?', expect.anything(), 'p1');
  });

  it('holds back changes outside a member craft until Chris says otherwise', async () => {
    const built = turn({ mode: 'try', state: 'proven', experiment: 'open',
      context: { specialist: { member_id: 'm', name: 'Ivo Mercer', role: 'director', craft: 'Godot 2D Gameplay Engineer' },
        scope: { craft_name: 'Godot 2D Gameplay Engineer', covers: 'gameplay', writes: ['*.gd'] } },
      changes: { files: [{ path: 'player.gd', added: 2, removed: 1, binary: false }], outside_scope: ['README.md'], scope_checked: true } });
    api.labThread.mockResolvedValue(thread({ turns: [built] }));
    (api as Record<string, unknown>).labKeepAnyway = vi.fn().mockResolvedValue({ turn: built });
    render(<LabShell system="LAB" onSystem={() => undefined} />);
    expect(await screen.findByText(/Changed files outside the Godot 2D Gameplay Engineer: README.md/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Keep it anyway' }));
    await waitFor(() => expect((api as Record<string, ReturnType<typeof vi.fn>>).labKeepAnyway).toHaveBeenCalledWith('t1'));
  });

  it('attaches a dropped file as project material and names it when sending', async () => {
    const photo = { id: 'art_p', name: 'harbour_sketch.png', family: 'image', role: 'reference', state: 'current', media_type: 'image/png',
      urls: { self: '/v1/materials/art_p', content: '/v1/materials/art_p/content', download: '/v1/materials/art_p/content?download=1' } };
    api.addMaterial.mockResolvedValue(photo);
    api.labShape.mockResolvedValue({ mode: 'think', reason: 'Iris Vale answers as Iris; nothing changes', to: 'Iris Vale' });
    render(<LabShell system="LAB" onSystem={() => undefined} />);
    const box = await screen.findByLabelText('Message Verdell');
    const file = new File([new Uint8Array([137, 80, 78, 71])], 'harbour_sketch.png', { type: 'image/png' });
    fireEvent.drop(box.closest('main')!, { dataTransfer: { files: [file], types: ['Files'] } });
    await waitFor(() => expect(api.addMaterial).toHaveBeenCalledWith('p1', file, 'harbour_sketch.png', { system: 'lab' }));
    expect(await screen.findByRole('link', { name: /Open harbour_sketch.png/ })).toBeTruthy();
    fireEvent.change(box, { target: { value: 'Iris, what do you think of this?' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(api.labSend).toHaveBeenCalledWith('p1', 'Iris, what do you think of this?', '', ['art_p']));
  });

  it('shows what was attached to a message, and attaches from the project without paths', async () => {
    const glb = { id: 'art_g', name: 'lantern.glb', family: 'model', role: 'asset', state: 'current', media_type: 'model/gltf-binary',
      by: { id: 'human:chris', name: 'Chris', kind: 'person' }, created_at: Date.now() / 1000,
      urls: { self: '/v1/materials/art_g', content: '/v1/materials/art_g/content', download: '/v1/materials/art_g/content?download=1' } };
    api.labThread.mockResolvedValue(thread({ messages: [{ id: 'm1', role: 'user', content: 'Give this GLB to Ivo', at: 1, materials: [glb as never] }] }));
    api.materials.mockResolvedValue({ materials: [glb], next: null });
    render(<LabShell system="LAB" onSystem={() => undefined} />);
    expect((await screen.findByRole('link', { name: /Open lantern.glb/ }) as HTMLAnchorElement).href).toContain('/v1/materials/art_g/content');
    expect(screen.getByRole('link', { name: 'Download lantern.glb' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'From the project…' }));
    fireEvent.click(await screen.findByRole('button', { name: /lantern.glb/ }));
    const box = screen.getByLabelText('Message Verdell');
    fireEvent.change(box, { target: { value: 'Ivo, put this in the scene' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(api.labSend).toHaveBeenCalledWith('p1', 'Ivo, put this in the scene', '', ['art_g']));
  });

  it('brings a remembered file back into the session', async () => {
    api.labRemember.mockResolvedValue({ query: '', results: [], materials: [{ id: 'art_w', name: 'walk_anchor.png', family: 'image', role: 'reference',
      state: 'accepted', media_type: 'image/png', by: { id: 'human:chris', name: 'Chris', kind: 'person' }, created_at: 1,
      memories: ['walk_anchor.png is the accepted movement reference.'],
      urls: { self: '/v1/materials/art_w', content: '/v1/materials/art_w/content', download: '/v1/materials/art_w/content?download=1' } }] });
    api.labUseRecalled.mockResolvedValue({ recalled: [], attached: [] });
    render(<LabShell system="LAB" onSystem={() => undefined} />);
    fireEvent.click(await screen.findByRole('button', { name: /Remember/ }));
    expect(await screen.findByText('walk_anchor.png is the accepted movement reference.')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Bring it into this session' }));
    await waitFor(() => expect(api.labUseRecalled).toHaveBeenCalledWith('p1', [], ['art_w']));
  });

  it('shows practices in the Brain: the method, what not to do, evidence, and quiet actions', async () => {
    const method = { id: 'prc_1', kind: 'method', title: 'Schema migrations as one reversible change', status: 'active',
      body: { method: 'Write the up and down steps together; run the round trip on a copy.', applies_when: 'any schema migration', avoid: [] },
      triggers: ['schema migration'], strength: ['accepted by Chris'], evidence: [{ kind: 'review', verdict: 'Accepted by Chris', passed: true }],
      materials: [], source: { by: 'acceptance' }, pinned: false, replaces: '', replaced_by: '', related: {}, created_at: 1, updated_at: 1 };
    const dont = { ...method, id: 'prc_2', kind: 'avoid', title: 'Do not: separate up and down migrations', related: { replacement: 'prc_1' },
      body: { method: 'Instead…', avoid: [{ do_not: 'write the up and down steps as separate migrations', because: 'the down step no longer matched the up step' }] } };
    api.labBrain = vi.fn().mockResolvedValue({ active: [], history: [], sessions: [], kinds: [], practices: [method, dont] });
    (api as Record<string, unknown>).labModel = vi.fn().mockResolvedValue({ automatic: { model: '' }, chosen: null, options: [] });
    api.practice.mockResolvedValue({ ...method, history: [] });
    api.editPractice.mockResolvedValue(method);
    api.labPulse.mockResolvedValue(pulse({ brain_size: 2 }));
    render(<LabShell system="LAB" onSystem={() => undefined} />);
    fireEvent.click(await screen.findByRole('button', { name: /^Brain/ }));
    expect(await screen.findByText('Schema migrations as one reversible change')).toBeTruthy();
    expect(screen.queryByText('Do not: separate up and down migrations')).toBeNull();  // the do-not lives inside its method
    expect(screen.getByText(/write the up and down steps as separate migrations/)).toBeTruthy();
    expect(screen.getByText(/From work you accepted/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Set aside' }));
    await waitFor(() => expect(api.editPractice).toHaveBeenCalledWith('prc_1', { status: 'demoted' }));
  });

  it('brings a practice back through Remember', async () => {
    api.labRemember.mockResolvedValue({ query: '', results: [], materials: [], practices: [{ id: 'prc_1', kind: 'method',
      title: 'Schema migrations as one reversible change', body: { method: 'Write the up and down steps together.' },
      strength: ['accepted by Chris'], evidence: [], materials: [], source: {}, triggers: [], status: 'active', pinned: false,
      replaces: '', replaced_by: '', related: {}, created_at: 1, updated_at: 1 }] });
    api.labUseRecalled.mockResolvedValue({ recalled: [], attached: [] });
    render(<LabShell system="LAB" onSystem={() => undefined} />);
    fireEvent.click(await screen.findByRole('button', { name: /Remember/ }));
    expect(await screen.findByText('Schema migrations as one reversible change')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Use now' }));
    await waitFor(() => expect(api.labUseRecalled).toHaveBeenCalledWith('p1', [expect.stringContaining('Proven practice')]));
  });

  it('switches between the two working systems', () => {
    const onChange = vi.fn();
    render(<SystemSwitch system="COLLECTIVE" onChange={onChange} />);
    fireEvent.click(screen.getByRole('tab', { name: 'LAB' }));
    expect(onChange).toHaveBeenCalledWith('LAB');
  });
});
