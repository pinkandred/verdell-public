/**
 * The only place this UI talks to Verdell.
 *
 * Everything here is the real daemon. There is no mock branch, no fallback
 * response, and no "if the backend is down, pretend" path — a caller that
 * cannot reach Verdell gets a `VerdellApiError`, and it is the caller's job to
 * show that rather than to invent a success.
 *
 * Errors are classified rather than flattened. "The daemon is not running",
 * "the token is wrong", "the planning model is unreachable" and "that outcome
 * could not be turned into work" are four different things to do next, so they
 * are four different `kind`s and not one "something went wrong".
 */

export interface ProductMember {
  id: string; name: string; role: string; specialty: string; personality: string;
  reason: string; philosophy?: string; voice?: string; activity?: string; status?: string;
  /** Who this member will productively disagree with, and about what. */
  tension?: string;
  /** Craft specialists backing this member here (e.g. Godot 2D Gameplay Engineer). */
  crafts?: MemberCraft[];
}
export interface MemberCraft { id: string; name: string; version: string; how: 'assignment' | 'capability'; when?: string }
/** Gameplay work by the Godot 2D Gameplay Engineer: contract, test status, accepted values, review evidence. */
export interface GameplayWork {
  id: string; title: string; status: string; member: string; specialist: string; intent: string;
  feel: string[]; mechanics: string[];
  tests: { pass: number; fail: number; unmeasured: number; judge: number; runs: number; rendered: number };
  failing: string[]; accepted: Record<string, number | string>; evidence: string[]; updated_at: number;
  /** What the specialist saw when it looked at its own captures, and defects it handed to another craft. */
  visual?: { verdict: '' | 'passed' | 'failed' | 'open'; failed: string[]; uncertain: string[] };
  /** Work this craft found but another one owns: routed to the member backed by that craft, or waiting for one. */
  cross_handoffs?: Array<{ craft: string; craft_id: string; issue: string; outcome: string; status: string;
    owner?: string; pending?: string; piece_id?: string; evidence?: string[] }>;
  closed_reason?: string;
}
/** One real reference Verdell proposes, with its provenance and its judgment kept apart.
 *  `medium` is 'image' today; the model allows video, audio, text and objects later. */
export interface PrimeArtifact {
  id: string; origin: 'discovered' | 'user'; kept: boolean; medium: string;
  title: string; creator: string; date: string; domain: string; culture: string;
  description: string; licence: string; source: string; source_url: string;
  image_url: string; thumbnail_url: string;
  contribution: string; role: string;
  /** What the source record establishes, what Verdell reads into it, and what it
   *  proposes here — kept apart so a reading is never mistaken for an observation.
   *  `rationale`/`relevance` are the older single-blob fields on preserved drafts. */
  grounding?: string; interpretation?: string; hypothesis?: string;
  rationale?: string; relevance?: string;
  file_id?: string;
  /** One of the few references the direction cannot do without, and why. Verdell's judgement, not Chris's pin. */
  prime?: boolean; prime_reason?: string;
  /** What the search that found it was looking for, and how a far-out search bridges back to the idea. */
  seeking?: string; bridge?: string;
  /** How the picture was found. `original_page_unresolved` is Verdell recording
   *  that Google printed no readable source for this result, rather than
   *  inventing one. */
  provenance?: { original_page_unresolved?: boolean; query?: string; result_number?: number; [key: string]: unknown };
}
/** One proposed project colour, synthesised from the whole constellation. */
export interface PaletteSwatch { name: string; hex: string; role?: string }
export interface BriefConstraint { text: string; kind: 'must' | 'avoid'; origin: string }
export interface AestheticDirection {
  summary?: string; palette?: string; shape?: string; texture?: string; composition?: string;
  motion?: string; typography?: string; atmosphere?: string; avoid?: string;
  silhouette?: string; lighting?: string; camera?: string; environment?: string; density?: string; motifs?: string;
  /** The prose palette made concrete, so the user approves colours they saw. */
  swatches?: PaletteSwatch[];
}
/** An open idea in the sidebar. `unproposed` means the conversation has begun
 *  but has not produced a proposal yet — it is still saved and still reachable. */
export interface ProductIdea {
  session: string; id: string; name: string; objective: string;
  references: number; updated: number; turns: number; unproposed: boolean;
}

export interface ProductProposal {
  id: string; project_id: string; name: string; objective: string; status: string;
  collective: ProductMember[]; phases: Array<{ title: string; outcome: string }>;
  approach: string;
  direction?: string;
  approach_steps?: string[];
  artifacts?: PrimeArtifact[]; aesthetic?: AestheticDirection; relationship?: string;
  /** The session this proposal belongs to, so its pictures are fetched from there
   *  even in the render where the selected session has already changed. */
  session?: string;
  brief?: string; constraints?: BriefConstraint[];
  constraint_conflict?: string; synthesis_stale?: boolean;
  /** What this proposal will actually hand back, when what the Collective can
   *  execute is narrower than what the brief asked for. Written by Verdell, not
   *  by the model that wrote the plan. */
  delivery?: string;
  /** The core creative idea the proposal grows from. */
  proposition?: string;
  first_objective?: { title: string; outcome: string } | null;
  /** How the work gets made: images, Godot, writing. */
  production?: string[];
  /** Reference distance: 0 grounded, 1 curious, 2 strange, 3 far. */
  strangeness?: number;
  research?: ProposalResearch;
}
/** How the proposal was researched, in product words. */
export interface ProposalResearch {
  queries: string[]; looked_at: number; references: number; primes: number;
  web_notes: string; web_sources: Array<{ title: string; url: string }>; note: string;
}
/** Verdell away thinking: the background research and synthesis that turns a seed into a proposal. */
export interface Crystallizing {
  id: string; status: string; mode: 'seed' | 'reroll' | 'direction' | string; stage: string; detail: string;
  direction: string; started_at: number; queries: string[]; looked_at: number; found: number; error: string;
}
export interface ProductAttention {
  id: string; kind: string; title: string; detail: string; council_id?: string;
  /** Answers this item accepts, e.g. approve/reject, retry/dismiss, confirm. */
  options?: string[]; project_id?: string;
  // Written by the classifier that knew what kind of blocker this was.
  // `needs_user` false means the item is here to be seen, not answered.
  category?: string; needs_user?: boolean; action?: string; remedy?: string;
}
export interface ProductFile {
  id: string; name: string; kind: string; source: string; mime_type: string; has_bytes: boolean;
  job_id?: string; status?: string; made_by?: string; artifact_kind?: string;
  /** "version 2 of 3" for takes and revisions of one piece of work; "only version" otherwise. */
  version?: string; made_with?: string; directed_by?: string; companion_of?: string; sources?: string[];
}
export interface ArtifactVersion {
  version: number; artifact_id: string; title: string; kind: string; media_type: string; status: string;
  marks: string[]; made_by: string; directed_by: string; how: Record<string, string | number>; from: string[]; at: number;
}
export interface GodotStatus {
  project_path: string; godot?: string; editor_open?: boolean; editor_project?: string; opened_by_verdell?: boolean;
  display?: string; addon?: boolean; mcp?: string; mcp_tools?: number; mcp_error?: string;
}
export interface ProductionState {
  godot: GodotStatus;
}
export interface SeeingState {
  routes: Array<{ scope: string; scope_id: string; role: string; account: string; model: string; sees: boolean }>;
  vision_route: { configured: boolean; model: string; error: string };
  declared: Record<string, string[]>;
}
/** Real work running now in the runtime. */
export interface ProductActivity {
  id?: string; name: string; detail: string; kind?: string; title?: string; activity?: string;
  helpers?: number; project?: string; live?: boolean;
}
export interface ProductOutcome { id?: string; title: string; summary: string; member?: string; kind?: string; artifact_ids?: string[] }
export interface ProductSchedule {
  id: string; title: string; when: string; instructions: string; status: string; next_run: string;
  last_run: string; last_status: string; last_result: string; running: boolean; member: string;
  project_id: string; project: string;
}
export interface ProductStudio {
  active: ProductActivity[]; needs_you: ProductAttention[]; recent: ProductOutcome[];
  schedules: ProductSchedule[]; files: ProductFile[];
}
export interface ConnectionView {
  name: string; label: string; kind: string; enabled: boolean; project_path: string;
  projects: string[] | string; status: string; tools: number; error: string;
}
export interface ConnectionsState {
  mcp_available: boolean; servers: ConnectionView[];
}
export interface EnvironmentState {
  backend: 'local' | 'docker'; image: string; max_parallel: number;
  folders: Array<{ path: string; mode: 'read' | 'write' }>;
}
export interface ProductObjective {
  id: string; title: string; intent: string; completion_criteria: string[]; status: string;
  handed_over?: boolean;
}
export interface ProductWorkPiece {
  id: string; title: string; description: string; status: string;
  summary: string; collaborators: string[]; file_ids: string[];
  owner_id?: string; owner?: string; artifact_expectation?: string;
  depends_on?: Array<{ id: string; title: string; status?: string }>; sort_order?: number;
  result?: string; activity?: string; can_run?: boolean; work_id?: string;
}
export interface ProductProject {
  id: string; name: string; status: string; objective: string; collective: ProductMember[];
  current_objective?: ProductObjective | null;
  planning?: { status: string };
  workbench: ProductWorkPiece[];
  active: ProductActivity[]; needs_you: ProductAttention[];
  recent: ProductOutcome[]; files: ProductFile[]; schedules?: ProductSchedule[];
  deliverables: ProductFile[]; councils: CouncilRecord[];
  artifacts?: PrimeArtifact[]; aesthetic?: AestheticDirection; relationship?: string;
  constraints?: BriefConstraint[];
  /** The approved creative direction: the proposition, Chris's own words, the first objective proposed with it. */
  proposition?: string; brief?: string; first_objective?: { title: string; outcome: string } | null;
  production_approach?: string[];
  /** The working systems this project is worked in, and its LAB folder when it has one: one project, two systems. */
  systems?: string[]; lab?: { folder: string } | null;
  canon?: Array<{ id: string; category: string; title: string; content: string; source: string }>;
  production?: ProductionState;
  gameplay?: GameplayWork[];
  /** Concept Phase: exploratory artifacts after proposal approval, before production. */
  concept?: ConceptPhase | null;
}
export interface ConceptCandidate {
  id: string; artifact_id: string; label: string; title: string; purpose: string;
  kind: string; medium: string; form: string; owner: string; status: string;
  iteration?: number; retain?: string; direction?: string;
  producer?: string; capability?: string; fidelity?: string; fidelity_drop?: boolean;
  fidelity_note?: string; craft?: string;
  file?: ProductFile;
}
export interface ConceptPhase {
  id: string; status: string; exploring: string; rationale: string; iteration: number;
  attempts?: number; error?: string; direction?: Array<{ kind?: string; text?: string; retain?: string }>;
  established: boolean; established_at?: number;
  candidates: ConceptCandidate[]; accepted: ConceptCandidate[]; history?: ConceptCandidate[];
}
export interface ProductReply {
  reply: string; proposal?: ProductProposal | null; project_id?: string; council_question?: string;
  member_name?: string; deferred?: boolean;
  /** Verdell has gone to research and shape a proposal; it lands in the session when ready. */
  crystallizing?: Crystallizing | null;
  concept?: ConceptPhase | null;
  objective?: ProductObjective | null;
  /** The turn is still working (tools, research). The reply lands in the session when it finishes. */
  pending?: boolean; steered?: boolean;
}
export interface SessionState {
  proposal: ProductProposal | null; messages: Array<{ role: string; content: string; author?: string }>;
  working?: boolean; activity?: string; work_id?: string;
  crystallizing?: Crystallizing | null;
  concept?: ConceptPhase | null;
}

