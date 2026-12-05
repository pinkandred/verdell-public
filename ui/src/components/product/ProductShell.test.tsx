import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { ProductShell, StudioBoundary, mergeAutonomy } from './ProductShell';
import { verdellApi, ProductProject, ProductProposal } from '../../lib/api';

// `vi.mock` factories are hoisted above every const in this file, so anything
// they need is built inside them. A factory closing over a later declaration
// hits its temporal dead zone, and the suite hangs rather than failing.
vi.mock('../../hooks/useBackend', () => {
  const backend = {
    connection: 'connected',
    agents: [
      { id: 'mara', name: 'Mara', model: 'deepseek-chat', provider: { id: 'deepseek', label: 'DeepSeek' } },
      { id: 'june', name: 'June', model: '', provider: null },
    ],
    providers: [
      { id: 'deepseek', label: 'DeepSeek', family: 'deepseek', enabled: true, credential_required: true, credential_present: true },
      { id: 'local', label: 'Local Ollama', family: 'ollama', enabled: true, credential_required: false, credential_present: true },
    ],
    capabilities: [],
    planningAgent: '',
    maxOutputTokens: 8192,
    globalAutonomyProfile: 'balanced',
    globalAutonomyCustom: {},
    machineModel: '',
    error: null,
    refresh: () => undefined,
    reportFailure: () => undefined,
    reportSuccess: () => undefined,
  };
  // One stable object, so a re-render is not a new backend every time.
  return { useBackend: () => backend };
});
// The real lexicon, so these tests assert the words a person actually reads.
vi.mock('../../services/presentation', async () => {
  const lexicon = await vi.importActual<typeof import('../../lib/lexicon')>('../../lib/lexicon');
  return {
    PresentationService: { setSettings: vi.fn() },
    usePresentation: () => ({ t: (key: string, fallback?: string) => lexicon.t(key, 'verdell', fallback) }),
  };
});
vi.mock('../../lib/api', () => ({ verdellApi: { productProjects: vi.fn(), productSession: vi.fn(), productMessage: vi.fn(), approveProduct: vi.fn(), rerollProduct: vi.fn(), deferProduct: vi.fn(), decideConcept: vi.fn(), productAttention: vi.fn(), uploadLibraryFile: vi.fn(), addMaterial: vi.fn(), materials: vi.fn(), materialUrl: (m: { urls: { content: string } }) => `/api${m.urls.content}`, productReference: vi.fn(), contributeReference: vi.fn(), productDrafts: vi.fn(), referenceImageUrl: (s: string, a: string) => `/api/v1/product/references/${s}/${a}/content`, libraryContentUrl: (p: string, f: string) => `/api/v1/projects/${p}/library/${f}/content`, listRoutes: vi.fn(), listIntegrations: vi.fn(), effectiveRoute: vi.fn(), listProviderModels: vi.fn(), setRoute: vi.fn(), clearRoute: vi.fn(), updateProvider: vi.fn(), putIntegrationCredential: vi.fn(), deleteIntegrationCredential: vi.fn(), putProviderCredential: vi.fn(), deleteProviderCredential: vi.fn(), createProvider: vi.fn(), deleteProvider: vi.fn(), putAutonomy: vi.fn(), patchSettings: vi.fn(), updateAgent: vi.fn(), startConversation: vi.fn(), listMessages: vi.fn(), sendTurn: vi.fn(), createCouncil: vi.fn(), productStudio: vi.fn(), stopWork: vi.fn(), guideWork: vi.fn(), runPiece: vi.fn(), handOver: vi.fn(), respondAttention: vi.fn(), reviewArtifact: vi.fn(), markArtifact: vi.fn(), addProjectCanon: vi.fn(), listSchedules: vi.fn(), patchSchedule: vi.fn(), deleteSchedule: vi.fn(), runSchedule: vi.fn(), connections: vi.fn(), environment: vi.fn(), listCapabilities: vi.fn(), addConnection: vi.fn(), removeConnection: vi.fn(), setEnvironment: vi.fn(), addFolder: vi.fn(), removeFolder: vi.fn(), production: vi.fn(), setProduction: vi.fn(), godotEditor: vi.fn(), artifactVersions: vi.fn(), seeing: vi.fn(), setMemberCraft: vi.fn(), projectFocus: vi.fn(), interaction: vi.fn(), putInteraction: vi.fn(), clearProjectInteraction: vi.fn() },
  VerdellApiError: class VerdellApiError extends Error { humanMessage = ''; },
  // Real constants, not doubles: the panels iterate them, and a mock that
  // omitted them made every routing surface throw inside its error boundary.
  ROUTE_ROLES: ['conversation', 'planning', 'worker', 'reviewer', 'deliverable_review'],
  ORCHESTRATION_ROLES: ['planning', 'worker', 'reviewer', 'deliverable_review'],
}));

const draft: ProductProposal = { id: 'proposal-1', project_id: '', name: 'Shadow Play', objective: 'Make a shadow puzzle game', status: 'draft', approach: 'I will coordinate the work.', collective: [
  { id: 'mara', name: 'Mara', role: 'Engineer', specialty: 'Godot', personality: 'Skeptical', reason: 'Build the controller' },
  { id: 'june', name: 'June', role: 'Visual specialist', specialty: 'Animation', personality: 'Experimental', reason: 'Design the art' },
], phases: [{ title: 'Playable movement', outcome: 'Create the first character controller' }] };
const project: ProductProject = { id: 'shadow', name: 'Shadow Play', objective: draft.objective, status: 'active', collective: draft.collective, workbench: [{ id: 'movement', title: 'Playable movement', description: 'Building the controller', status: 'active', summary: '', collaborators: ['mara'], file_ids: [] }], active: [{ name: 'Mara', detail: 'Building the controller' }], needs_you: [], recent: [], files: [], deliverables: [], councils: [] };