export type JobState = 'queued' | 'working' | 'needs_user' | 'done' | 'failed';

export interface ProviderDescription {
  id: string;
  family?: string;
  label?: string;
  base_url?: string;
  default_model?: string;
  api_key_env?: string;
  /** The *name* of the variable the key lives in. Never the key. */
  credential_ref?: string;
  credential_present?: boolean;
  credential_required?: boolean;
  /** Off without being forgotten. Routes naming it refuse rather than divert. */
  enabled?: boolean;
  adapter_available?: boolean;
  missing?: boolean;
  /** api_key | subscription | local */
  auth_kind?: string;
  /** Local runtime reachability. Undefined when not applicable. */
  reachable?: boolean;
}

/** Where a route is written down. An agent's own route lives on the agent. */
export type RouteScope = 'global' | 'project';

/** Every role that resolves through the one resolver. */
export type RouteRole =
  | 'conversation'
  | 'planning'
  | 'worker'
  | 'reviewer'
  | 'deliverable_review'
  | 'vision'
  | 'reasoning';

export const ROUTE_ROLES: readonly RouteRole[] = [
  'conversation',
  'planning',
  'worker',
  'reviewer',
  'deliverable_review',
  'vision',
  'reasoning',
];

/** Orchestration roles, which are the Advanced half of the routing UI. */
export const ORCHESTRATION_ROLES: readonly RouteRole[] = [
  'planning',
  'worker',
  'reviewer',
  'deliverable_review',
  'vision',
  'reasoning',
];

export type ExecutionBackend = 'provider' | 'claude-code' | 'codex';

export interface ConfiguredRoute {
  scope: string;
  scope_id: string;
  role: string;
  account: string;
  model: string;
  origin: string;
  fallback: string;
  backend?: ExecutionBackend;
}

/** One precedence layer the resolver considered, and whether it could serve. */
export interface RouteCandidate {
  account: string;
  model: string;
  origin: string;
  fallback: string;
  backend?: ExecutionBackend;
  usable: boolean;
  refused?: string;
}

/** Why there is no route. Never carries a credential reference or a value. */
export interface RouteRefusal {
  role: string;
  category: string;
  account: string;
  needs_user: boolean;
  detail: string;
}

export interface EffectiveRoute {
  role: string;
  considered: RouteCandidate[];
  resolved: {
    account: string;
    model: string;
    origin: string;
    fallback: string;
    backend?: ExecutionBackend;
    requested_model?: string;
    actual_model?: string;
    actual_provider?: string;
  } | null;
  refusal?: RouteRefusal;
}

export interface RouteBody {
  account: string;
  model: string;
  fallback_account: string;
  fallback_model: string;
  backend?: ExecutionBackend;
}

export interface IntegrationDescription {
  id: string;
  label: string;
  description: string;
  credential_ref: string;
  credential_present: boolean;
  credential_required: boolean;
  state: 'connected' | 'needs_credential' | 'unavailable' | 'optional';
  reason: string;
}

export interface CapabilityInfo {
  name: string;
  kind?: string;
  description?: string;
  dispatchable?: boolean;
  available?: boolean;
}

export interface OrchestrationSettingsView {
  planning_agent: string;
  max_output_tokens: number;
  executive_backend?: ExecutiveBackend;
}

export type ExecutiveBackend = ExecutionBackend;

export interface ClaudeCodeStatus {
  installed: boolean;
  authenticated: boolean;
  subscription: string;
  ready: boolean;
  reason: string;
}

export type ModelAvailability = 'available' | 'unavailable' | 'unknown';

export type PriceKind = 'free' | 'paid' | 'variable' | 'unknown';

export interface ProviderModel {
  id: string;
  name?: string;
  description?: string;
  context_length?: number;
  input_modalities?: string[];
  output_modalities?: string[];
  supported_parameters?: string[];
  pricing_prompt?: string | number;
  pricing_completion?: string | number;
  pricing?: Record<string, unknown>;
  free?: boolean;
  price_kind?: PriceKind;
  variant?: string;
  base_id?: string;
  router?: boolean;
  catalog_missing?: boolean;
  catalog_version?: string;
  availability?: ModelAvailability;
  reason?: string;
}

export interface CodexStatus {
  installed: boolean;
  authenticated: boolean;
  subscription: string;
  ready: boolean;
  reason: string;
  models: string[];
  discovery?: string;
}

export interface VerdellSettings {
  orchestration?: OrchestrationSettingsView;
  readonly?: {
    claude_code?: ClaudeCodeStatus;
    codex?: CodexStatus;
    [key: string]: unknown;
  };
  [section: string]: unknown;
}

export interface AutonomyState {
  profile: string;
  custom_json?: string;
  custom?: Record<string, unknown>;
}

export interface CreateProviderInput {
  family: string;
  label?: string;
  id?: string;
  baseUrl?: string;
  defaultModel?: string;
  secret?: string;
}

export interface CreateAgentInput {
  name: string;
  description?: string;
  providerAccount?: string;
  model?: string;
  reasoningRoute?: string;
}

/** An agent as the daemon publishes it. Never carries a credential. */
export interface AgentSummary {
  id: string;
  name: string;
  description: string;
  enabled: boolean;
  reasoning_route: string;
  model: string;
  provider: ProviderDescription | null;
  philosophy: string;
  directives: string;
  capabilities: string[];
  created_at: number;
  updated_at: number;
  projects?: Array<{ id: string; name: string }>;
}

export interface CouncilRecord {
  id: string; project_id: string; chapter_id: string; job_id: string; question: string;
  status: string; recommendation: string; created_at: number; updated_at: number;
  participants: Array<{ agent_id: string; name: string | null }>;
  messages: Array<{ id: string; agent_id: string; speaker: string; body: string; kind: string; created_at: number }>;
}

export interface HealthReport {
  status: string;
  version: string;
  bind: string;
  provider: string;
  model: string;
  tools: number;
}

export type ApiErrorKind =
  /** Nothing answered. The daemon is not running, or the proxy cannot reach it. */
  | 'disconnected'
  /** No token, or the wrong one. */
  | 'unauthorized'
  /** The daemon answered, and there is no such Job. */
  | 'not_found'
  /** The configured planning model could not be reached. */
  | 'planner_unavailable'
  /** The planner's answer was cut off by its output budget. */
  | 'planner_truncated'
  /** The planner could not turn this outcome into work. */
  | 'unplannable'
  /** The request itself was rejected. */
  | 'rejected'
  /** The daemon failed in a way it did not classify. */
  | 'server';

export class VerdellApiError extends Error {
  readonly kind: ApiErrorKind;
  readonly status: number;
  readonly detail: string;

  constructor(kind: ApiErrorKind, status: number, detail: string) {
    super(detail || kind);
    this.name = 'VerdellApiError';
    this.kind = kind;
    this.status = status;
    this.detail = detail;
  }

  /** One short line a person can act on, without losing what actually happened. */
  get humanMessage(): string {
    switch (this.kind) {
      case 'disconnected':
        return 'Verdell is not answering. The daemon may not be running.';
      case 'unauthorized':
        return 'Verdell rejected this connection. The bearer token is missing or wrong.';
      case 'not_found':
        return 'Verdell has no record of that.';
      case 'planner_unavailable':
        return `The planning model is unavailable, so nothing was planned. ${this.detail}`;
      case 'planner_truncated':
        return `The planner ran out of output budget before it finished. ${this.detail}`;
      case 'unplannable':
        return `Verdell could not turn that into work. ${this.detail}`;
      case 'rejected':
        return `Verdell rejected the request. ${this.detail}`;
      default:
        return `Verdell failed while handling that. ${this.detail}`;
    }
  }
}

function classify(status: number, detail: string): VerdellApiError {
  if (status === 401 || status === 403) return new VerdellApiError('unauthorized', status, detail);
  if (status === 404) return new VerdellApiError('not_found', status, detail);
  if (status === 422) return new VerdellApiError('unplannable', status, detail);
  if (status === 502) return new VerdellApiError('planner_truncated', status, detail);
  if (status === 503) return new VerdellApiError('planner_unavailable', status, detail);
  if (status >= 500) return new VerdellApiError('server', status, detail);
  return new VerdellApiError('rejected', status, detail);
}

async function detailOf(response: Response): Promise<string> {
  try {
    const body = await response.json();
    const detail = (body as { detail?: unknown }).detail;
    if (typeof detail === 'string') return detail;
    if (detail !== undefined) return JSON.stringify(detail);
    return JSON.stringify(body);
  } catch {
    return response.statusText || `HTTP ${response.status}`;
  }
}

export class VerdellApi {
  private readonly baseUrl: string;
  private readonly fetchImpl: typeof fetch;

  constructor(baseUrl = '/api', fetchImpl?: typeof fetch) {
    this.baseUrl = baseUrl.replace(/\/$/, '');
    // Wrapped rather than stored directly: `globalThis.fetch` called as a
    // method of this object is an illegal invocation in a browser, and it
    // fails as a thrown TypeError — which this client would then have
    // reported as "the daemon is not answering".
    this.fetchImpl =
      fetchImpl ?? ((input: RequestInfo | URL, init?: RequestInit) => globalThis.fetch(input, init));
  }

  private async request<T>(
    path: string,
    init: RequestInit = {},
    signal?: AbortSignal
  ): Promise<T> {
    let response: Response;
    try {
      response = await this.fetchImpl(`${this.baseUrl}${path}`, {
        ...init,
        signal,
        headers: {
          Accept: 'application/json',
          ...(init.body ? { 'Content-Type': 'application/json' } : {}),
          ...(init.headers || {}),
        },
      });
    } catch (error) {
      // A thrown fetch is a transport failure, which is the one case where
      // there is no daemon answer to classify. Aborts are re-thrown as
      // themselves so a cancelled poll is not reported as a dead backend.
      if ((error as Error)?.name === 'AbortError') throw error;
      throw new VerdellApiError('disconnected', 0, (error as Error)?.message || 'no response');
    }
    if (!response.ok) throw classify(response.status, await detailOf(response));
    if (response.status === 204) return undefined as T;
    return (await response.json()) as T;
  }