beforeEach(() => {
  vi.clearAllMocks();
  const stored = new Map<string, string>();
  // A first visit now begins in a studio of its own. These tests pin the door
  // session so their assertions name a session rather than a fresh identifier.
  stored.set('verdell-product-session', 'front-door');
  vi.stubGlobal('localStorage', { getItem: (k: string) => stored.get(k) || null, setItem: (k: string, v: string) => stored.set(k, v) });
  Element.prototype.scrollIntoView = vi.fn();
  vi.mocked(verdellApi.productProjects).mockResolvedValue([]);
  vi.mocked(verdellApi.productDrafts).mockResolvedValue([]);
  vi.mocked(verdellApi.projectFocus).mockResolvedValue({ next: null, later: [], waiting: 0, objective: null, recovery: null, adhd_mode: false });
  vi.mocked(verdellApi.interaction).mockResolvedValue({ global: {}, override: {}, effective: { instruction: '', adhd_mode: false }, overridden: [], dimensions: { length: ['concise', 'balanced', 'detailed'], tone: ['restrained', 'warm', 'playful'], formality: ['casual', 'neutral', 'formal'], candor: ['gentle', 'direct', 'challenging'], initiative: ['reactive', 'balanced', 'proactive'] }, presets: {} });
  vi.mocked(verdellApi.productStudio).mockResolvedValue({ active: [], needs_you: [], recent: [], schedules: [], files: [] });
  vi.mocked(verdellApi.listCapabilities).mockResolvedValue([]);
  vi.mocked(verdellApi.connections).mockResolvedValue({ mcp_available: true, servers: [] });
  vi.mocked(verdellApi.environment).mockResolvedValue({ backend: 'local', image: '', max_parallel: 2, folders: [] });
  vi.mocked(verdellApi.productSession).mockResolvedValue({ proposal: null, messages: [] });
  vi.mocked(verdellApi.listRoutes).mockResolvedValue([]);
  vi.mocked(verdellApi.listIntegrations).mockResolvedValue([]);
  vi.mocked(verdellApi.listProviderModels).mockResolvedValue([]);
  vi.mocked(verdellApi.effectiveRoute).mockResolvedValue({
    role: 'worker', considered: [],
    resolved: { account: 'local', model: 'qwen3.8:27b', origin: 'global_default', fallback: '' },
  });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('canonical product shell', () => {
  it('keeps work that stopped out of NEEDS YOU while still showing it', async () => {
    // The Saltmarsh run put six mechanical execution failures under "The
    // Collective needs your input". None of them contained a question, and the
    // user became the project manager the moment autonomy started. The daemon
    // now says which items are genuinely waiting on a person; this is the half
    // of that rule the reader actually sees.
    const asks = { id: 'hand-art', kind: 'hand', title: 'Art direction', detail: 'Warm or cold?', needs_user: true, category: 'decision_required' };
    const stopped = { id: 'blocked', kind: 'blocked', title: 'Work needs another approach', detail: 'Nobody here can run a game engine.', needs_user: false, category: 'blocked' };
    const waiting = { ...project, status: 'needs_user', active: [], needs_you: [asks, stopped] };
    localStorage.setItem('verdell-product-project', project.id);
    vi.mocked(verdellApi.productProjects).mockResolvedValue([waiting]);
    render(<ProductShell />);

    const needsYou = (await screen.findByText(/NEEDS YOU/)).closest('section') as HTMLElement;
    expect(within(needsYou).getByText('Art direction')).toBeTruthy();
    expect(within(needsYou).queryByText('Work needs another approach')).toBeNull();
    expect(needsYou.getAttribute('data-attention')).toBe('true');

    const stoppedSection = screen.getByText(/STOPPED/).closest('section') as HTMLElement;
    expect(within(stoppedSection).getByText('Work needs another approach')).toBeTruthy();
  });

  it('reads an older daemon that does not classify its items as asking for you', async () => {
    const hand = { id: 'hand-art', kind: 'hand', title: 'Art direction', detail: 'Warm or cold?' };
    const waiting = { ...project, status: 'needs_user', active: [], needs_you: [hand] };
    localStorage.setItem('verdell-product-project', project.id);
    vi.mocked(verdellApi.productProjects).mockResolvedValue([waiting]);
    render(<ProductShell />);

    const needsYou = (await screen.findByText(/NEEDS YOU/)).closest('section') as HTMLElement;
    expect(within(needsYou).getByText('Art direction')).toBeTruthy();
    expect(screen.queryByText(/STOPPED/)).toBeNull();
  });

  it('reviews supporting work and the linked recommendation before continuing a decision', async () => {
    const hand = { id: 'hand-art', kind: 'hand', title: 'Art direction', detail: 'Warm shadows or cold silhouettes?', council_id: 'art' };
    const council = { id: 'art', project_id: project.id, chapter_id: '', job_id: '', question: 'Art direction', status: 'complete', recommendation: 'Warm shadows support the intended mood', created_at: 1, updated_at: 1, participants: [], messages: [] };
    const waiting = { ...project, status: 'needs_user', active: [], needs_you: [hand], councils: [{ ...council, id: 'later', recommendation: 'Unrelated recommendation' }, council] };
    localStorage.setItem('verdell-product-project', project.id);
    vi.mocked(verdellApi.productProjects).mockResolvedValue([waiting]);
    render(<ProductShell />);
    fireEvent.click(await screen.findByRole('button', { name: 'Review' }));
    let dialog = screen.getByRole('dialog', { name: 'Art direction' });
    expect(within(dialog).getByText(council.recommendation)).toBeTruthy();
    expect(within(dialog).queryByText('Unrelated recommendation')).toBeNull();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Review supporting work' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByText('Workbench')).toBeTruthy();
    expect(verdellApi.productAttention).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Review' }));
    dialog = screen.getByRole('dialog', { name: 'Art direction' });
    vi.mocked(verdellApi.respondAttention).mockResolvedValue({ ok: true });
    vi.mocked(verdellApi.productProjects).mockResolvedValue([project]);
    fireEvent.change(within(dialog).getByRole('textbox', { name: 'Your decision' }), { target: { value: 'Use warm shadows' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Continue with this direction' }));
    await waitFor(() => expect(verdellApi.respondAttention).toHaveBeenCalledWith(hand.id, 'Use warm shadows'));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(screen.getByText('● Mara')).toBeTruthy();
  });

  it('offers a proposed Canon entry its whole text and two plain answers', async () => {
    const entry = { id: 'att_canon', kind: 'canon', title: 'Make Canon: The harbour look', detail: 'First line.\nSecond line.', needs_user: true };
    const waiting = { ...project, status: 'needs_user', active: [], needs_you: [entry] };
    localStorage.setItem('verdell-product-project', project.id);
    vi.mocked(verdellApi.productProjects).mockResolvedValue([waiting]);
    vi.mocked(verdellApi.respondAttention).mockResolvedValue({ ok: true });
    render(<ProductShell />);
    fireEvent.click(await screen.findByRole('button', { name: 'Review' }));
    const dialog = screen.getByRole('dialog', { name: entry.title });
    expect(dialog.querySelector('pre')?.textContent).toBe(entry.detail);
    expect(within(dialog).queryByRole('textbox')).toBeNull();
    expect(within(dialog).getByRole('button', { name: 'Do not accept' })).toBeTruthy();
    fireEvent.click(within(dialog).getByRole('button', { name: /^Accept as / }));
    await waitFor(() => expect(verdellApi.respondAttention).toHaveBeenCalledWith(entry.id, 'accept'));
  });

  it('files an attached reference as project material at once and names it in the message', async () => {
    localStorage.setItem('verdell-product-project', project.id);
    vi.mocked(verdellApi.productProjects).mockResolvedValue([project]);
    vi.mocked(verdellApi.addMaterial).mockResolvedValue({ id: 'mat-1', name: 'wanderer.png', family: 'image', role: 'reference', state: 'current', media_type: 'image/png', urls: { self: '/v1/materials/mat-1', content: '/v1/materials/mat-1/content', download: '/v1/materials/mat-1/content?download=1' } } as never);
    vi.mocked(verdellApi.productMessage).mockResolvedValue({ reply: 'Added.', project_id: project.id });
    const { container } = render(<ProductShell />);
    await screen.findByRole('button', { name: /Shadow Play/ });
    const input = container.querySelector('input[type=file]') as HTMLInputElement;
    const file = new File([new Uint8Array([1, 2, 3])], 'wanderer.png', { type: 'image/png' });
    // A real browser empties the selection when the handler resets value, so the
    // chosen files must be read before that happens, not from a later closure.
    let chosen: File[] = [file];
    Object.defineProperty(input, 'files', { configurable: true, get: () => chosen });
    Object.defineProperty(input, 'value', {
      configurable: true, get: () => (chosen.length ? 'wanderer.png' : ''), set: () => { chosen = []; },
    });
    fireEvent.change(input);
    expect(await screen.findByRole('link', { name: 'Open wanderer.png' })).toBeTruthy();
    const box = screen.getByRole('textbox', { name: 'Message Verdell' });
    fireEvent.change(box, { target: { value: 'Use this reference.' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(verdellApi.addMaterial).toHaveBeenCalledWith(project.id, file, 'wanderer.png', { system: 'collective' }));
    await waitFor(() => expect(verdellApi.productMessage).toHaveBeenCalledWith(project.id, 'Use this reference.', project.id, ['mat-1']));
  });

  it('lays the references on the table with provenance, keep and remove', async () => {
    const artifact = {
      id: 'commons:1', origin: 'discovered' as const, kept: false, medium: 'image',
      title: 'Polish film poster', creator: 'A real maker', date: '1962', domain: 'poster',
      culture: 'Poland', description: 'Offset lithograph', licence: 'Public domain',
      source: 'Wikimedia Commons', source_url: 'https://example.test/commons:1',
      image_url: 'https://example.test/1.jpg', thumbnail_url: 'https://example.test/1-thumb.jpg',
      contribution: 'palette', role: 'anchor',
      grounding: 'The record gives an offset lithograph, 1962, Poland',
      interpretation: 'I read it as a poster built from flat blocks of colour',
      hypothesis: 'a palette for the night scenes',
    };
    const withReferences = {
      ...draft, artifacts: [artifact], relationship: 'Poster palette against toy forms.',
      aesthetic: { summary: 'Warm graphic strangeness', palette: 'amber and ink' },
      constraints: [
        { text: 'stay readable at speed', kind: 'must' as const, origin: 'brief' },
        { text: 'no photographic realism', kind: 'avoid' as const, origin: 'brief' },
      ],
      synthesis_stale: false,
    };
    vi.mocked(verdellApi.productMessage).mockResolvedValue({ reply: 'Here is how.', proposal: withReferences });
    render(<ProductShell />);
    const box = screen.getByRole('textbox', { name: 'Message Verdell' });
    fireEvent.change(box, { target: { value: 'I want to make a shadow puzzle game.' } });
    fireEvent.keyDown(box, { key: 'Enter' });

    const opener = await screen.findByRole('button', { name: 'Look closer at Polish film poster' });
    // Pictures come from Verdell, not from the collection's servers.
    expect(within(opener).getByRole('img').getAttribute('src')).toBe('/api/v1/product/references/front-door/commons:1/content');
    expect(screen.getByText('palette')).toBeTruthy();
    expect(screen.getByText('Poster palette against toy forms.')).toBeTruthy();
    fireEvent.click(opener);
    const detail = screen.getByLabelText('About Polish film poster');
    expect(within(detail).getByText(/A real maker/)).toBeTruthy();
    // What the record says, what Verdell reads into it, and what it proposes stay apart.
    expect(within(detail).getByText(/offset lithograph, 1962, Poland/)).toBeTruthy();
    expect(within(detail).getByText(/flat blocks of colour/)).toBeTruthy();
    expect(within(detail).getByText(/a palette for the night scenes/)).toBeTruthy();
    expect(within(detail).getByRole('link', { name: 'View the source' }).getAttribute('href')).toBe('https://example.test/commons:1');
    expect(within(detail).getByText(/Wikimedia Commons/)).toBeTruthy();
    expect(screen.getByText('amber and ink')).toBeTruthy();
    // The brief's constraints are on screen, so drifting away from them is visible.
    const holding = screen.getByLabelText('What I am holding to');
    expect(within(holding).getByText(/stay readable at speed/)).toBeTruthy();
    expect(within(holding).getByText(/no photographic realism/)).toBeTruthy();

    vi.mocked(verdellApi.productReference).mockResolvedValue({ proposal: { ...withReferences, artifacts: [{ ...artifact, kept: true }] } });
    fireEvent.click(screen.getByRole('button', { name: 'Keep Polish film poster' }));
    await waitFor(() => expect(verdellApi.productReference).toHaveBeenCalledWith('front-door', 'commons:1', 'keep'));
    expect(await screen.findByRole('button', { name: 'Release Polish film poster' })).toBeTruthy();

    vi.mocked(verdellApi.productReference).mockResolvedValue({ proposal: { ...withReferences, artifacts: [] } });
    fireEvent.click(screen.getByRole('button', { name: 'Remove Polish film poster' }));
    await waitFor(() => expect(verdellApi.productReference).toHaveBeenCalledWith('front-door', 'commons:1', 'remove'));
    await waitFor(() => expect(screen.queryByText('Polish film poster')).toBeNull());
  });

  it('says so when the references changed and the reading has not caught up', async () => {
    const stale = {
      ...draft,
      artifacts: [{
        id: 'commons:1', origin: 'discovered' as const, kept: false, medium: 'image',
        title: 'Polish film poster', creator: '', date: '', domain: '', culture: '',
        description: '', licence: '', source: 'Wikimedia Commons', source_url: '',
        image_url: '', thumbnail_url: '', contribution: 'palette', role: 'anchor',
      }],
      relationship: 'A paragraph about references that are no longer all here.',
      synthesis_stale: true,
    };
    vi.mocked(verdellApi.productMessage).mockResolvedValue({ reply: 'Here.', proposal: stale });
    render(<ProductShell />);
    const box = screen.getByRole('textbox', { name: 'Message Verdell' });
    fireEvent.change(box, { target: { value: 'A shadow puzzle game.' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(await screen.findByRole('status', { name: '' })).toBeTruthy();
    expect(screen.getByText(/have not\s+re-read them together yet/)).toBeTruthy();
    expect(screen.queryByText(stale.relationship)).toBeNull();
  });

  it('opens everything by name from the palette, on the reserved shortcut', async () => {
    localStorage.setItem('verdell-product-project', project.id);
    const withMaterial = {
      ...project,
      artifacts: [{
        id: 'commons:1', origin: 'discovered' as const, kept: false, medium: 'image',
        title: 'Polish film poster', creator: '', date: '', domain: '', culture: '',
        description: '', licence: '', source: 'Wikimedia Commons', source_url: '',
        image_url: '', thumbnail_url: '', contribution: 'palette', role: 'anchor',
      }],
      canon: [{ id: 'can-1', category: 'Aesthetic', title: 'Direction', content: 'Warm and graphic', source: 'You' }],
    };
    vi.mocked(verdellApi.productProjects).mockResolvedValue([withMaterial]);
    render(<ProductShell />);
    await screen.findByRole('button', { name: /Shadow Play/ });

    // The project discloses ways into what Verdell has already filed.
    const paths = screen.getByRole('list', { name: 'Inside Shadow Play' });
    expect(within(paths).getByRole('button', { name: /Canon/ })).toBeTruthy();
    expect(within(paths).getByRole('button', { name: /Prime Artifacts/ })).toBeTruthy();
    fireEvent.click(within(paths).getByRole('button', { name: /Canon/ }));
    expect(await screen.findByText('Warm and graphic')).toBeTruthy();

    // Cmd/Ctrl+K is the palette and nothing else.
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true });
    const palette = screen.getByRole('dialog', { name: 'Command palette' });
    fireEvent.change(within(palette).getByRole('textbox'), { target: { value: 'talk to' } });
    const command = within(palette).getByRole('button', { name: /Talk to Mara/ });
    fireEvent.click(command);
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Command palette' })).toBeNull());
    expect(screen.getByRole('textbox', { name: 'Message Mara' })).toBeTruthy();
  });

  it('answers a seed with a read, follows the research, and shows the researched proposal', async () => {
    vi.mocked(verdellApi.productMessage).mockResolvedValue({
      reply: 'The collision is punishing weight in a world that will not hold still. Let me go and look.',
      crystallizing: { id: 'cry-1', status: 'running', mode: 'seed', stage: 'looking', detail: 'Searching Google Images for “split fountain poster”',
        direction: '', started_at: 1, queries: ['split fountain poster'], looked_at: 0, found: 0, error: '' },
    });
    render(<ProductShell />);
    fireEvent.change(screen.getByRole('textbox', { name: 'Message Verdell' }), { target: { value: 'A 2D melee platformer with a psychedelic look' } });
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Message Verdell' }), { key: 'Enter' });
    const progress = await screen.findByRole('status', { name: 'Verdell is researching' });
    expect(within(progress).getByText('Looking at references')).toBeTruthy();
    expect(within(progress).getByText('split fountain poster')).toBeTruthy();
    expect(screen.getByText(/punishing weight/)).toBeTruthy();
    vi.mocked(verdellApi.productSession).mockResolvedValue({
      messages: [], crystallizing: null,
      proposal: { ...draft, proposition: 'The visuals are the hitbox.', first_objective: { title: 'The first enemy', outcome: 'Readable and alive.' },
        production: ['Iris paints the concept images.'],
        research: { queries: ['split fountain poster'], looked_at: 1, references: 1, primes: 1, web_notes: '', web_sources: [], note: '' },
        collective: draft.collective.map(m => ({ ...m, tension: 'Argues about pace.' })),
        artifacts: [{ id: 'art_1', origin: 'discovered' as const, kept: false, medium: 'image', title: 'Split fountain poster', creator: '', date: '',
          domain: 'Etsy', culture: '', description: '', licence: '', source: 'Google Images', source_url: 'https://www.google.com/search?tbm=isch',
          image_url: '', thumbnail_url: '', contribution: 'split-fountain colour', role: 'anchor',
          prime: true, prime_reason: 'The silhouettes have no grammar without it.', provenance: { query: 'split fountain poster' } }] },
    });
    const card = await screen.findByRole('article', { name: 'Project proposal' }, { timeout: 4000 });
    expect(within(card).getByText('The visuals are the hitbox.')).toBeTruthy();
    expect(within(card).getByText('The first enemy')).toBeTruthy();
    expect(within(card).getByText('Iris paints the concept images.')).toBeTruthy();
    expect(within(card).getAllByText(/Argues about pace/).length).toBeGreaterThan(0);
    expect(within(card).getByText('PRIME')).toBeTruthy();
    expect(within(card).getByText(/searching Google Images/)).toBeTruthy();
    expect(screen.queryByRole('status', { name: 'Verdell is researching' })).toBeNull();
  });

  it('rerolls with direction from the card, and while it reworks the proposal cannot be approved', async () => {
    vi.mocked(verdellApi.productSession).mockResolvedValue({ proposal: draft, messages: [] });
    vi.mocked(verdellApi.rerollProduct).mockResolvedValue({
      reply: 'Got it — reworking.', proposal: draft,
      crystallizing: { id: 'cry-2', status: 'running', mode: 'direction', stage: 'reading', detail: '', direction: 'More 60s acid poster, less DMT geometry.',
        started_at: 1, queries: [], looked_at: 0, found: 0, error: '' },
    });
    render(<ProductShell />);
    const card = await screen.findByRole('article', { name: 'Project proposal' });
    fireEvent.click(within(card).getByRole('button', { name: 'Reroll with direction…' }));
    fireEvent.change(within(card).getByRole('textbox', { name: 'What should change?' }), { target: { value: 'More 60s acid poster, less DMT geometry.' } });
    fireEvent.click(within(card).getByRole('button', { name: 'Rework it' }));
    await waitFor(() => expect(verdellApi.rerollProduct).toHaveBeenCalledWith('front-door', 'proposal-1', 'More 60s acid poster, less DMT geometry.'));
    const progress = await screen.findByRole('status', { name: 'Verdell is researching' });
    expect(within(progress).getByText('REWORKING THE DIRECTION')).toBeTruthy();
    expect((within(card).getByRole('button', { name: 'Approve' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('routes a greeting through conversation, with exactly four primary destinations', async () => {
    vi.mocked(verdellApi.productMessage).mockResolvedValue({ reply: 'Hi! What would you like to make?' });
    render(<ProductShell />);
    const nav = screen.getByRole('navigation', { name: 'Primary' });
    expect(within(nav).getAllByRole('button').map(b => b.textContent)).toEqual(['VERDELL', 'COLLECTIVE', 'WORKSHOP', 'COUNCIL']);
    fireEvent.change(screen.getByRole('textbox', { name: 'Message Verdell' }), { target: { value: 'Hi.' } });
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Message Verdell' }), { key: 'Enter' });
    await waitFor(() => expect(verdellApi.productMessage).toHaveBeenCalledWith('front-door', 'Hi.', '', []));
    expect(await screen.findByText('Hi! What would you like to make?')).toBeTruthy();
    expect(verdellApi.approveProduct).not.toHaveBeenCalled();
  });

  it('rerolls a draft, then approval reveals the Collective, Workshop and actual activity', async () => {
    vi.mocked(verdellApi.productSession).mockResolvedValue({ proposal: draft, messages: [] });
    vi.mocked(verdellApi.rerollProduct).mockResolvedValue({ reply: 'Revised', proposal: { ...draft, id: 'proposal-2' } });
    render(<ProductShell />);
    await screen.findByRole('article', { name: 'Project proposal' });
    fireEvent.click(screen.getByRole('button', { name: 'Reroll' }));
    await screen.findByText('Revised');
    expect(verdellApi.approveProduct).not.toHaveBeenCalled();
    expect(verdellApi.rerollProduct).toHaveBeenCalledWith('front-door', 'proposal-1', '');
    vi.mocked(verdellApi.productProjects).mockResolvedValue([project]);
    vi.mocked(verdellApi.approveProduct).mockResolvedValue({ reply: 'Starting', project_id: project.id });
    vi.mocked(verdellApi.productSession).mockResolvedValue({ proposal: null, messages: [] });
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
    await waitFor(() => expect(verdellApi.approveProduct).toHaveBeenCalledWith('front-door', 'proposal-2'));
    const rail = screen.getByRole('complementary', { name: 'Current activity' });
    expect(await within(rail).findByText('● Mara')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'COLLECTIVE' }));
    expect(await screen.findByRole('button', { name: 'Talk to June' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'WORKSHOP' }));
    expect(screen.getByText('Workbench')).toBeTruthy();
    expect(screen.getAllByText('Playable movement').length).toBeGreaterThan(0);
    expect(within(rail).getByText('● Mara')).toBeTruthy();
  });

  it('shows the current objective, workbench owners, and dependencies without a Kanban', async () => {
    const planned: ProductProject = {
      ...project,
      current_objective: {
        id: 'obj_1', title: 'Establish the Field Office',
        intent: 'Make the Field Office feel like a real recovered-memory bureau.',
        completion_criteria: [
          'visual identity direction is defined',
          'one representative case-file artifact exists',
          'Chris has accepted the direction or asked for a revision',
        ],
        status: 'active',
      },
      planning: { status: 'ready' },
      workbench: [
        { id: 'identity', title: 'Define Field Office visual identity', description: 'Palette, type, and recovered-paper language.', status: 'queued', summary: 'a visual direction', collaborators: ['mara'], file_ids: [], owner: 'Mara', depends_on: [] },
        { id: 'file', title: 'Write first recovered case file', description: 'One case that shows how the office works.', status: 'queued', summary: 'a case file', collaborators: ['june'], file_ids: [], owner: 'June', depends_on: [{ id: 'identity', title: 'Define Field Office visual identity' }] },
      ],
      active: [{ name: 'Verdell', detail: 'Current objective: Establish the Field Office' }],
      deliverables: [],
    };
    localStorage.setItem('verdell-product-project', planned.id);
    vi.mocked(verdellApi.productProjects).mockResolvedValue([planned]);
    render(<ProductShell />);
    fireEvent.click(await screen.findByRole('button', { name: 'WORKSHOP' }));
    expect(screen.getByText('Establish the Field Office')).toBeTruthy();
    expect(screen.getByText('Make the Field Office feel like a real recovered-memory bureau.')).toBeTruthy();
    expect(screen.getByText('visual identity direction is defined')).toBeTruthy();
    expect(screen.getByText('Define Field Office visual identity')).toBeTruthy();
    expect(screen.getByText('Mara')).toBeTruthy();
    expect(screen.getByText('June')).toBeTruthy();
    expect(screen.getByText('After Define Field Office visual identity')).toBeTruthy();
    expect(screen.getByText(/Finished output will appear here/)).toBeTruthy();
    const rail = screen.getByRole('complementary', { name: 'Current activity' });
    expect(within(rail).getByText('Current objective: Establish the Field Office')).toBeTruthy();
    expect(within(rail).queryByText('Define Field Office visual identity')).toBeNull();
    const needsYou = screen.getByText(/NEEDS YOU/).closest('section') as HTMLElement;
    expect(within(needsYou).getByText(/Nothing right now/)).toBeTruthy();
    expect(within(needsYou).queryByRole('button', { name: /Review/ })).toBeNull();
  });

  it('starts an eligible piece with its owner, lets stopped work try again, and never starts waiting work', async () => {
    const bench: ProductProject = {
      ...project,
      current_objective: { id: 'obj_2', title: 'The first descent', intent: 'One staircase scene.', completion_criteria: ['the scene is written down', 'the look is written down'], status: 'active' },
      planning: { status: 'ready' },
      workbench: [
        { id: 'look', title: 'Define the staircase look', description: 'Light and dust.', status: 'queued', summary: '', collaborators: ['mara'], file_ids: [], owner: 'Mara', depends_on: [], can_run: true },
        { id: 'scene', title: 'Write the descent scene', description: 'Oda descends.', status: 'queued', summary: '', collaborators: ['june'], file_ids: [], owner: 'June', depends_on: [{ id: 'look', title: 'Define the staircase look' }], can_run: false },
        { id: 'map', title: 'Sketch the stair map', description: 'Where the landings are.', status: 'blocked', summary: '', result: 'The run ended without a result.', collaborators: ['mara'], file_ids: [], owner: 'Mara', depends_on: [], can_run: true },
      ],
      active: [], deliverables: [],
    };
    localStorage.setItem('verdell-product-project', bench.id);
    vi.mocked(verdellApi.productProjects).mockResolvedValue([bench]);
    vi.mocked(verdellApi.runPiece).mockResolvedValue({ started: 'Define the staircase look', work_id: 'exe_1' });
    render(<ProductShell />);
    fireEvent.click(await screen.findByRole('button', { name: 'WORKSHOP' }));
    expect(screen.getAllByRole('button', { name: /^Start with/ })).toHaveLength(1);
    expect(screen.queryByRole('button', { name: 'Start with June' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Start with Mara' }));
    await waitFor(() => expect(verdellApi.runPiece).toHaveBeenCalledWith('shadow', 'look'));
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(verdellApi.runPiece).toHaveBeenCalledWith('shadow', 'map'));
    expect(verdellApi.runPiece).not.toHaveBeenCalledWith('shadow', 'scene');
  });

  it('keeps a project without an objective valid in Workshop', async () => {
    const idle: ProductProject = { ...project, workbench: [], active: [], current_objective: null, planning: { status: 'none' }, deliverables: [] };
    localStorage.setItem('verdell-product-project', idle.id);
    vi.mocked(verdellApi.productProjects).mockResolvedValue([idle]);
    render(<ProductShell />);
    fireEvent.click(await screen.findByRole('button', { name: 'WORKSHOP' }));
    expect(screen.getByText('What will we make?')).toBeTruthy();
    expect(screen.getByText('No work pieces yet.')).toBeTruthy();
  });

  it('shows Concept Phase in Workshop and lets Chris approve a concept', async () => {
    const concepting: ProductProject = {
      ...project,
      workbench: [], active: [], current_objective: null, planning: { status: 'none' }, deliverables: [],
      status: 'needs_user',
      concept: {
        id: 'cph_1', status: 'presenting', exploring: 'The machine is still only prose.',
        rationale: 'A found-object study lets you feel the melancholy.', iteration: 1, established: false,
        candidates: [{
          id: 'cnd_1', artifact_id: 'art_1', label: '', title: 'The roadside machine',
          purpose: 'Whether the found-object direction holds', kind: 'form study', medium: 'visual',
          form: 'svg', owner: 'Mara', status: 'candidate',
        }],
        accepted: [],
      },
      needs_you: [{ id: 'cph_1', kind: 'concept', title: 'Here are the concepts. What do you think?', detail: '', needs_user: true, options: ['approve', 'reroll', 'vary', 'combine', 'redirect'] }],
    };
    localStorage.setItem('verdell-product-project', concepting.id);
    vi.mocked(verdellApi.productProjects).mockResolvedValue([concepting]);
    vi.mocked(verdellApi.decideConcept).mockResolvedValue({ reply: 'The direction is established.', project_id: concepting.id });
    render(<ProductShell />);
    fireEvent.click(await screen.findByRole('button', { name: 'WORKSHOP' }));
    const card = screen.getByRole('article', { name: 'Concept Phase' });
    expect(within(card).getByText('The roadside machine')).toBeTruthy();
    expect(within(card).getByText('Here are the concepts. What do you think?')).toBeTruthy();
    fireEvent.click(within(card).getByRole('button', { name: 'Approve' }));
    await waitFor(() => expect(verdellApi.decideConcept).toHaveBeenCalledWith('shadow', 'approve', expect.objectContaining({ candidate_ids: [] })));
  });

  it('offers the way to begin, and says the work is kept without a Save button', async () => {
    render(<ProductShell />);
    // Discoverable before anything else in the rail: without it a first-time
    // visitor has no way into the product at all.
    const rail = screen.getByRole('complementary', { name: 'Projects' });
    const begin = within(rail).getByRole('button', { name: 'Start a new idea' });
    expect(begin).toBeTruthy();
    expect(within(rail).getAllByRole('button')[0]).toBe(begin);
    expect(screen.getByText(/there is nothing to save/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: /^Save/ })).toBeNull();
  });

  it('sends a greeting from a new idea without selecting a project', async () => {
    vi.mocked(verdellApi.productMessage).mockResolvedValue({ reply: 'Hello. I am Verdell.' });
    render(<ProductShell />);
    fireEvent.click(screen.getByRole('button', { name: 'Start a new idea' }));
    expect(await screen.findByText(/New idea started/)).toBeTruthy();
    const box = screen.getByRole('textbox', { name: 'Message Verdell' });
    fireEvent.change(box, { target: { value: 'hello' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(verdellApi.productMessage).toHaveBeenCalled());
    const [session, text, projectId] = vi.mocked(verdellApi.productMessage).mock.calls[0];
    expect(text).toBe('hello');
    expect(projectId).toBe('');
    expect(session).toMatch(/^idea-/);
    expect(await screen.findByText('Hello. I am Verdell.')).toBeTruthy();
    expect(verdellApi.startConversation).not.toHaveBeenCalled();
  });

  it('starts a new idea visibly, from a studio that already looks empty', async () => {
    // Chris clicked this on an empty studio and saw nothing happen: the click
    // only changed a session identifier that is rendered nowhere. Beginning an
    // idea must announce itself, clear what was there and be ready to type in.
    render(<ProductShell />);
    await waitFor(() => expect(verdellApi.productSession).toHaveBeenCalled());
    const box = screen.getByRole('textbox', { name: 'Message Verdell' }) as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: 'Half a thought belonging to the last idea.' } });
    fireEvent.click(screen.getByRole('button', { name: 'Start a new idea' }));

    expect(await screen.findByText(/New idea started/)).toBeTruthy();
    expect(document.querySelectorAll('.studio-new-idea')).toHaveLength(1);
    expect(screen.getByText(/separate from the last/)).toBeTruthy();
    const fresh = screen.getByRole('textbox', { name: 'Message Verdell' }) as HTMLTextAreaElement;
    expect(fresh.value).toBe('');
    expect(document.activeElement).toBe(fresh);
    await waitFor(() => {
      const asked = vi.mocked(verdellApi.productSession).mock.calls.map(([id]) => id);
      expect(asked.some(id => /^idea-/.test(id) && id !== 'front-door')).toBe(true);
    });
  });

  it('files a reference attached before the first proposal instead of naming it in the prompt', async () => {
    // The filename used to be appended to the message and the bytes thrown
    // away, so Verdell described a picture it had never been given.
    const contributed: ProductProposal = { ...draft, artifacts: [{
      id: 'user:1', origin: 'user', kept: true, medium: 'image', title: 'mood.png',
      creator: '', date: '', domain: '', culture: '', description: '', licence: '',
      source: 'Provided by you', source_url: '', image_url: '/mood.png', thumbnail_url: '/mood.png',
      contribution: 'Your own reference', role: 'anchor',
    }] };
    vi.mocked(verdellApi.productMessage).mockResolvedValue({ reply: 'Here is a direction.', proposal: draft });
    vi.mocked(verdellApi.contributeReference).mockResolvedValue({ proposal: contributed });
    const { container } = render(<ProductShell />);
    const file = new File([new Uint8Array([1, 2, 3])], 'mood.png', { type: 'image/png' });
    const input = container.querySelector('input[type=file]') as HTMLInputElement;
    let chosen: File[] = [file];
    Object.defineProperty(input, 'files', { configurable: true, get: () => chosen });
    Object.defineProperty(input, 'value', {
      configurable: true, get: () => (chosen.length ? 'mood.png' : ''), set: () => { chosen = []; },
    });
    fireEvent.change(input);
    expect(await screen.findByText('mood.png')).toBeTruthy();
    const box = screen.getByRole('textbox', { name: 'Message Verdell' });
    fireEvent.change(box, { target: { value: 'A clockwork forest.' } });
    fireEvent.keyDown(box, { key: 'Enter' });

    await waitFor(() => expect(verdellApi.contributeReference).toHaveBeenCalledWith('front-door', file));
    // The message carries the user's own words and nothing invented about a
    // file the model was never given.
    expect(verdellApi.productMessage).toHaveBeenCalledWith('front-door', 'A clockwork forest.', '', []);
    expect(await screen.findByRole('img', { name: 'mood.png' })).toBeTruthy();
  });

  it('begins a fresh visit in an empty studio rather than in the last session held', async () => {
    localStorage.setItem('verdell-product-session', '');
    vi.mocked(verdellApi.productSession).mockResolvedValue({ proposal: draft, messages: [] });
    render(<ProductShell />);
    await waitFor(() => expect(verdellApi.productSession).toHaveBeenCalled());
    const asked = vi.mocked(verdellApi.productSession).mock.calls[0][0];
    expect(asked).toMatch(/^idea-/);
    expect(asked).not.toBe('front-door');
  });

  it('says the work reached Verdell, and says so only once it has', async () => {
    vi.mocked(verdellApi.productMessage).mockResolvedValue({ reply: 'Noted.' });
    render(<ProductShell />);
    expect(screen.queryByRole('status', { name: 'Your work is saved' })).toBeNull();
    const box = screen.getByRole('textbox', { name: 'Message Verdell' });
    fireEvent.change(box, { target: { value: 'A lamplighter in a mountain village.' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(await screen.findByRole('status', { name: 'Your work is saved' })).toBeTruthy();
  });

  it('shows an idea that has not reached a proposal yet as started, not as empty', async () => {
    vi.mocked(verdellApi.productDrafts).mockResolvedValue([
      { session: 'loose', id: '', name: 'A town that forgets its own name.', objective: '',
        references: 0, updated: 2, turns: 2, unproposed: true },
      { session: 'shaped', id: 'prop_1', name: 'Shadow Play', objective: '',
        references: 6, updated: 1, turns: 4, unproposed: false },
    ]);
    render(<ProductShell />);
    expect(await screen.findByText('Just started')).toBeTruthy();
    expect(screen.getByText('6 references')).toBeTruthy();
  });

  it('says what the proposal will hand back, before the Approve button', async () => {
    const limited = { ...draft, delivery: 'Your Collective works in writing. This will produce documents you can read and hand to someone — designs, specifications, art direction — not a running build.' };
    vi.mocked(verdellApi.productSession).mockResolvedValue({ proposal: limited, messages: [] });
    render(<ProductShell />);
    const card = await screen.findByRole('article', { name: 'Project proposal' });
    const notice = within(card).getByText(/not a running build/);
    const approve = within(card).getByRole('button', { name: 'Approve' });
    expect(notice.compareDocumentPosition(approve) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('shows an awaiting project proposal under NEEDS YOU and Keep talking clears it', async () => {
    vi.mocked(verdellApi.productSession).mockResolvedValue({ proposal: draft, messages: [] });
    vi.mocked(verdellApi.deferProduct).mockResolvedValue({ reply: '', deferred: true });
    render(<ProductShell />);
    await screen.findByRole('article', { name: 'Project proposal' });
    const needsYou = (await screen.findByText(/NEEDS YOU/)).closest('section') as HTMLElement;
    expect(within(needsYou).getByText('Approve Shadow Play')).toBeTruthy();
    fireEvent.click(within(needsYou).getByRole('button', { name: /Review/ }));
    expect(screen.getByRole('article', { name: 'Project proposal' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Keep talking' }));
    await waitFor(() => expect(verdellApi.deferProduct).toHaveBeenCalledWith('front-door', 'proposal-1'));
    await waitFor(() => expect(screen.queryByRole('article', { name: 'Project proposal' })).toBeNull());
    expect(within((await screen.findByText(/NEEDS YOU/)).closest('section') as HTMLElement).queryByText('Approve Shadow Play')).toBeNull();
  });

  it('keeps a figure the daemon never stored instead of leaving it undefined', () => {
    // A stored policy is a partial record. A shallow spread used to replace the
    // whole nested object, and Settings then took the entire studio down.
    const merged = mergeAutonomy({ spendingLimits: { daily: 10, perJob: 2.5 } }, 'balanced');
    expect(merged.spendingLimits.monthly).toBe(50);
    expect(merged.spendingLimits.currency).toBe('$');
    expect(merged.spendingLimits.daily).toBe(10);
    expect(merged.globalProfile).toBe('balanced');
  });

  it('contains a broken panel instead of blanking the studio', () => {
    const Broken = () => { throw new Error('monthly is not a number'); };
    const noise = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    render(<StudioBoundary label="Settings"><Broken /></StudioBoundary>);
    expect(screen.getByRole('alert')).toBeTruthy();
    expect(screen.getByText('Settings could not be shown.')).toBeTruthy();
    expect(screen.getByText('monthly is not a number')).toBeTruthy();
    noise.mockRestore();
  });
});

describe('models and providers in the product', () => {
  const open = async () => {
    localStorage.setItem('verdell-product-project', project.id);
    vi.mocked(verdellApi.productProjects).mockResolvedValue([project]);
    render(<ProductShell />);
    // The project name appears in the rail and in the workspace heading; waiting
    // on the rail button is what says the project actually loaded.
    await screen.findByRole('button', { name: /Shadow Play/ });
  };

  it('opens Settings from the project rail and shows Models & Providers', async () => {
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'Settings' }));
    expect(await screen.findByText('Models & Providers')).toBeTruthy();
    expect(screen.getByRole('region', { name: 'Verdell Model' })).toBeTruthy();
    expect(screen.getByRole('region', { name: 'Global default' })).toBeTruthy();
  });

  it('reads routing only when Settings is opened, not on the project poll', async () => {
    await open();
    expect(verdellApi.listRoutes).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Settings' }));
    await waitFor(() => expect(verdellApi.listRoutes).toHaveBeenCalled());
  });

  it('shows the current project’s routing when a project is open', async () => {
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'Settings' }));
    expect(await screen.findByRole('region', { name: 'This project — Shadow Play' })).toBeTruthy();
    await waitFor(() =>
      expect(verdellApi.effectiveRoute).toHaveBeenCalledWith('worker', { projectId: 'shadow' })
    );
  });

  it('lists the providers with their state, and asks no key of a local one', async () => {
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'Settings' }));
    await screen.findByText('Models & Providers');
    expect(screen.getByTestId('provider-deepseek-state').textContent).toBe('Connected');
    expect(screen.getByTestId('provider-local-state').textContent).toBe('Local · no key needed');
    expect(screen.queryByLabelText('Local Ollama API key')).toBeNull();
  });

  it('offers a member’s model on the Collective surface', async () => {
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'COLLECTIVE' }));
    const mara = (await screen.findByText('Mara')).closest('article') as HTMLElement;
    expect(within(mara).getByText('Model')).toBeTruthy();
  });

  it('reads a member’s effective route only when its Model is opened', async () => {
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'COLLECTIVE' }));
    const mara = (await screen.findByText('Mara')).closest('article') as HTMLElement;
    vi.mocked(verdellApi.effectiveRoute).mockClear();
    const details = within(mara).getByText('Model').closest('details') as HTMLDetailsElement;
    details.open = true;
    fireEvent(details, new Event('toggle'));
    await waitFor(() =>
      expect(verdellApi.effectiveRoute).toHaveBeenCalledWith('worker', {
        agentId: 'mara',
        projectId: 'shadow',
      })
    );
  });

  it('changing a member’s model sends only the route', async () => {
    vi.mocked(verdellApi.updateAgent).mockResolvedValue({} as never);
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'COLLECTIVE' }));
    const mara = (await screen.findByText('Mara')).closest('article') as HTMLElement;
    const details = within(mara).getByText('Model').closest('details') as HTMLDetailsElement;
    details.open = true;
    fireEvent(details, new Event('toggle'));

    fireEvent.change(within(mara).getByLabelText("Mara's model provider"), {
      target: { value: 'local' },
    });
    fireEvent.change(within(mara).getByLabelText("Mara's model model id"), {
      target: { value: 'qwen3.8:27b' },
    });
    fireEvent.click(within(mara).getByRole('button', { name: "Save mara's model" }));

    await waitFor(() =>
      expect(verdellApi.updateAgent).toHaveBeenCalledWith('mara', {
        providerAccount: 'local',
        model: 'qwen3.8:27b',
      })
    );
    // Exactly two fields. Nothing about who Mara is went anywhere.
    const [, patch] = vi.mocked(verdellApi.updateAgent).mock.calls[0];
    expect(Object.keys(patch as object).sort()).toEqual(['model', 'providerAccount']);
  });

  it('returns a member to inheritance by sending empty strings', async () => {
    vi.mocked(verdellApi.updateAgent).mockResolvedValue({} as never);
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'COLLECTIVE' }));
    const mara = (await screen.findByText('Mara')).closest('article') as HTMLElement;
    const details = within(mara).getByText('Model').closest('details') as HTMLDetailsElement;
    details.open = true;
    fireEvent(details, new Event('toggle'));

    fireEvent.click(
      within(mara).getByRole('radio', { name: "Inherit Shadow Play's model" })
    );
    await waitFor(() =>
      expect(verdellApi.updateAgent).toHaveBeenCalledWith('mara', {
        providerAccount: '',
        model: '',
      })
    );
  });

  it('shows two members holding two different effective routes', async () => {
    vi.mocked(verdellApi.effectiveRoute).mockImplementation(
      async (_role, options) =>
        ({
          role: 'worker',
          considered: [],
          resolved:
            options?.agentId === 'mara'
              ? { account: 'deepseek', model: 'deepseek-chat', origin: 'agent', fallback: '' }
              : { account: 'local', model: 'qwen3.8:27b', origin: 'global_default', fallback: '' },
        }) as never
    );
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'COLLECTIVE' }));
    const mara = (await screen.findByText('Mara')).closest('article') as HTMLElement;
    const june = screen.getByText('June').closest('article') as HTMLElement;
    for (const card of [mara, june]) {
      const details = within(card).getByText('Model').closest('details') as HTMLDetailsElement;
      details.open = true;
      fireEvent(details, new Event('toggle'));
    }
    await waitFor(() =>
      expect(within(mara).getByTestId("mara-s-model-effective").textContent).toContain(
        'DeepSeek · deepseek-chat'
      )
    );
    expect(within(june).getByTestId("june-s-model-effective").textContent).toContain(
      'Local Ollama · qwen3.8:27b'
    );
  });

  it('offers Pinterest a token field in Settings', async () => {
    vi.mocked(verdellApi.listIntegrations).mockResolvedValue([
      {
        id: 'pinterest',
        label: 'Pinterest',
        description: 'Open search needs an access token.',
        credential_ref: 'PINTEREST_ACCESS_TOKEN',
        credential_present: false,
        credential_required: true,
        state: 'needs_credential',
        reason: '',
      },
    ]);
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'Settings' }));
    expect(await screen.findByLabelText('Pinterest access token')).toBeTruthy();
  });

  it('shows Not configured for a role nothing answers, without naming a substitute', async () => {
    vi.mocked(verdellApi.effectiveRoute).mockImplementation(
      async (role) =>
        (role === 'reviewer'
          ? {
              role,
              considered: [],
              resolved: null,
              refusal: { role, category: 'no_route', account: '', needs_user: false, detail: '' },
            }
          : {
              role,
              considered: [],
              resolved: {
                account: 'local',
                model: 'qwen3.8:27b',
                origin: 'global_default',
                fallback: '',
              },
            }) as never
    );
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'Settings' }));
    await screen.findByText('Models & Providers');
    await waitFor(() =>
      expect(screen.getByTestId('reviewing-the-work-effective').textContent).toContain(
        'Not configured.'
      )
    );
    expect(screen.getByTestId('reviewing-the-work-effective').textContent).not.toContain('Ollama');
  });

  it('shows which version a take is, how it was made, and compares it with another version', async () => {
    const concept = { id: 'art_v1', name: 'Melt-walker concept', kind: 'image', source: 'made', mime_type: 'image/png', has_bytes: true, status: 'proposed', made_by: 'Iris', version: 'version 1 of 2', made_with: 'Codex · Generate an image', directed_by: 'Verdell' };
    const edit = { ...concept, id: 'art_v2', name: 'Melt-walker, trail behind', version: 'version 2 of 2', made_with: 'Codex · Edit an image' };
    const poster = { ...concept, id: 'art_poster', name: 'Melt-walker walk (poster)', version: 'only version', companion_of: 'art_v2' };
    const withFiles: ProductProject = { ...project, active: [], files: [concept, edit, poster] };
    localStorage.setItem('verdell-product-project', withFiles.id);
    vi.mocked(verdellApi.productProjects).mockResolvedValue([withFiles]);
    vi.mocked(verdellApi.artifactVersions).mockResolvedValue([
      { version: 1, artifact_id: 'art_v1', title: 'Melt-walker concept', kind: 'image', media_type: 'image/png', status: 'proposed', marks: [], made_by: 'Iris', directed_by: 'Verdell', how: { production: 'image.generate', seed: 14731 }, from: [], at: 1 },
      { version: 2, artifact_id: 'art_v2', title: 'Melt-walker, trail behind', kind: 'image', media_type: 'image/png', status: 'proposed', marks: [], made_by: 'Iris', directed_by: 'Verdell', how: { production: 'image.edit', seed: 2 }, from: ['art_v1'], at: 2 },
    ]);
    render(<ProductShell />);
    fireEvent.click(await screen.findByRole('button', { name: 'WORKSHOP' }));
    const library = document.getElementById('workshop-library') as HTMLElement;
    // Companion outputs travel with their main piece, not as separate cards.
    expect(within(library).queryByText('Melt-walker walk (poster)')).toBeNull();
    expect(within(library).getByText(/version 2 of 2/)).toBeTruthy();

    fireEvent.click(within(library).getByText('Melt-walker, trail behind'));
    const dialog = await screen.findByRole('dialog', { name: 'Melt-walker, trail behind' });
    expect(within(dialog).getByText(/directed by Verdell · Codex · Edit an image · version 2 of 2/)).toBeTruthy();
    const versions = await within(dialog).findByLabelText('Versions');
    expect(verdellApi.artifactVersions).toHaveBeenCalledWith('art_v2');
    fireEvent.click(within(versions).getByText('Version 1'));
    expect(within(dialog).getByText('Version 1: Melt-walker concept')).toBeTruthy();
    expect(within(dialog).getAllByRole('img').some(img => img.getAttribute('src')?.includes('art_v1'))).toBe(true);
    expect(within(dialog).getByText('Melt-walker walk (poster)')).toBeTruthy();
  });

  it('shows production in the Workshop: the Godot project and its editor', async () => {
    const studioProject: ProductProject = { ...project, active: [], collective: draft.collective };
    localStorage.setItem('verdell-product-project', studioProject.id);
    vi.mocked(verdellApi.productProjects).mockResolvedValue([studioProject]);
    const state = {
      godot: { project_path: '/games/shadow', editor_open: false, opened_by_verdell: false, mcp: 'connected', mcp_tools: 21 },
    };
    vi.mocked(verdellApi.production).mockResolvedValue(state);
    vi.mocked(verdellApi.godotEditor).mockResolvedValue({ ...state.godot, editor_open: true, opened_by_verdell: true });
    render(<ProductShell />);
    fireEvent.click(await screen.findByRole('button', { name: 'WORKSHOP' }));
    const section = document.getElementById('workshop-production') as HTMLElement;
    expect(await within(section).findByText(/Editor closed · tools connected \(21\)/)).toBeTruthy();
    fireEvent.click(within(section).getByRole('button', { name: 'Open editor' }));
    await waitFor(() => expect(verdellApi.godotEditor).toHaveBeenCalledWith('shadow', 'open'));
  });

  it('names the craft backing a member and shows playable work with its evidence first', async () => {
    const shot = { id: 'art_board', name: 'Ravine crossing — takeoff (evidence board)', kind: 'image', source: 'verdell', mime_type: 'image/png', has_bytes: true, status: 'proposed' };
    const playable: ProductProject = { ...project, active: [], files: [shot],
      collective: [{ ...draft.collective[0], crafts: [{ id: 'godot_2d_gameplay_engineer', name: 'Godot 2D Gameplay Engineer', version: '1.0', how: 'assignment' }] }, draft.collective[1]],
      gameplay: [{ id: 'gpw_1', title: 'Ravine crossing', status: 'handed_off', member: 'Mara', specialist: 'Godot 2D Gameplay Engineer',
        intent: 'calm confidence', feel: ['calm', 'confident'], mechanics: ['Traversal encounter'],
        tests: { pass: 7, fail: 1, unmeasured: 0, judge: 2, runs: 5, rendered: 2 }, failing: ['Fall recovery'],
        accepted: { 'ChildWithLantern.coyote_time': 0.12 }, evidence: ['art_board'], updated_at: 1,
        visual: { verdict: 'failed', failed: ['Does every collision-critical edge in the picture agree with the collision?'], uncertain: [] },
        cross_handoffs: [{ craft: 'Environment Gameplay Artist', craft_id: 'environment_gameplay_artist', issue: 'the painted bank runs across the collision void', outcome: 'Align the ravine painted edge with collision', status: 'queued', owner: 'Mara Quill', evidence: ['art_board'] }] }] } as ProductProject;
    localStorage.setItem('verdell-product-project', playable.id);
    vi.mocked(verdellApi.productProjects).mockResolvedValue([playable]);
    vi.mocked(verdellApi.production).mockResolvedValue({ godot: { project_path: '' } });
    vi.mocked(verdellApi.setMemberCraft).mockResolvedValue({ crafts: [] });
    render(<ProductShell />);
    fireEvent.click(await screen.findByRole('button', { name: 'COLLECTIVE' }));
    const mara = (await screen.findByText('Mara')).closest('article') as HTMLElement;
    expect(within(mara).getByText('Godot 2D Gameplay Engineer', { selector: 'small' })).toBeTruthy();
    expect(within(screen.getByText('June').closest('article') as HTMLElement).queryByText('Godot 2D Gameplay Engineer', { selector: 'small' })).toBeNull();
    fireEvent.change(screen.getByLabelText('Craft backing June'), { target: { value: 'godot_2d_gameplay_engineer' } });
    await waitFor(() => expect(verdellApi.setMemberCraft).toHaveBeenCalledWith('june', 'godot_2d_gameplay_engineer', 'shadow'));
    fireEvent.click(screen.getByRole('button', { name: 'WORKSHOP' }));
    const section = document.getElementById('workshop-gameplay') as HTMLElement;
    expect(within(section).getByText('Ready to play')).toBeTruthy();
    expect(within(section).getByText('Mara · Godot 2D Gameplay Engineer')).toBeTruthy();
    expect(within(section).getByText(/7 holding · 1 failing · 2 to judge by playing/)).toBeTruthy();
    expect(within(section).getByText('Not yet: Fall recovery')).toBeTruthy();
    expect(within(section).getByText('coyote time')).toBeTruthy();
    expect(within(section).getByText(/Looked at the frames: Does every collision-critical edge/)).toBeTruthy();
    expect(within(section).getByText('Align the ravine painted edge with collision')).toBeTruthy();
    expect(within(section).getByText('Environment Gameplay Artist · Mara Quill · queued in the Workbench')).toBeTruthy();
    const evidence = within(section).getByText(shot.name);
    expect(evidence.compareDocumentPosition(within(section).getByText(/holding/)) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});

describe('Council as a conversation', () => {
  const said = (id: string, speaker: string, body: string, kind = 'perspective') => ({ id, agent_id: '', speaker, body, kind, created_at: 0 });
  const round = (id: string, question: string, created_at: number, messages: ReturnType<typeof said>[]) => ({
    id, project_id: project.id, chapter_id: '', job_id: '', question, status: 'complete', recommendation: 'Go on.',
    created_at, updated_at: created_at, participants: [{ agent_id: 'mara', name: 'Mara' }, { agent_id: 'june', name: 'June' }], messages });
  const earlier = round('council-1', 'Warm or cold shadows?', 100, [said('a', 'Mara', 'Cold.'), said('b', 'June', 'Warm.'), said('c', 'Verdell', 'Warm.', 'recommendation')]);
  const openCouncil = async () => {
    fireEvent.click(await screen.findByRole('button', { name: 'COUNCIL' }));
    return screen.findByRole('region', { name: 'Council conversation' });
  };
  const messages = () => within(screen.getByRole('list', { name: 'Council messages' })).getAllByRole('listitem').map(li => li.querySelector('p')!.textContent);

  it('keeps the transcript across views and a reload, and never convenes a Council by being opened', async () => {
    localStorage.setItem('verdell-product-project', project.id);
    vi.mocked(verdellApi.productProjects).mockResolvedValue([{ ...project, councils: [earlier] }]);
    const first = render(<ProductShell />);
    await openCouncil();
    expect(await screen.findByText('Cold.')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'WORKSHOP' }));
    expect(screen.queryByText('Cold.')).toBeNull();
    await openCouncil();
    expect(screen.getByText('Cold.')).toBeTruthy();
    first.unmount();

    render(<ProductShell />);
    await openCouncil();
    expect(await screen.findByText('Cold.')).toBeTruthy();
    expect(messages()).toEqual(['Warm or cold shadows?', 'Cold.', 'Warm.', 'Warm.']);
    expect(verdellApi.createCouncil).not.toHaveBeenCalled();
  });

  it('continues the same Council from the bottom composer, one round per message, in order', async () => {
    localStorage.setItem('verdell-product-project', project.id);
    let councils = [earlier];
    vi.mocked(verdellApi.productProjects).mockImplementation(async () => [{ ...project, councils: [...councils].reverse() }]);
    let n = 1;
    vi.mocked(verdellApi.createCouncil).mockImplementation(async input => {
      n += 1;
      const next = round(`council-${n}`, input.question, 100 + n, [said(`m${n}`, 'Mara', `Answer ${n}.`), said(`j${n}`, 'June', `Reply ${n}.`)]);
      councils = [...councils, next];
      return next;
    });
    render(<ProductShell />);
    await openCouncil();
    await screen.findByText('Cold.');
    const box = screen.getByRole('textbox', { name: 'Message the Council' });

    fireEvent.change(box, { target: { value: 'What about the menus?' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await screen.findByText('Answer 2.');
    expect(verdellApi.createCouncil).toHaveBeenCalledTimes(1);
    expect(verdellApi.createCouncil).toHaveBeenLastCalledWith(expect.objectContaining(
      { project_id: project.id, question: 'What about the menus?', agent_ids: ['mara', 'june'], previous_session_id: 'council-1' }));

    fireEvent.change(box, { target: { value: 'And the ending?' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await screen.findByText('Answer 3.');
    expect(verdellApi.createCouncil).toHaveBeenCalledTimes(2);
    expect(verdellApi.createCouncil).toHaveBeenLastCalledWith(expect.objectContaining({ question: 'And the ending?', previous_session_id: 'council-2' }));

    expect(messages()).toEqual(['Warm or cold shadows?', 'Cold.', 'Warm.', 'Warm.',
      'What about the menus?', 'Answer 2.', 'Reply 2.', 'And the ending?', 'Answer 3.', 'Reply 3.']);
    expect(screen.getAllByText('And the ending?')).toHaveLength(1);
  });
});