  async productProjects(signal?: AbortSignal): Promise<ProductProject[]> {
    return (await this.request<{ projects: ProductProject[] }>('/v1/product/projects', {}, signal)).projects;
  }
  productDrafts(): Promise<ProductIdea[]> {
    return this.request<{ drafts: ProductIdea[] }>('/v1/product/drafts').then(body => body.drafts);
  }
  productSession(session: string): Promise<SessionState> {
    return this.request(`/v1/product/sessions/${encodeURIComponent(session)}`);
  }
  productStudio(signal?: AbortSignal): Promise<ProductStudio> {
    return this.request('/v1/product/studio', {}, signal);
  }
  stopWork(workId: string): Promise<Record<string, unknown>> {
    return this.request(`/v1/product/work/${encodeURIComponent(workId)}/stop`, { method: 'POST' });
  }
  guideWork(workId: string, text: string): Promise<Record<string, unknown>> {
    return this.request(`/v1/product/work/${encodeURIComponent(workId)}/guide`, { method: 'POST', body: JSON.stringify({ text }) });
  }
  retryWork(workId: string): Promise<Record<string, unknown>> {
    return this.request(`/v1/product/work/${encodeURIComponent(workId)}/retry`, { method: 'POST' });
  }
  runPiece(project: string, piece: string): Promise<Record<string, unknown>> {
    return this.request(`/v1/product/projects/${encodeURIComponent(project)}/pieces/${encodeURIComponent(piece)}/run`, { method: 'POST' });
  }
  handOver(project: string, on: boolean): Promise<Record<string, unknown>> {
    return this.request(`/v1/product/projects/${encodeURIComponent(project)}/hand-over`, { method: 'POST', body: JSON.stringify({ on }) });
  }
  // ── LAB ──────────────────────────────────────────────────────────────────
  labProjects(): Promise<LabProjectCard[]> {
    return this.request<{ projects: LabProjectCard[] }>('/v1/lab/projects').then(b => b.projects);
  }
  labCreateProject(folder: string, title = '', projectId = ''): Promise<LabProjectCard> {
    return this.request('/v1/lab/projects', { method: 'POST', body: JSON.stringify({ folder, title, project_id: projectId }) });
  }
  labFolders(): Promise<LabFolder[]> {
    return this.request<{ folders: LabFolder[] }>('/v1/lab/folders').then(b => b.folders);
  }
  labShape(text: string, signal?: AbortSignal, project = ''): Promise<{ mode: LabMode; reason: string; to?: string; role?: string; builds?: boolean }> {
    return this.request(`/v1/lab/shape?text=${encodeURIComponent(text)}&project=${encodeURIComponent(project)}`, {}, signal);
  }
  interaction(project = ''): Promise<InteractionView> {
    return this.request(project ? `/v1/projects/${encodeURIComponent(project)}/interaction` : '/v1/interaction');
  }
  putInteraction(patch: StyleValues & { preset?: string; clear?: string[] }, project = ''): Promise<InteractionView> {
    return this.request(project ? `/v1/projects/${encodeURIComponent(project)}/interaction` : '/v1/interaction',
      { method: 'PUT', body: JSON.stringify(patch) });
  }
  clearProjectInteraction(project: string): Promise<InteractionView> {
    return this.request(`/v1/projects/${encodeURIComponent(project)}/interaction`, { method: 'DELETE' });
  }
  projectFocus(project: string, signal?: AbortSignal): Promise<FocusView> {
    return this.request(`/v1/projects/${encodeURIComponent(project)}/focus`, {}, signal);
  }
  labPulse(project: string, signal?: AbortSignal): Promise<LabPulse> {
    return this.request(`/v1/lab/projects/${encodeURIComponent(project)}/pulse`, {}, signal);
  }
  labThread(project: string, signal?: AbortSignal): Promise<LabThread> {
    return this.request(`/v1/lab/projects/${encodeURIComponent(project)}/thread`, {}, signal);
  }
  labSend(project: string, text: string, mode: LabMode | '' = '', materials: string[] = []): Promise<{ turn?: LabTurn; steered?: boolean }> {
    return this.request(`/v1/lab/projects/${encodeURIComponent(project)}/turns`, { method: 'POST', body: JSON.stringify({ text, mode, materials }) });
  }
  // ── project materials (the same API any client uses: desktop, phone) ──────
  materials(project: string, filter: { role?: string; family?: string; q?: string; limit?: number } = {}, signal?: AbortSignal): Promise<{ materials: Material[]; next: number | null }> {
    const query = new URLSearchParams(Object.entries(filter).filter(([, v]) => v !== undefined && v !== '').map(([k, v]) => [k, String(v)]));
    return this.request(`/v1/projects/${encodeURIComponent(project)}/materials?${query.toString()}`, {}, signal);
  }
  async addMaterial(project: string, file: File | Blob, name: string, extra: { system?: string; role?: string; note?: string } = {}): Promise<Material> {
    const query = new URLSearchParams({ name, ...Object.fromEntries(Object.entries(extra).filter(([, v]) => v)) as Record<string, string> });
    const body = await this.request<{ material: Material }>(`/v1/projects/${encodeURIComponent(project)}/materials?${query.toString()}`,
      { method: 'POST', body: file, headers: { 'Content-Type': file.type || 'application/octet-stream' } });
    return body.material;
  }
  material(id: string): Promise<Material & { memories: LabMemory[]; versions: { id: string; name: string; state: string; created_at: number; size: number }[] }> {
    return this.request(`/v1/materials/${encodeURIComponent(id)}`);
  }
  updateMaterial(id: string, patch: Partial<Pick<Material, 'role' | 'state' | 'note' | 'name'>> & { access?: Record<string, unknown> }): Promise<Material> {
    return this.request(`/v1/materials/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify(patch) });
  }
  materialUrl(material: Pick<Material, 'urls'>, download = false): string {
    return `${this.baseUrl}${download ? material.urls.download : material.urls.content}`;
  }
  labStop(project: string): Promise<{ stopped: boolean }> {
    return this.request(`/v1/lab/projects/${encodeURIComponent(project)}/stop`, { method: 'POST' });
  }
  labTurn(turn: string): Promise<LabTurn & { diff: string }> {
    return this.request(`/v1/lab/turns/${encodeURIComponent(turn)}`);
  }
  labTurnAction(turn: string, action: 'approve' | 'discard' | 'undo' | 'redo' | 'prove' | 'try' | 'keep' | 'set-aside' | 'here' | 'show'): Promise<Record<string, unknown>> {
    return this.request(`/v1/lab/turns/${encodeURIComponent(turn)}/${action}`, { method: 'POST' });
  }
  labFallback(turn: string, answer: { accept?: boolean; retry?: boolean; route_id?: string }): Promise<{ turn: LabTurn }> {
    return this.request(`/v1/lab/turns/${encodeURIComponent(turn)}/fallback`, { method: 'POST', body: JSON.stringify(answer) });
  }
  fallback(): Promise<FallbackView> {
    return this.request('/v1/fallback');
  }
  putFallback(patch: Partial<FallbackPreferences> & { text?: string }): Promise<FallbackView & { said: string }> {
    return this.request('/v1/fallback', { method: 'PUT', body: JSON.stringify(patch) });
  }
  home(visit = true): Promise<HomeView> {
    return this.request(`/v1/home${visit ? '' : '?visit=false'}`);
  }
  homeSay(text: string): Promise<HomeReply> {
    return this.request('/v1/home/say', { method: 'POST', body: JSON.stringify({ text }) });
  }
  homeResume(projectId = ''): Promise<HomeResume> {
    return this.request('/v1/home/resume', { method: 'POST', body: JSON.stringify({ project_id: projectId }) });
  }
  homeAnswer(itemId: string, response: string): Promise<{ ok: boolean; project_id: string }> {
    return this.request('/v1/home/answer', { method: 'POST', body: JSON.stringify({ item_id: itemId, response }) });
  }
  labRoom(turn: string): Promise<LabRoom> {
    return this.request(`/v1/lab/turns/${encodeURIComponent(turn)}/room`);
  }
  labSayToAgent(agent: string, text: string): Promise<{ agent: LabAgent }> {
    return this.request(`/v1/lab/agents/${encodeURIComponent(agent)}/say`, { method: 'POST', body: JSON.stringify({ text }) });
  }
  labKeepAnyway(turn: string): Promise<{ turn: LabTurn }> {
    return this.request(`/v1/lab/turns/${encodeURIComponent(turn)}/keep?anyway=true`, { method: 'POST' });
  }
  labKeepAgent(turn: string, agent: string): Promise<{ turn: LabTurn }> {
    return this.request(`/v1/lab/turns/${encodeURIComponent(turn)}/keep?agent_id=${encodeURIComponent(agent)}`, { method: 'POST' });
  }
  labAdjust(turn: string, text: string): Promise<{ turn: LabTurn }> {
    return this.request(`/v1/lab/turns/${encodeURIComponent(turn)}/adjust`, { method: 'POST', body: JSON.stringify({ text }) });
  }
  labSetProof(project: string, proof: LabProofCommand[]): Promise<{ proof: LabProofCommand[] }> {
    return this.request(`/v1/lab/projects/${encodeURIComponent(project)}/proof`, { method: 'PUT', body: JSON.stringify({ proof }) });
  }
  labCloseSession(project: string): Promise<{ session: LabSession | null }> {
    return this.request(`/v1/lab/projects/${encodeURIComponent(project)}/sessions/close`, { method: 'POST' });
  }
  labReconsolidate(session: string): Promise<{ session: LabSession }> {
    return this.request(`/v1/lab/sessions/${encodeURIComponent(session)}/consolidate`, { method: 'POST' });
  }
  labBrain(project: string): Promise<LabBrain> {
    return this.request(`/v1/lab/projects/${encodeURIComponent(project)}/brain`);
  }
  labAddMemory(project: string, text: string, kind = 'decision'): Promise<LabMemory> {
    return this.request(`/v1/projects/${encodeURIComponent(project)}/brain`, { method: 'POST', body: JSON.stringify({ text, kind }) });
  }
  labEditMemory(memory: string, patch: Partial<Pick<LabMemory, 'text' | 'pinned' | 'status' | 'kind'>>): Promise<LabMemory> {
    return this.request(`/v1/brain/memory/${encodeURIComponent(memory)}`, { method: 'PATCH', body: JSON.stringify(patch) });
  }
  labModel(project: string): Promise<LabModelSettings> {
    return this.request(`/v1/lab/projects/${encodeURIComponent(project)}/model`);
  }
  labSetModel(project: string, account = '', model = ''): Promise<LabModelView> {
    return this.request(`/v1/lab/projects/${encodeURIComponent(project)}/model`, { method: 'PUT', body: JSON.stringify({ account, model }) });
  }
  projectBrain(project: string): Promise<LabBrain> {
    return this.request(`/v1/projects/${encodeURIComponent(project)}/brain`);
  }
  projectLabFolders(project: string): Promise<{ folders: { folder: string; why: string }[] }> {
    return this.request(`/v1/projects/${encodeURIComponent(project)}/lab-folders`);
  }
  projectCloseSession(project: string): Promise<{ session: LabSession | null }> {
    return this.request(`/v1/projects/${encodeURIComponent(project)}/sessions/close`, { method: 'POST' });
  }
  projectJoinCollective(project: string): Promise<{ systems: string[] }> {
    return this.request(`/v1/projects/${encodeURIComponent(project)}/systems`, { method: 'POST', body: JSON.stringify({ system: 'collective' }) });
  }
  unattended(projectId = ''): Promise<{ scheduled: ScheduledWork[]; settings: { enabled: boolean; continue_approved: boolean } }> {
    return this.request(`/v1/unattended${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ''}`);
  }
  changeUnattended(id: string, action: 'pause' | 'resume' | 'cancel' | 'run_now'): Promise<ScheduledWork> {
    return this.request(`/v1/unattended/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify({ action }) });
  }
  practiceLibrary(params: { q?: string; projectId?: string } = {}): Promise<{ practices: LibraryPractice[] }> {
    const query = new URLSearchParams();
    if (params.q) query.set('q', params.q);
    if (params.projectId) query.set('project_id', params.projectId);
    const qs = query.toString();
    return this.request(`/v1/practice-library${qs ? `?${qs}` : ''}`);
  }
  editLibraryPractice(id: string, patch: { pinned?: boolean; status?: 'active' | 'retired' }): Promise<LibraryPractice> {
    return this.request(`/v1/practice-library/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify(patch) });
  }
  promotePractice(id: string): Promise<{ promoted: boolean; why?: string; library_id?: string }> {
    return this.request(`/v1/brain/practices/${encodeURIComponent(id)}/promote`, { method: 'POST' });
  }
  keepPracticeLocal(id: string): Promise<{ practice_id: string; scope: string }> {
    return this.request(`/v1/brain/practices/${encodeURIComponent(id)}/keep-local`, { method: 'POST' });
  }
  practice(id: string): Promise<Practice> {
    return this.request(`/v1/brain/practices/${encodeURIComponent(id)}`);
  }
  editPractice(id: string, patch: { pinned?: boolean; status?: 'active' | 'demoted'; correction?: Record<string, string> }): Promise<Practice> {
    return this.request(`/v1/brain/practices/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify(patch) });
  }
  labRemember(project: string, query = ''): Promise<{ query: string; results: LabRecall[]; materials?: RecalledMaterial[]; practices?: Practice[] }> {
    return this.request(`/v1/projects/${encodeURIComponent(project)}/remember`, { method: 'POST', body: JSON.stringify({ query }) });
  }
  labUseRecalled(project: string, texts: string[], materials: string[] = []): Promise<{ recalled: string[]; attached: Material[] }> {
    return this.request(`/v1/projects/${encodeURIComponent(project)}/remember/use`, { method: 'POST', body: JSON.stringify({ texts, materials }) });
  }
  labKeepRecalled(project: string, recall: { text: string; kind?: string; session_id?: string; message_id?: string }): Promise<LabMemory> {
    return this.request(`/v1/projects/${encodeURIComponent(project)}/remember/keep`, { method: 'POST', body: JSON.stringify(recall) });
  }
  // ── Time Machine: one project history for every system ──
  historyAsk(project: string, question: string, materialId = ''): Promise<HistoryAnswer> {
    return this.request(`/v1/projects/${encodeURIComponent(project)}/history/ask`, { method: 'POST', body: JSON.stringify({ question, material_id: materialId }) });
  }
  historyEvent(id: string): Promise<HistoryEventDetail> {
    return this.request(`/v1/history/events/${encodeURIComponent(id)}`);
  }
  historyRestorePlan(project: string, body: { text?: string; event_id?: string; which?: 'before' | 'after'; material_id?: string }): Promise<HistoryAnswer> {
    return this.request(`/v1/projects/${encodeURIComponent(project)}/history/restore`, { method: 'POST', body: JSON.stringify({ text: 'restore', ...body }) });
  }
  historyRestoreConfirm(planId: string, acceptRisk = false): Promise<{ event: HistoryEvent; restored: string[]; removed: string[]; proof: { passed: boolean | null; note?: string; verdict?: string } }> {
    return this.request(`/v1/history/restore/${encodeURIComponent(planId)}/confirm`, { method: 'POST', body: JSON.stringify({ accept_risk: acceptRisk }) });
  }
  historyRestoreUndo(eventId: string): Promise<{ event: HistoryEvent }> {
    return this.request(`/v1/history/events/${encodeURIComponent(eventId)}/undo`, { method: 'POST' });
  }
  respondAttention(itemId: string, response: string): Promise<Record<string, unknown>> {
    return this.request(`/v1/product/attention/${encodeURIComponent(itemId)}`, { method: 'POST', body: JSON.stringify({ response }) });
  }
  reviewArtifact(artifactId: string, decision: 'accept' | 'revise' | 'reject', note = ''): Promise<Record<string, unknown>> {
    return this.request(`/v1/product/artifacts/${encodeURIComponent(artifactId)}/review`, { method: 'POST', body: JSON.stringify({ decision, note }) });
  }
  markArtifact(artifactId: string, mark: 'prime' | 'reference' | 'deliverable', on = true, note = ''): Promise<Record<string, unknown>> {
    return this.request(`/v1/product/artifacts/${encodeURIComponent(artifactId)}/mark`, { method: 'POST', body: JSON.stringify({ mark, on, note }) });
  }
  addProjectCanon(project: string, input: { title: string; content?: string; category?: string; source_artifact_id?: string }): Promise<Record<string, unknown>> {
    return this.request(`/v1/product/projects/${encodeURIComponent(project)}/canon`, { method: 'POST', body: JSON.stringify(input) });
  }
  listSchedules(): Promise<ProductSchedule[]> {
    return this.request<{ schedules: ProductSchedule[] }>('/v1/schedules').then(body => body.schedules ?? []);
  }
  patchSchedule(id: string, patch: { paused?: boolean; when?: string; when_text?: string; title?: string; instructions?: string }): Promise<ProductSchedule> {
    return this.request<{ schedule: ProductSchedule }>(`/v1/schedules/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify(patch) }).then(b => b.schedule);
  }
  deleteSchedule(id: string): Promise<void> {
    return this.request(`/v1/schedules/${encodeURIComponent(id)}`, { method: 'DELETE' });
  }
  runSchedule(id: string): Promise<void> {
    return this.request(`/v1/schedules/${encodeURIComponent(id)}/run`, { method: 'POST' });
  }
  connections(): Promise<ConnectionsState> {
    return this.request('/v1/settings/connections');
  }
  addConnection(input: { kind: string; project_path?: string; name?: string; command?: string; args?: string[]; url?: string }): Promise<Record<string, unknown>> {
    return this.request('/v1/settings/connections', { method: 'POST', body: JSON.stringify(input) });
  }
  reconnectConnections(): Promise<ConnectionsState> {
    return this.request('/v1/settings/connections/reconnect', { method: 'POST' });
  }
  removeConnection(name: string): Promise<void> {
    return this.request(`/v1/settings/connections/${encodeURIComponent(name)}`, { method: 'DELETE' });
  }
  usage(): Promise<import('../components/settings/SubscriptionUsage').UsageView> {
    return this.request('/v1/usage');
  }
  seeing(): Promise<SeeingState> {
    return this.request('/v1/settings/seeing');
  }
  declareVisionModel(provider: string, model: string, sees: boolean): Promise<SeeingState> {
    return this.request('/v1/settings/seeing/models', { method: 'PUT', body: JSON.stringify({ provider, model, sees }) });
  }
  artifactVersions(artifactId: string): Promise<ArtifactVersion[]> {
    return this.request<{ versions: ArtifactVersion[] }>(`/v1/product/artifacts/${encodeURIComponent(artifactId)}/versions`).then(b => b.versions ?? []);
  }
  production(projectId: string): Promise<ProductionState> {
    return this.request(`/v1/product/projects/${encodeURIComponent(projectId)}/production`);
  }
  /** Back a member with a craft specialist in this project ('' releases it). */
  setMemberCraft(memberId: string, specialistId: string, projectId = ''): Promise<{ crafts: MemberCraft[] }> {
    return this.request(`/v1/product/members/${encodeURIComponent(memberId)}/craft`, { method: 'PUT', body: JSON.stringify({ specialist_id: specialistId, project_id: projectId }) });
  }
  setProduction(projectId: string, input: { godot_project_path?: string }): Promise<ProductionState> {
    return this.request(`/v1/product/projects/${encodeURIComponent(projectId)}/production`, { method: 'PUT', body: JSON.stringify(input) });
  }
  godotEditor(projectId: string, action: 'open' | 'close'): Promise<GodotStatus> {
    return this.request(`/v1/product/projects/${encodeURIComponent(projectId)}/godot/${action}`, { method: 'POST' });
  }
  environment(): Promise<EnvironmentState> {
    return this.request('/v1/settings/environment');
  }
  setEnvironment(input: { backend?: string; image?: string; max_parallel?: number }): Promise<EnvironmentState> {
    return this.request('/v1/settings/environment', { method: 'PUT', body: JSON.stringify(input) });
  }
  addFolder(path: string, mode: 'read' | 'write'): Promise<EnvironmentState> {
    return this.request('/v1/settings/folders', { method: 'POST', body: JSON.stringify({ path, mode }) });
  }
  removeFolder(path: string): Promise<EnvironmentState> {
    return this.request(`/v1/settings/folders?path=${encodeURIComponent(path)}`, { method: 'DELETE' });
  }
  productMessage(session: string, text: string, projectId = '', fileIds: string[] = []): Promise<ProductReply> {
    return this.request('/v1/product/messages', { method: 'POST', body: JSON.stringify({
      session_id: session, text, project_id: projectId, file_ids: fileIds,
    }) });
  }
  approveProduct(session: string, proposal: string): Promise<ProductReply> {
    return this.request('/v1/product/approve', { method: 'POST', body: JSON.stringify({ session_id: session, proposal_id: proposal }) });
  }
  /** Reroll; with `direction`, reroll with direction ("more 60s acid poster, less DMT geometry"). */
  rerollProduct(session: string, proposal: string, direction = ''): Promise<ProductReply> {
    return this.request('/v1/product/reroll', { method: 'POST', body: JSON.stringify({ session_id: session, proposal_id: proposal, direction }) });
  }
  cancelCrystallization(session: string): Promise<{ cancelled: boolean; crystallizing?: Crystallizing | null }> {
    return this.request('/v1/product/crystallization/cancel', { method: 'POST', body: JSON.stringify({ session_id: session }) });
  }
  deferProduct(session: string, proposal: string): Promise<ProductReply> {
    return this.request('/v1/product/defer', { method: 'POST', body: JSON.stringify({ session_id: session, proposal_id: proposal }) });
  }
  decideConcept(projectId: string, action: string, extra: { direction?: string; retain?: string; candidate_ids?: string[]; labels?: string[] } = {}): Promise<ProductReply> {
    return this.request(`/v1/product/projects/${encodeURIComponent(projectId)}/concept`, {
      method: 'POST', body: JSON.stringify({ action, direction: extra.direction || '', retain: extra.retain || '',
        candidate_ids: extra.candidate_ids || [], labels: extra.labels || [] }),
    });
  }
  referenceImageUrl(session: string, artifactId: string): string {
    return `${this.baseUrl}/v1/product/references/${encodeURIComponent(session)}/${encodeURIComponent(artifactId)}/content`;
  }
  productReference(session: string, artifactId: string, action: 'keep' | 'release' | 'remove'): Promise<{ proposal: ProductProposal }> {
    return this.request('/v1/product/references', { method: 'POST', body: JSON.stringify({ session_id: session, artifact_id: artifactId, action }) });
  }
  contributeReference(session: string, file: File, note = ''): Promise<{ proposal: ProductProposal }> {
    const query = new URLSearchParams({ session_id: session, name: file.name, note });
    return this.request(`/v1/product/references/upload?${query.toString()}`, {
      method: 'POST', body: file,
      headers: { 'Content-Type': file.type || 'application/octet-stream' },
    });
  }
  productAttention(project: string, item: ProductAttention, response: string): Promise<ProductReply> {
    return this.request(`/v1/product/projects/${encodeURIComponent(project)}/attention`, { method: 'POST', body: JSON.stringify({ kind: item.kind, id: item.id, response }) });
  }

  health(signal?: AbortSignal): Promise<HealthReport> {
    return this.request<HealthReport>('/health', {}, signal);
  }

  async listAgents(signal?: AbortSignal): Promise<AgentSummary[]> {
    const body = await this.request<{ agents: AgentSummary[] }>('/v1/agents', {}, signal);
    return body.agents ?? [];
  }

  async deleteAgent(agentId: string, signal?: AbortSignal): Promise<void> {
    await this.request(`/v1/agents/${encodeURIComponent(agentId)}`, { method: 'DELETE' }, signal);
  }

  async listCouncils(projectId: string, signal?: AbortSignal): Promise<CouncilRecord[]> {
    const body = await this.request<{ councils: CouncilRecord[] }>(`/v1/councils?project_id=${encodeURIComponent(projectId)}`, {}, signal);
    return body.councils ?? [];
  }

  async createCouncil(input: { project_id: string; question: string; agent_ids: string[]; chapter_id?: string; job_id?: string; previous_session_id?: string }, signal?: AbortSignal): Promise<CouncilRecord> {
    const body = await this.request<{ council: CouncilRecord }>('/v1/councils', { method: 'POST', body: JSON.stringify(input) }, signal);
    return body.council;
  }

  async putAutonomy(
    profile: string,
    custom: Record<string, unknown> = {},
    signal?: AbortSignal
  ): Promise<void> {
    await this.request('/v1/autonomy', { method: 'PUT', body: JSON.stringify({ profile, custom }) }, signal);
  }

  async getAutonomy(signal?: AbortSignal): Promise<AutonomyState | null> {
    const body = await this.request<{ autonomy: AutonomyState | null }>('/v1/autonomy', {}, signal);
    return body.autonomy;
  }

  async putProjectAutonomy(projectId: string, profile: string, custom: Record<string, unknown> = {}): Promise<void> {
    await this.request(`/v1/projects/${encodeURIComponent(projectId)}/autonomy`, {
      method: 'PUT', body: JSON.stringify({ profile, custom }),
    });
  }

  async getPresentation(signal?: AbortSignal): Promise<{
    experience: string;
    appearance: string;
    expression: string;
    resolved_expression: string;
    lexicon: Record<string, string>;
    visibility: Record<string, unknown>;
  }> {
    return this.request('/v1/presentation', {}, signal);
  }

  async putPresentationSettings(
    patch: { experience?: string; appearance?: string; expression?: string },
    signal?: AbortSignal
  ): Promise<{ experience: string; appearance: string; expression: string; resolved_expression: string }> {
    return this.request('/v1/settings/presentation', {
      method: 'PUT',
      body: JSON.stringify(patch),
    }, signal);
  }

  async uploadLibraryFile(
    projectId: string,
    file: File,
    kind: 'image' | 'video' | 'audio' | 'doc' | 'code',
    signal?: AbortSignal
  ): Promise<Record<string, unknown>> {
    const query = new URLSearchParams({ name: file.name, kind });
    const body = await this.request<{ file: Record<string, unknown> }>(
      `/v1/projects/${encodeURIComponent(projectId)}/library/upload?${query.toString()}`,
      {
        method: 'POST',
        body: file,
        headers: { 'Content-Type': file.type || 'application/octet-stream' },
      },
      signal
    );
    return body.file;
  }

  libraryContentUrl(projectId: string, fileId: string): string {
    return `${this.baseUrl}/v1/projects/${encodeURIComponent(projectId)}/library/${encodeURIComponent(fileId)}/content`;
  }

  async listProviders(signal?: AbortSignal): Promise<ProviderDescription[]> {
    const body = await this.request<{ providers: ProviderDescription[] }>(
      '/v1/providers',
      {},
      signal
    );
    return body.providers ?? [];
  }

  async createProvider(
    input: CreateProviderInput,
    signal?: AbortSignal
  ): Promise<ProviderDescription> {
    const payload: Record<string, string> = { family: input.family };
    if (input.label) payload.label = input.label;
    if (input.id) payload.id = input.id;
    if (input.baseUrl) payload.base_url = input.baseUrl;
    if (input.defaultModel) payload.default_model = input.defaultModel;
    if (input.secret) payload.secret = input.secret;
    const body = await this.request<{ provider: ProviderDescription }>(
      '/v1/providers',
      { method: 'POST', body: JSON.stringify(payload) },
      signal
    );
    return body.provider;
  }

  async putProviderCredential(
    accountId: string,
    secret: string,
    signal?: AbortSignal
  ): Promise<{ id: string; credential_present: boolean }> {
    return this.request(
      `/v1/providers/${encodeURIComponent(accountId)}/credential`,
      { method: 'PUT', body: JSON.stringify({ secret }) },
      signal
    );
  }

  async deleteProviderCredential(
    accountId: string,
    signal?: AbortSignal
  ): Promise<{ id: string; credential_present: boolean }> {
    return this.request(
      `/v1/providers/${encodeURIComponent(accountId)}/credential`,
      { method: 'DELETE' },
      signal
    );
  }

  async deleteProvider(accountId: string, signal?: AbortSignal): Promise<void> {
    await this.request(`/v1/providers/${encodeURIComponent(accountId)}`, { method: 'DELETE' }, signal);
  }

  async updateProvider(
    accountId: string,
    patch: { enabled?: boolean; default_model?: string; label?: string },
    signal?: AbortSignal
  ): Promise<ProviderDescription> {
    const body = await this.request<{ provider: ProviderDescription }>(
      `/v1/providers/${encodeURIComponent(accountId)}`,
      { method: 'PATCH', body: JSON.stringify(patch) },
      signal
    );
    return body.provider;
  }

  // ------------------------------------------------------------------ routes
  //
  // A route is configuration and holds no secret, so all of this is as readable
  // as the provider list. None of it can be made to return a credential.

  async listRoutes(signal?: AbortSignal): Promise<ConfiguredRoute[]> {
    const body = await this.request<{ routes: ConfiguredRoute[] }>(
      '/v1/providers/routes/configured',
      {},
      signal
    );
    return body.routes ?? [];
  }

  /** `-` is how the daemon spells "no scope id" and "this scope's default". */
  async setRoute(
    scope: RouteScope,
    scopeId: string,
    role: RouteRole | '',
    body: RouteBody,
    signal?: AbortSignal
  ): Promise<ConfiguredRoute> {
    return this.request<ConfiguredRoute>(
      `/v1/providers/routes/${scope}/${encodeURIComponent(scopeId || '-')}/${role || '-'}`,
      { method: 'PUT', body: JSON.stringify(body) },
      signal
    );
  }

  async clearRoute(
    scope: RouteScope,
    scopeId: string,
    role: RouteRole | '',
    signal?: AbortSignal
  ): Promise<void> {
    await this.request(
      `/v1/providers/routes/${scope}/${encodeURIComponent(scopeId || '-')}/${role || '-'}`,
      { method: 'DELETE' },
      signal
    );
  }

  /** What would answer, every layer considered, and which one won. */
  async effectiveRoute(
    role: RouteRole,
    options: { agentId?: string; projectId?: string } = {},
    signal?: AbortSignal
  ): Promise<EffectiveRoute> {
    const query = new URLSearchParams();
    if (options.agentId) query.set('agent_id', options.agentId);
    if (options.projectId) query.set('project_id', options.projectId);
    const suffix = query.toString() ? `?${query.toString()}` : '';
    return this.request<EffectiveRoute>(
      `/v1/providers/routes/effective/${role}${suffix}`,
      {},
      signal
    );
  }

  // ------------------------------------------------------------ integrations

  async listIntegrations(signal?: AbortSignal): Promise<IntegrationDescription[]> {
    const body = await this.request<{ integrations: IntegrationDescription[] }>(
      '/v1/integrations',
      {},
      signal
    );
    return body.integrations ?? [];
  }

  /**
   * The secret travels in the body and is discarded by the caller immediately.
   * Never a query parameter: a URL is logged, cached and shown in devtools.
   */
  async putIntegrationCredential(
    integrationId: string,
    secret: string,
    signal?: AbortSignal
  ): Promise<{ id: string; credential_present: boolean }> {
    return this.request(
      `/v1/integrations/${encodeURIComponent(integrationId)}/credential`,
      { method: 'PUT', body: JSON.stringify({ secret }) },
      signal
    );
  }

  async deleteIntegrationCredential(
    integrationId: string,
    signal?: AbortSignal
  ): Promise<{ id: string; credential_present: boolean }> {
    return this.request(
      `/v1/integrations/${encodeURIComponent(integrationId)}/credential`,
      { method: 'DELETE' },
      signal
    );
  }

  async listProviderModels(
    accountId: string,
    signal?: AbortSignal
  ): Promise<ProviderModel[]> {
    const body = await this.request<{ models: ProviderModel[] }>(
      `/v1/providers/${encodeURIComponent(accountId)}/models`,
      {},
      signal
    );
    return body.models ?? [];
  }

  async listCapabilities(signal?: AbortSignal): Promise<CapabilityInfo[]> {
    const body = await this.request<{ capabilities: CapabilityInfo[] }>(
      '/v1/capabilities',
      {},
      signal
    );
    return body.capabilities ?? [];
  }

  async updateAgent(
    agentId: string,
    fields: { providerAccount?: string; model?: string; description?: string; enabled?: boolean },
    signal?: AbortSignal
  ): Promise<AgentSummary> {
    const payload: Record<string, unknown> = {};
    if (fields.providerAccount !== undefined) payload.provider_account = fields.providerAccount;
    if (fields.model !== undefined) payload.model = fields.model;
    if (fields.description !== undefined) payload.description = fields.description;
    if (fields.enabled !== undefined) payload.enabled = fields.enabled;
    const body = await this.request<{ agent: AgentSummary }>(
      `/v1/agents/${encodeURIComponent(agentId)}`,
      { method: 'PATCH', body: JSON.stringify(payload) },
      signal
    );
    return body.agent;
  }

  async getSettings(signal?: AbortSignal): Promise<VerdellSettings> {
    return this.request<VerdellSettings>('/v1/settings', {}, signal);
  }

  async patchSettings(
    patch: Record<string, unknown>,
    signal?: AbortSignal
  ): Promise<{ ok: boolean; settings: VerdellSettings; restart_required: string[] }> {
    return this.request('/v1/settings', { method: 'PATCH', body: JSON.stringify(patch) }, signal);
  }

  /** Register a new agent. Provider and model are optional. */
  async createAgent(
    name: string,
    description = '',
    extra: Omit<CreateAgentInput, 'name' | 'description'> = {},
    signal?: AbortSignal
  ): Promise<AgentSummary> {
    const payload: Record<string, string> = { name, description };
    if (extra.providerAccount) payload.provider_account = extra.providerAccount;
    if (extra.model) payload.model = extra.model;
    if (extra.reasoningRoute) payload.reasoning_route = extra.reasoningRoute;
    const body = await this.request<{ agent: AgentSummary }>(
      '/v1/agents',
      { method: 'POST', body: JSON.stringify(payload) },
      signal
    );
    return body.agent;
  }

  startConversation(
    input: { sessionId?: string; agentId?: string; route?: string; projectContext?: string },
    signal?: AbortSignal
  ): Promise<{ conversation_id: string; session_id: string; agent_id?: string; status: string }> {
    return this.request('/v1/conversations', {
      method: 'POST',
      body: JSON.stringify({
        session_id: input.sessionId || 'default',
        agent_id: input.agentId || '',
        route: input.route || '',
        project_context: input.projectContext || '',
      }),
    }, signal);
  }

  async listMessages(
    conversationId: string,
    signal?: AbortSignal
  ): Promise<Array<{ role: string; content: string }>> {
    const body = await this.request<{ messages: Array<{ role: string; content: string }> }>(
      `/v1/conversations/${encodeURIComponent(conversationId)}/messages`,
      {},
      signal
    );
    return body.messages ?? [];
  }

  async sendTurn(conversationId: string, userText: string, signal?: AbortSignal): Promise<string> {
    let response: Response;
    try {
      response = await this.fetchImpl(
        `${this.baseUrl}/v1/conversations/${encodeURIComponent(conversationId)}/turns`,
        {
          method: 'POST',
          signal,
          headers: { Accept: 'application/x-ndjson', 'Content-Type': 'application/json' },
          body: JSON.stringify({ user_text: userText }),
        }
      );
    } catch (error) {
      if ((error as Error)?.name === 'AbortError') throw error;
      throw new VerdellApiError('disconnected', 0, (error as Error)?.message || 'no response');
    }
    if (!response.ok) throw classify(response.status, await detailOf(response));
    const raw = await response.text();
    let text = '';
    let completed = '';
    for (const line of raw.split('\n')) {
      if (!line.trim()) continue;
      try {
        const event = JSON.parse(line) as Record<string, unknown>;
        const payload = (event.payload || event) as Record<string, unknown>;
        const type = String(event.type || event.event || '');
        const piece = typeof payload.text === 'string' ? payload.text
          : typeof payload.content === 'string' ? payload.content
          : typeof event.text === 'string' ? event.text : '';
        if (type === 'assistant.pending') {
          completed = '';
        } else if (type === 'assistant.complete' || type === 'message.complete') {
          completed = piece;
        } else if (type === 'assistant.delta' || type === 'message.delta' || !type) {
          text += piece;
        }
      } catch {
        continue;
      }
    }
    return completed || text;
  }

}

export type CastingDisposition = 'create' | 'use_existing' | 'restore' | 'reincarnate';

export interface Candidate {
  id: string;
  session_id: string;
  slot_id: string;
  generation: number;
  superseded_by?: string;
  name: string;
  role: string;
  philosophy: string;
  aesthetic: string;
  temperament: string;
  voice: string;
  kernel: string;
  casting_note: string;
  disposition: CastingDisposition;
  existing_agent_id: string;
  parent_agent_id: string;
  restore_mode?: string;
  inherited_lesson_ids?: string[];
  inheritance_rationale?: string;
  direction?: string;
  preserved_from_previous?: string[];
  changed_from_previous?: string[];
  authored_manually?: boolean;
  created_at: number;
}


// ── LAB ────────────────────────────────────────────────────────────────────
export type LabMode = 'think' | 'act' | 'propose' | 'try' | 'show';
export interface LabProjectCard { id: string; name: string; folder: string; languages: string[]; status: 'working' | 'needs_you' | 'idle'; last_active: number; systems?: string[] }
export interface LabFolder { folder: string; name: string; known: boolean }
export interface LabProofCommand { label: string; command: string; timeout?: number; kind?: string }
export interface LabProofResult { label: string; command: string; passed: boolean; exit_code: number | null; seconds: number; output: string; timed_out: boolean }
export interface LabProposal { title: string; summary: string; approach: string[]; touches: string[]; leaves_alone: string[]; proof: string[]; risks: string[]; size: 'small' | 'medium' | 'large'; review?: boolean; note: string;
  team?: { settled_by: string; with: string; direction: string }; design_review?: { member_id: string; name: string; role: string }; adjustments?: string[]; proposed_at?: number; route?: { model?: string; provider?: string } }
export interface LabChangedFile { path: string; added: number; removed: number; binary: boolean }
export interface LabTurn {
  id: string; mode: LabMode; text: string; shaped_by: 'verdell' | 'you'; proposal: LabProposal | null; checkpoint: boolean;
  state: string; created_at: number; updated_at: number;
  changes: { files?: LabChangedFile[]; repairs?: number; undone?: boolean; truncated?: boolean; kept?: string[]; conflicts?: string[];
    review?: { by?: string; verdict?: string; approved?: boolean; findings?: number; fixing?: boolean; fixed?: boolean; declined?: boolean; clear?: boolean; skipped?: string };
    outside_scope?: string[]; scope_checked?: boolean };
  proof: { passed?: boolean | null; results?: LabProofResult[]; note?: string; at?: number; where?: 'experiment' | 'folder' };
  context: { reason?: string; route_plan?: RoutePlan; error?: string; model?: string; provider?: string; routed?: string; choice_note?: string; in_experiment?: boolean;
    team?: { kind: 'review' | 'compare' | 'contest' | 'together' | 'look'; names: string[]; members?: string[]; stage?: string; check?: string; approved?: boolean } | null; kept_label?: string;
    specialist?: { member_id: string; name: string; role: string; craft: string }; scope?: { craft_name: string; covers: string; writes: string[] } | null; scope_note?: string; tools?: Record<string, number>; memories_used?: string[]; recalled_used?: number; grant?: string[]; workspace?: string;
    fallback?: TurnFallback; fallback_offer?: FallbackOffer | Record<string, never>; provider_failure?: ProviderFailure; fallback_note?: string };
  experiment: 'open' | 'kept' | 'discarded' | null; parent_id: string;
  evidence: { verdict: string; shown: boolean | null; artifacts: { id: string; title: string; media_type: string; kind: string }[]; closed?: string[] } | null;
  choice: LabChoice | null;
  agents?: LabAgent[];
}
export interface LabAgent {
  id: string; role: 'reviewer' | 'investigator' | 'contender' | 'designer' | 'implementer'; label: string; model: string; account: string; state: string;
  report: string; created_at: number; updated_at: number;
  outcome: { files?: LabChangedFile[]; proof?: { passed: boolean; results: LabProofResult[] }; tools?: Record<string, number>; said?: string[]; model?: string; provider?: string; rounds?: { stage: string; text: string }[] };
  diff?: string;
}
export interface LabRoom { turn: LabTurn; team: { kind: 'review' | 'compare' | 'contest' | 'together' | 'look'; names: string[] } | null; lead: { label: string; model: string; provider: string; state: string } | null; agents: LabAgent[] }
export interface LabChoice { account: string; model: string; label: string; asked_for: string; by?: string; standing?: boolean; only?: boolean }
/** A route as provider resilience names it: never a credential, never a raw error. */
export interface FallbackRoute { route_id: string; account: string; model: string; label: string; tier: string; source: string }
export interface ProviderFailure { failure_class: string; account: string; model: string; status: number | null; retryable: boolean; summary: string; resets_at: number | null; user_action: boolean; incident: boolean }
export interface TurnFallback extends FallbackRoute { from: FallbackRoute; failure: ProviderFailure; reason: string; by: 'auto' | 'rule' | 'you'; at: number }
export interface FallbackOffer { options: FallbackRoute[]; message: string; reason: string; why: string; failure: ProviderFailure; from: FallbackRoute; stage: string }
export interface FallbackPreferences { mode: 'auto' | 'ask' | 'off'; rules: { when: string; use: string }[]; never: string[]; ask_costlier: boolean; allow_openrouter: boolean }
export interface FallbackView { preferences: FallbackPreferences; health: { account: string; model: string; state: string; failure_class: string; summary: string; since: number; until: number }[] }
export interface LabModelView { automatic: { model?: string; provider?: string; error?: string }; chosen: LabChoice | null }
export interface LabModelSettings extends LabModelView { options: { account: string; label: string; models: string[] }[] }
export interface LabMemory { id: string; kind: string; text: string; why: string; status: string; pinned: boolean; source: Record<string, unknown>; replaces: string; created_at: number; updated_at: number; materials?: MaterialRef[] }
export type MaterialFamily = 'image' | 'video' | 'audio' | 'document' | 'web' | 'archive' | 'model' | 'code' | 'data' | 'text' | 'binary';
export type MaterialRole = 'reference' | 'source' | 'deliverable' | 'evidence' | 'generated' | 'working' | 'asset';
/** A pointer to a project material: enough to show it and fetch it. */
export interface MaterialRef { id: string; name: string; family: MaterialFamily; role: MaterialRole; state: string; media_type: string; urls: { self: string; content: string; download: string } }
/** A project material: a durable project object, never a path. */
export interface Material extends MaterialRef {
  project_id: string; original_name: string; size: number; content_hash: string; origin: string; system: string; note: string;
  by: { id: string; name: string; kind: 'person' | 'verdell' | 'member' }; made_in: { turn_id?: string; execution_id?: string; device?: string };
  created_at: number; updated_at: number; access: { scope: string; summary: string }; replaces: string; replaced_by: string;
  detected: { mismatch?: string; executable?: boolean }; history: { relation: string; actor: string; note: string; at: number }[]; previewable: boolean;
}
export interface RecalledMaterial extends MaterialRef { by: Material['by']; created_at: number; memories: string[] }
export interface LabSession { id: string; title: string; started_at: number; ended_at: number; summary: string; consolidation: { applied?: { op: string; text: string; kind: string }[]; error?: string } }
export interface LabWorking { work_id: string; activity: string; mode: LabMode; turn_id: string; experiment?: boolean }
export interface LabPulse {
  project: { id: string; name: string; folder: string; stack: { languages: string[]; markers: string[]; notes: string[] }; missing: boolean };
  git: { git: boolean; branch: string; dirty: string[]; commits: { hash: string; subject: string; at: number }[] };
  state: string; threads: LabMemory[]; settled: LabMemory[]; systems?: string[]; working: LabWorking | null; needs_you: ProductAttention[];
  proposal: LabTurn | null; experiment: (LabTurn & { agents?: LabAgent[] }) | null; last_result: LabTurn | null; last_session: LabSession | null; model: LabModelView;
  proof: LabProofCommand[]; brain_size: number; suggestions: string[];
  /** Attention mode only: the one next thing, what can wait, the objective and where Chris was. */
  focus?: FocusView | null;
}
/** What matters now in a project, from its own state (no model call). */
export interface FocusView {
  next: { key: string; kind: string; action: string; why: string } | null;
  later: string[]; waiting: number;
  objective: { text: string; confirmed: boolean; source: 'you' | 'project' | 'inferred' } | null;
  recovery: string | null;
  adhd_mode?: boolean;
}
/** Verdell's style and attention mode: global, and a project's differences from it. */
export type StyleDimension = 'length' | 'tone' | 'formality' | 'candor' | 'initiative';
export interface StyleValues extends Partial<Record<StyleDimension, string>> { instruction?: string; adhd_mode?: boolean }
export interface InteractionView {
  global: StyleValues; override: StyleValues; effective: StyleValues & { instruction: string; adhd_mode: boolean };
  overridden: string[]; dimensions: Record<StyleDimension, string[]>;
  presets: Record<string, { label: string; values: Record<StyleDimension, string> }>;
}
/** Why a LAB turn ran where it did: bounded factors, never reasoning. */
export interface RoutePlan { tier: 'light' | 'standard' | 'deep' | 'chosen'; label: string; reason: string; by: string; escalated?: boolean }
export interface LabThread { messages: { id: string; role: 'user' | 'assistant'; content: string; at: number; author?: string; materials?: Material[] }[]; turns: LabTurn[]; working: LabWorking | null; recalled: string[] }
export interface LabBrain {
  active: LabMemory[]; history: LabMemory[]; sessions: LabSession[]; proof?: LabProofCommand[]; kinds: string[];
  canon?: { id: string; title: string; content: string; category: string }[];
  evidence?: { id: string; system: string; kind: string; title: string; verdict: string; passed: boolean | null; artifact_ids: string[]; created_at: number }[];
  decisions?: { id: string; kind: string; title: string; response: string; at: number }[];
  systems?: string[];
  practices?: Practice[]; practice_history?: Practice[];
}
/** Practice Memory: how the project has learned to succeed, with the evidence that proved it. */
export interface Practice {
  id: string; kind: 'method' | 'avoid'; title: string;
  body: { situation?: string; method: string; why?: string; applies_when?: string; prerequisites?: string; pitfalls?: string[];
    avoid?: { do_not: string; because: string }[]; proposed_refinements?: { title: string; method: string; at: number }[] };
  triggers: string[]; strength: string[]; evidence: { kind: string; note?: string; title?: string; verdict?: string; passed?: boolean | null }[];
  materials: MaterialRef[]; source: { by?: string; turn_id?: string; session_id?: string; files?: string[] };
  status: string; pinned: boolean; replaces: string; replaced_by: string; related: { replacement?: string; avoid?: string[]; library_id?: string };
  created_at: number; updated_at: number; history?: Practice[]; uses?: number;
  /** ``project`` (this project's), ``reusable_candidate`` (may become a reusable technique), ``project_only`` (kept here). */
  scope?: string; reusable?: boolean;
}
/** A reusable technique: what Verdell learned about a kind of problem, across projects. Advice, not project truth. */
export interface LibraryPractice {
  id: string; title: string; body: Practice['body'] & { not_when?: string }; triggers: string[]; families: string[];
  status: 'active' | 'superseded' | 'retired'; pinned: boolean; strength: string[];
  learned_from: string[]; reused_in: string[]; failed_in: string[]; not_for: string[]; replaced_by: string;
  created_at: number; updated_at: number;
}
/** Project Time Machine: what happened, from the project's own records. */
export interface HistoryEvent {
  id: string; at: number; when: string; kind: string; weight: number; summary: string; who: string; system: string;
  precision: 'exact' | 'approximate'; ref: { kind: string; id: string }; files?: string[]; restorable?: boolean;
  steps?: number; asked?: string; role?: string; said?: string;
}
export interface HistoryProvenance { kind: string; id: string; at: number; label: string; precision?: string; excerpt?: string }
export interface HistorySnapshot {
  at: number; when: string; code: { checkpoint: string; restorable: boolean; from: string; when?: string; note?: string } | null;
  canon: { id: string; title: string }[]; decisions: { id: string; kind: string; text: string }[];
  practices: { id: string; title: string; method: string }[]; threads: { id: string; text: string }[];
  proof: { id: string; title: string; verdict: string; passed: boolean | null }[]; materials: { id: string; name: string }[];
  needs_you: { id: string; title: string }[]; objective: string | null; session: { id: string; title: string } | null; caveats: string[];
}
export interface HistoryRestorePlan {
  plan_id: string; target: { label: string; checkpoint: string; when: string };
  files: { path: string; action: string; lines_removed: number; lines_restored: number }[];
  diff: string; uncommitted: string[]; unrecorded: string[]; at_risk: string[]; proof: string[]; running: boolean; knowledge: string;
}
export interface HistoryAnswer {
  question?: string; intent?: string; answer: string; compact?: boolean; events?: HistoryEvent[]; more?: number; next_step?: string;
  provenance?: HistoryProvenance[]; caveats?: string[]; snapshot?: HistorySnapshot; reason_recorded?: boolean;
  versions?: { version: number; id: string; title: string; status: string; current_from: number; current_until: number | null; evidence: string[] }[];
  rejected?: { do_not: string; because: string }[]; restore?: HistoryRestorePlan; clarify?: { item_id: string; options: string[] }; refused?: boolean;
}
export interface HistoryEventDetail extends Omit<HistoryEvent, 'restorable'> {
  provenance: HistoryProvenance[]; record: Record<string, unknown> | null; related: HistoryEvent[];
  restorable: { which: 'before' | 'after'; event_id: string; label: string }[];
}
export interface LabRecall { message_id: string; role: string; at: number; snippet: string; text: string; session: string; session_id: string }

/** The base URL the bundle was built against. `/api` is the dev-server proxy. */
export const API_BASE_URL: string =
  (import.meta as { env?: Record<string, string> }).env?.VITE_VERDELL_API_BASE || '/api';

export const verdellApi = new VerdellApi(API_BASE_URL);

/** Verdell Home: what matters now across projects. One request; no paths, no Brain bodies. */
export type HomeSystem = 'lab' | 'collective';
export interface HomeProjectRef { id: string; name: string }
export interface HomeNow {
  action: string; why: string; blocking: boolean; project?: HomeProjectRef; system?: HomeSystem; kind?: string; can_wait?: number;
  /** The Needs You item this Now is, when it is one (shown once, as Now). */
  item_id?: string;
  none?: string; resume?: { project: HomeProjectRef; system: HomeSystem; line: string };
}
export interface HomeNeed {
  id: string; kind: string; project: HomeProjectRef; system: HomeSystem; question: string;
  choices: { label: string; response: string; primary?: boolean }[];
  answer: { via: 'attention' | 'turn' | 'open'; item_id?: string; turn_id?: string; system?: HomeSystem }; at: number;
}
export interface HomeMotion { project: HomeProjectRef; system: HomeSystem; what: string; state: string; who?: string; turn_id?: string; execution_id?: string }
export interface HomeProject {
  id: string; name: string; system: HomeSystem; systems: string[]; about: string; objective_confirmed: boolean; happening: string;
  needs_you: { count: number; first: string }; next: string; momentum: 'needs_you' | 'active' | 'recent' | 'quiet'; last_active: number;
}
export interface HomeRecent { id: string; project: HomeProjectRef; summary: string; kind: string; when: string; at: number }
export interface HomeView {
  now: HomeNow; needs_you: HomeNeed[]; needs_you_more: number; in_motion: HomeMotion[]; projects: HomeProject[];
  quiet: number; recently: HomeRecent[]; since: number; adhd: boolean; scheduled?: number;
}
export interface HomeResume { lines: string[]; project: HomeProjectRef | null; system?: HomeSystem }
export interface HomeReply {
  kind: 'open' | 'history' | 'resume' | 'next' | 'remember' | 'work' | 'ask' | 'know' | 'scheduled'; reply: string;
  project: HomeProjectRef | null; system?: HomeSystem; lines?: string[]; choices?: HomeProjectRef[]; turn_id?: string;
}

/** Work Chris asked for later: said in words, fired by Verdell's clock or a condition, within the scope he gave. */
export interface ScheduledWork {
  /** Which scheduler holds it (project intents, or Hermes-cron member schedules), and what it can do. */
  kind?: 'unattended' | 'cron'; controls?: ('pause' | 'resume' | 'cancel')[];
  id: string; project: { id: string; name: string }; system: string; words: string; when: string;
  state: 'active' | 'running' | 'waiting_you' | 'paused' | 'done' | 'cancelled' | 'expired' | 'completed';
  next: string; next_at: number; waiting_on: string; action: string; scope: string; repeats: string; if_it_fails: string;
  last_result: string; last_run_at: number; runs: number;
}
