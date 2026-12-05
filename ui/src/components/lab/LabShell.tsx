import { Brand } from '../layout/Brand';
import { ThemeControl } from '../layout/ThemeControl';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowRight, Brain, Check, ChevronDown, CircleStop, Eye, FlaskConical, FolderPlus, History, Layers, RotateCcw, RotateCw, X } from 'lucide-react';
import {
  verdellApi, VerdellApiError, LabBrain, LabFolder, LabMemory, LabMode, LabModelSettings, LabProjectCard, LabPulse,
  LabRecall, LabRoom, LabThread, LabTurn, Material, Practice, ProductAttention, RecalledMaterial, type LibraryPractice, type ScheduledWork,
  type FocusView, type HistoryAnswer, type HistoryEvent, type HistoryEventDetail, type HistoryRestorePlan, type HistorySnapshot,
} from '../../lib/api';
import { VerdellStyle } from '../settings/VerdellStyle';
import { FallbackSettings } from '../settings/FallbackSettings';
import { useBackend } from '../../hooks/useBackend';
import { usePresentation } from '../../services/presentation';
import { AttachControls, AttachTray, MaterialChip, MaterialsPanel, useAttachments, type Attachment } from '../materials/Materials';
import { LabInline, LabText } from './LabText';
import './lab.css';

export type System = 'COLLECTIVE' | 'LAB';

const MODE_HINT: Record<LabMode, string> = {
  think: 'Verdell will look into it and answer. Nothing changes.',
  act: 'Verdell will do it now, with a checkpoint, then prove it.',
  propose: 'Verdell will say how it plans to do it first.',
  try: 'Verdell will try it in a separate copy. Your folder stays as it is unless you keep it.',
  show: 'Verdell will run it for real and bring back proof you can see.',
};
const MODE_WORD: Record<LabMode, string> = { think: 'Think', act: 'Do it', propose: 'Plan first', try: 'Try it', show: 'Show me' };
const BUSY_STATES = new Set(['planning', 'working', 'proving', 'repairing', 'reviewing', 'teaming']);
const TEAM_WORD = { review: 'a second agent reviews it', compare: 'two agents look independently', contest: 'two approaches, each in its own copy',
  together: 'working it out with the Collective', look: 'a Collective member looks at it' } as const;
const ROLE_WORD = { reviewer: 'Reviewer', investigator: 'Second opinion', contender: 'Approach', designer: 'Collective', implementer: 'Implementation' } as const;
const STAGE_WORD: Record<string, string> = { reading: 'read', findings: 'findings', settling: 'settled', checking: 'design check', looking: 'look', '': 'report' };
type TurnAction = 'approve' | 'discard' | 'undo' | 'redo' | 'prove' | 'try' | 'keep' | 'set-aside' | 'here' | 'show' | 'room' | 'keep-anyway'
  | 'fallback-continue' | 'fallback-wait' | 'fallback-retry';
const FALLBACK_ANSWER: Record<string, { accept?: boolean; retry?: boolean }> = {
  'fallback-continue': { accept: true }, 'fallback-wait': { accept: false }, 'fallback-retry': { retry: true },
};
/** Answer a turn's question, or run one of its actions. */
function turnCall(turn: LabTurn, action: TurnAction, agent?: string) {
  if (action in FALLBACK_ANSWER) return verdellApi.labFallback(turn.id, FALLBACK_ANSWER[action]);
  if (action === 'keep-anyway') return verdellApi.labKeepAnyway(turn.id);
  if (agent) return verdellApi.labKeepAgent(turn.id, agent);
  return verdellApi.labTurnAction(turn.id, action as Exclude<TurnAction, 'room' | 'keep-anyway' | keyof typeof FALLBACK_ANSWER>);
}

const shortPath = (path: string) => path.replace(/^\/home\/[^/]+/, '~');

export function SystemSwitch({ system, onChange, onHome }: { system: System; onChange: (s: System) => void; onHome?: () => void }) {
  return <div className="system-switch" role="tablist" aria-label="Working system">
    <span className="system-switch-label" aria-hidden="true">MODE</span>
    {onHome && <button role="tab" aria-selected={false} onClick={onHome}>HOME</button>}
    {(['COLLECTIVE', 'LAB'] as System[]).map(s => <button key={s} role="tab" aria-selected={system === s}
      onClick={() => onChange(s)}>{s}</button>)}
  </div>;
}

export function LabShell({ system, onSystem, onMove, onHome }: { system: System; onSystem: (s: System) => void; onMove?: (s: System, projectId: string) => void; onHome?: () => void }) {
  const backend = useBackend();
  const [projects, setProjects] = useState<LabProjectCard[] | null>(null);
  const [projectId, setProjectId] = useState(() => { try { return localStorage.getItem('verdell-lab-project') || ''; } catch { return ''; } });
  const [pulse, setPulse] = useState<LabPulse | null>(null);
  const [thread, setThread] = useState<LabThread | null>(null);
  const [drawer, setDrawer] = useState<'' | 'brain' | 'remember' | 'materials' | 'style'>('');
  const [dragging, setDragging] = useState(false);
  const [opening, setOpening] = useState(false);
  const [inspect, setInspect] = useState('');
  const [roomTurn, setRoomTurn] = useState('');
  const [error, setError] = useState('');
  const [sending, setSending] = useState(false);
  const streamEnd = useRef<HTMLDivElement>(null);

  const fail = useCallback((e: unknown) => {
    if (e instanceof VerdellApiError) { backend.reportFailure(e); setError(e.humanMessage); return; }
    setError(e instanceof Error ? e.message : String(e));
  }, [backend]);

  const loadProjects = useCallback(async () => {
    try {
      const list = await verdellApi.labProjects();
      setProjects(list);
      if (!list.length) setOpening(true);
      else if (!list.some(p => p.id === projectId)) setProjectId(list[0].id);
    } catch (e) { fail(e); }
  }, [projectId, fail]);

  useEffect(() => { void loadProjects(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { try { localStorage.setItem('verdell-lab-project', projectId); } catch { /* private window */ } }, [projectId]);

  const refresh = useCallback(async () => {
    if (!projectId) return;
    try {
      const [p, t] = await Promise.all([verdellApi.labPulse(projectId), verdellApi.labThread(projectId)]);
      setPulse(p); setThread(t);
    } catch (e) { fail(e); }
  }, [projectId, fail]);

  useEffect(() => { setPulse(null); setThread(null); setInspect(''); void refresh(); }, [projectId]); // eslint-disable-line react-hooks/exhaustive-deps

  const busy = Boolean(thread?.working) || Boolean(thread?.turns.some(t => BUSY_STATES.has(t.state)));
  useEffect(() => {
    if (!projectId) return;
    const timer = window.setInterval(() => { void refresh(); }, busy ? 1500 : 6000);
    return () => window.clearInterval(timer);
  }, [projectId, busy, refresh]);

  const messageCount = thread?.messages.length || 0;
  useEffect(() => { streamEnd.current?.scrollIntoView({ block: 'end' }); }, [messageCount, thread?.turns.length]);

  const attachments = useAttachments(projectId, 'lab', fail);
  const send = async (text: string, mode: LabMode | '' = '') => {
    if (!projectId || !text.trim()) return;
    setSending(true); setError('');
    const materials = attachments.ready;
    try { await verdellApi.labSend(projectId, text, mode, materials); attachments.clear(); await refresh(); } catch (e) { fail(e); } finally { setSending(false); }
  };
  const act = async (action: () => Promise<unknown>) => {
    setError('');
    try { await action(); await refresh(); } catch (e) { fail(e); }
  };
  const current = projects?.find(p => p.id === projectId);
  const waiting = pulse?.proposal || null;
  const fresh = !thread || (!thread.messages.length && !thread.turns.length);

  return <div className="lab-shell" data-system="lab">
    <header className="lab-header">
      <div className="lab-brand"><Brand /><SystemSwitch system={system} onChange={onSystem} onHome={onHome} /></div>
      <div className="lab-title">{current ? <><b>{current.name}</b><small title={current.folder}>{shortPath(current.folder)}</small></> : <b>LAB</b>}</div>
      <div className="lab-header-actions"><ThemeControl />
        {pulse && onMove && <button className="lab-quiet" title="The same project, its memory and its history, in the Collective"
          onClick={() => void act(async () => {
            if (!(pulse.systems || []).includes('collective')) await verdellApi.projectJoinCollective(projectId);
            onMove('COLLECTIVE', projectId);
          })}>Open in Collective</button>}
        {pulse && <button className="lab-quiet" onClick={() => setDrawer(d => d === 'materials' ? '' : 'materials')} aria-expanded={drawer === 'materials'}>
          <Layers size={14} /> Materials</button>}
        {pulse && <button className="lab-quiet" onClick={() => setDrawer(d => d === 'brain' ? '' : 'brain')} aria-expanded={drawer === 'brain'}>
          <Brain size={14} /> Brain <span className="lab-count">{pulse.brain_size}</span></button>}
        <span className="lab-connection" data-connected={backend.connection === 'connected'}>{backend.connection === 'connected' ? 'Connected' : 'Reconnecting…'}</span>
      </div>
    </header>
    <div className="lab-layout" data-drawer={drawer || undefined}>
      <nav className="lab-projects" aria-label="LAB projects">
        <h2>PROJECTS</h2>
        {(projects || []).map(p => <button key={p.id} className="lab-project" aria-current={p.id === projectId ? 'true' : undefined}
          onClick={() => { setProjectId(p.id); setOpening(false); }}>
          <span className="lab-dot" data-status={p.status} aria-label={p.status.replace('_', ' ')} />
          <span><b>{p.name}</b><small>{p.languages.join(' · ') || 'folder'}</small></span>
        </button>)}
        <button className="lab-open" onClick={() => setOpening(o => !o)}><FolderPlus size={14} /> Open a project</button>
        <p className="lab-rail-note">Sessions are not listed. What mattered lives in each project's Brain; the rest is one Remember away.</p>
        {projectId && <button className="lab-quiet lab-style-open" aria-expanded={drawer === 'style'}
          onClick={() => setDrawer(d => d === 'style' ? '' : 'style')}>Verdell style</button>}
      </nav>
      <main className="lab-center" onDragOver={e => { if (projectId && e.dataTransfer.types.includes('Files')) { e.preventDefault(); setDragging(true); } }}
        onDragLeave={e => { if (e.currentTarget === e.target) setDragging(false); }}
        onDrop={e => { if (!projectId || !e.dataTransfer.files.length) return; e.preventDefault(); setDragging(false); attachments.addFiles(Array.from(e.dataTransfer.files)); }}>
        {dragging && <div className="drop-hint">Drop to attach to your next message</div>}
        {error && <div role="alert" className="lab-error">{error}<button aria-label="Dismiss" onClick={() => setError('')}><X size={14} /></button></div>}
        {projects === null ? null : opening || !projectId
          ? <OpenProject onOpened={async card => { setOpening(false); await loadProjects(); setProjectId(card.id); }} onError={fail} known={projects} />
          : <>
            <div className="lab-stream">
              {pulse && <Pulse pulse={pulse} compact={!fresh} onSuggest={s => void send(s)} onInspect={setInspect}
                onRespond={(item, r) => void act(() => verdellApi.respondAttention(item.id, r))} />}
              {thread && <Timeline thread={thread} onInspect={setInspect} projectId={projectId}
                onTurn={(turn, action, agent) => action === 'room' ? setRoomTurn(turn.id) : void act(() => turnCall(turn, action, agent))} />}
              <div ref={streamEnd} />
            </div>
            {pulse?.experiment && <ExperimentBar experiment={pulse.experiment} busy={busy}
              onTurn={(turn, action) => action === 'room' ? setRoomTurn(turn.id) : void act(() => turnCall(turn, action))} />}
            <LabComposer disabled={sending || !pulse || pulse.project.missing} working={thread?.working || null}
              attachments={attachments.items} uploading={attachments.uploading} onFiles={attachments.addFiles} onPick={attachments.addMaterial}
              onUnattach={attachments.remove} onError={fail}
              waiting={Boolean(waiting)} experiment={Boolean(pulse?.experiment)} projectId={projectId} onSend={send} onStop={() => void act(() => verdellApi.labStop(projectId))}
              onRemember={() => setDrawer('remember')}
              onFresh={thread && thread.messages.length && !busy ? () => void act(() => verdellApi.labCloseSession(projectId)) : undefined}
              recalled={thread?.recalled.length || 0} />
          </>}
      </main>
      {drawer && projectId && <aside className="lab-drawer" aria-label={drawer === 'brain' ? 'Project Brain' : drawer === 'materials' ? 'Project materials' : drawer === 'style' ? 'Verdell style' : 'Remember'}>
        <button className="lab-drawer-close" aria-label="Close" onClick={() => setDrawer('')}><X size={16} /></button>
        {drawer === 'brain'
          ? <BrainView projectId={projectId} onError={fail} onChanged={() => void refresh()} />
          : drawer === 'style'
          ? <><VerdellStyle projectId={projectId} projectName={current?.name} /><FallbackSettings /></>
          : drawer === 'materials'
          ? <MaterialsPanel projectId={projectId} onError={fail} onAttach={attachments.addMaterial} refreshKey={thread?.messages.length} />
          : <RememberView projectId={projectId} onError={fail} onChanged={() => void refresh()} />}
      </aside>}
    </div>
    {inspect && <Inspect turnId={inspect} onClose={() => setInspect('')} onError={fail} />}
    {roomTurn && <AgentRoom turnId={roomTurn} onClose={() => setRoomTurn('')} onError={fail} />}
  </div>;
}

// ── Focus (attention mode) ───────────────────────────────────────────────────
/** One next thing, where you were, and the objective. What can wait stays folded. */
export function FocusStrip({ focus }: { focus: FocusView }) {
  if (!focus.next && !focus.recovery && !focus.objective) return null;
  return <div className="focus-strip" aria-label="What matters now">
    {focus.recovery && <p className="focus-recovery">{focus.recovery}</p>}
    {focus.objective && <p className="focus-objective"><span className="eyebrow">{focus.objective.confirmed ? 'OBJECTIVE' : 'LIKELY OBJECTIVE'}</span>
      {focus.objective.text}{!focus.objective.confirmed && <small> · say “make that the current objective” to keep it</small>}</p>}
    {focus.next && <p className="focus-next"><span className="eyebrow">NOW</span><b>{focus.next.action}</b><small>{focus.next.why}</small></p>}
    {focus.later.length > 0 && <details className="focus-later"><summary>{focus.waiting} can wait</summary>
      <ul>{focus.later.map(l => <li key={l}>{l}</li>)}</ul></details>}
  </div>;
}

// ── Pulse ────────────────────────────────────────────────────────────────────
function Pulse({ pulse, compact, onSuggest, onInspect, onRespond }: {
  pulse: LabPulse; compact: boolean; onSuggest: (s: string) => void; onInspect: (id: string) => void;
  onRespond: (item: ProductAttention, response: string) => void;
}) {
  const git = pulse.git;
  const last = pulse.last_result;
  const compactSettled = compact ? pulse.settled.length : 0;
  const facts = <div className="pulse-facts">
    {git.git ? <span title={git.dirty.join('\n')}>⎇ {git.branch}{git.dirty.length ? ` · ${git.dirty.length} uncommitted` : ' · clean'}</span> : <span>not a git repository</span>}
    {last && <button className="pulse-proof" data-passed={String(last.proof.passed)} onClick={() => onInspect(last.id)}>
      {last.proof.passed ? 'Last change proven' : last.proof.passed === false ? 'Last change not proven' : 'Last change unverified'}</button>}
    {!pulse.proof.length && <span className="pulse-warn">No proof commands yet</span>}
    {compactSettled > 0 && <span title={pulse.settled.map(m => m.text).join('\n')}>{compactSettled} settled for this project</span>}
  </div>;
  const asks = pulse.needs_you.filter(n => n.needs_user !== false);
  const needs = asks.length > 0 && <section className="needs-you" aria-label="Needs you">
    {asks.map(item => <div key={item.id} className="needs-item">
      <span className="eyebrow">NEEDS YOU</span><b>{item.title}</b>
      {item.detail && <pre>{item.detail}</pre>}
      <div className="lab-actions">
        {(item.options?.length ? item.options : ['approve', 'reject']).map(o =>
          <button key={o} className={o === 'approve' || o === 'allow' || o === 'confirm' ? 'lab-primary' : ''} onClick={() => onRespond(item, o)}>{o[0].toUpperCase() + o.slice(1)}</button>)}
      </div>
    </div>)}
  </section>;
  if (compact) return <div className="pulse pulse-compact">{facts}{needs}</div>;
  return <section className="pulse" aria-label="Project pulse">
    {pulse.focus && <FocusStrip focus={pulse.focus} />}
    <span className="eyebrow">PROJECT PULSE</span>
    <h1 data-long={(pulse.state || '').length > 110 || undefined}>{pulse.state || pulse.project.name}</h1>
    {!pulse.state && !pulse.brain_size && <p className="pulse-lede">Verdell has not worked in this project yet. It knows the folder{pulse.project.stack.languages.length ? ` (${pulse.project.stack.languages.join(', ')})` : ''} and will learn the rest as you work.</p>}
    {pulse.project.missing && <p className="pulse-warn">The project folder is gone: {pulse.project.folder}</p>}
    {facts}
    {needs}
    {pulse.last_session && <div className="pulse-session"><p><History size={13} /> Last session · <b>{pulse.last_session.title}</b></p>
      {pulse.last_session.summary && <p className="pulse-session-summary"><LabInline text={pulse.last_session.summary} /></p>}</div>}
    {pulse.settled.length > 0 && <div className="pulse-threads"><span className="eyebrow">SETTLED HERE</span>
      <ul>{pulse.settled.map(m => <li key={m.id}><LabInline text={m.text} /></li>)}</ul></div>}
    {pulse.threads.length > 0 && <div className="pulse-threads"><span className="eyebrow">OPEN THREADS</span>
      <ul>{pulse.threads.slice(0, 4).map(t => <li key={t.id}><LabInline text={t.text} /></li>)}</ul></div>}
    {pulse.suggestions.length > 0 && <div className="pulse-suggestions">
      {pulse.suggestions.map(s => <button key={s} onClick={() => onSuggest(s)}>{s}<ArrowRight size={13} /></button>)}
    </div>}
  </section>;
}

// ── the thread ───────────────────────────────────────────────────────────────
type Entry = { at: number; key: string; node: JSX.Element };

function Timeline({ thread, onInspect, onTurn, projectId }: {
  thread: LabThread; onInspect: (id: string) => void;
  onTurn: (turn: LabTurn, action: TurnAction, agent?: string) => void; projectId: string;
}) {
  const entries: Entry[] = [];
  thread.messages.forEach(m => entries.push({ at: m.at, key: m.id, node: <div className="lab-message" data-role={m.role} data-member={m.author ? 'true' : undefined}>
    {m.author && <span className="lab-author">{m.author}</span>}
    {m.role === 'user' ? <p>{m.content}</p> : <LabText text={m.content} />}
    {(m.materials || []).length > 0 && <div className="attach-tray">{m.materials!.map(a => <MaterialChip key={a.id} material={a} />)}</div>}</div> }));
  thread.turns.forEach(t => {
    // The decision about how to handle a message sits just under it; results arrive when the proof does.
    // A proposal sits where its latest revision was made, so adjustments read above the plan they changed.
    entries.push({ at: (t.proposal?.proposed_at || t.created_at) + 0.8, key: `${t.id}-shape`, node: <TurnHead turn={t} onTurn={onTurn} /> });
    const settled = !BUSY_STATES.has(t.state) && !['proposed', 'discarded', 'plan_failed'].includes(t.state);
    if (WAITING_ON_PROVIDER.has(t.state))
      entries.push({ at: Math.max(t.updated_at, t.created_at + 1), key: `${t.id}-provider`, node: <FallbackCard turn={t} onTurn={onTurn} /> });
    else if (t.context.team?.kind === 'contest' && t.experiment === 'open' && (t.agents || []).length)
      entries.push({ at: Math.max(t.updated_at, t.created_at + 1), key: `${t.id}-contest`, node: <ContestCard turn={t} onTurn={onTurn} /> });
    else if (t.mode === 'think' && t.context.team?.kind === 'compare' && settled)
      entries.push({ at: Math.max(t.updated_at, t.created_at + 1), key: `${t.id}-room`, node: <p className="turn-chip">
        {(t.agents || []).map(a => a.model).join(' and ')} looked independently · <button className="lab-quiet" onClick={() => onTurn(t, 'room')}>Agent Room</button></p> });
    else if ((t.mode === 'act' || t.mode === 'try') && settled)
      entries.push({ at: Math.max(t.updated_at, t.created_at + 1), key: `${t.id}-result`, node: <TurnResult turn={t} onInspect={onInspect} onTurn={onTurn} /> });
    if (t.mode === 'show' && settled)
      entries.push({ at: Math.max(t.updated_at, t.created_at + 1), key: `${t.id}-evidence`, node: <Evidence turn={t} projectId={projectId} onInspect={onInspect} onTurn={onTurn} /> });
  });
  entries.sort((a, b) => a.at - b.at);
  return <div className="lab-timeline">{entries.map(e => <div key={e.key}>{e.node}</div>)}</div>;
}

const HEAD_WORD: Record<LabMode, string> = {
  think: 'Thinking · nothing will change', act: 'Doing it now · checkpointed', propose: 'Planning',
  try: 'Trying it in a separate copy · your folder is untouched', show: 'Showing it · running the real thing',
};

function TurnHead({ turn, onTurn }: { turn: LabTurn; onTurn: (turn: LabTurn, action: TurnAction) => void }) {
  if (turn.proposal && (turn.state === 'proposed' || turn.mode === 'act' || turn.mode === 'try')) return <ProposalCard turn={turn} onTurn={onTurn} />;
  if (turn.state === 'planning') return <p className="turn-chip" data-mode="propose"><span className="lab-pulse-dot" /> Working out an approach…</p>;
  if (turn.state === 'plan_failed') return <p className="turn-chip" data-state="failed">No plan: {turn.context.error || 'the planner did not answer'}</p>;
  if (turn.state === 'discarded') return <p className="turn-chip">Set aside.</p>;
  const who = turn.context.specialist;
  const label = who ? (turn.context.scope
      ? `${who.name} · ${turn.context.scope.craft_name} · in a separate copy, craft files only`
      : `${who.name} · ${who.role} · a consultation, nothing changes`)
    : turn.context.in_experiment && turn.mode === 'act' ? 'In the experiment · your folder is untouched' : HEAD_WORD[turn.mode];
  return <p className="turn-chip" data-mode={turn.mode} title={turn.context.reason || ''}>{label}{turn.shaped_by === 'you' ? ' · your call' : ''}
    {turn.context.team && <span className="turn-choice"> · {turn.context.team.kind === 'together' || turn.context.team.kind === 'look'
      ? `${(turn.agents || []).map(a => a.label.split(' · ')[0]).filter((v, i, all) => all.indexOf(v) === i).join(' and ') || 'the Collective'} ${turn.context.team.kind === 'look' ? 'looking at it' : 'working it out'}`
      : TEAM_WORD[turn.context.team.kind]}</span>}
    {turn.choice && <span className="turn-choice"> · {turn.choice.label}{turn.choice.by === 'project' ? ' (this project’s choice)' : ''}</span>}
    {turn.context.choice_note && <span className="turn-note"> · {turn.context.choice_note}</span>}
    {turn.context.fallback && <span className="turn-choice" title={turn.context.fallback.failure?.summary || ''}> · {turn.context.fallback.label} · fallback from {turn.context.fallback.from?.label}</span>}
    {turn.context.scope_note && <span className="turn-note"> · {turn.context.scope_note}</span>}
    {turn.state === 'changed_while_thinking' && <b className="turn-warn"> · files changed while thinking</b>}
    {turn.state === 'changed_while_showing' && <b className="turn-warn"> · files changed while showing</b>}</p>;
}

function ProposalCard({ turn, onTurn }: { turn: LabTurn; onTurn: (turn: LabTurn, action: TurnAction) => void }) {
  const p = turn.proposal!;
  const open = turn.state === 'proposed' || turn.state === 'planning';
  return <article className="proposal-card" data-open={open}>
    <header><span className="eyebrow">{p.team ? `SETTLED BY ${p.team.settled_by.toUpperCase()} WITH ${p.team.with.toUpperCase()}` : open ? 'PROPOSAL' : turn.mode === 'try' ? 'PLAN BEING TRIED' : 'APPROVED PLAN'}</span><h3>{p.title}</h3><span className="proposal-size">{p.size}</span></header>
    {p.note && open && <p className="proposal-note"><LabInline text={p.note} /></p>}
    <p><LabInline text={p.summary} /></p>
    {open ? <>
      <ol>{p.approach.map((s, i) => <li key={i}><LabInline text={s} /></li>)}</ol>
      <dl>
        {p.touches.length > 0 && <><dt>Changes</dt><dd><LabInline text={p.touches.join(' · ')} /></dd></>}
        {p.leaves_alone.length > 0 && <><dt>Leaves alone</dt><dd><LabInline text={p.leaves_alone.join(' · ')} /></dd></>}
        {p.proof.length > 0 && <><dt>Proof</dt><dd><LabInline text={p.proof.join(' · ')} /></dd></>}
        {p.risks.length > 0 && <><dt>Watch for</dt><dd><LabInline text={p.risks.join(' · ')} /></dd></>}
        {p.design_review && <><dt>Looked at by</dt><dd>{p.design_review.name} ({p.design_review.role}) reviews it as themselves before you see it. Say “skip {p.design_review.name.split(' ')[0]}” to drop it.</dd></>}
        {p.team && <><dt>Why</dt><dd><LabInline text={p.team.direction.split('\n').find(l => l.trim()) || ''} /></dd></>}
        {p.review && <><dt>Review</dt><dd>A second agent, on a different model, checks it before you see it. Say “skip the review” to drop it.</dd></>}
      </dl>
      {turn.state === 'planning'
        ? <p className="turn-chip"><span className="lab-pulse-dot" /> Revising…</p>
        : <div className="lab-actions">
          <button className="lab-primary" onClick={() => onTurn(turn, 'approve')}><Check size={14} /> Go ahead</button>
          <button onClick={() => onTurn(turn, 'try')} title="Do it in a separate copy first; keep it only if you like it"><FlaskConical size={13} /> Try it first</button>
          <button onClick={() => onTurn(turn, 'discard')}>Set aside</button>
          <small>Or say what to change: “skip the tests”, “don't touch the API”.</small>
        </div>}
    </> : <details><summary>The plan</summary><ol>{p.approach.map((s, i) => <li key={i}><LabInline text={s} /></li>)}</ol></details>}
  </article>;
}

const WAITING_ON_PROVIDER = new Set(['waiting_fallback', 'waiting_provider']);

/** A turn a provider failure left waiting: the one question, and the answers. Diagnostics stay in "How this was done". */
function FallbackCard({ turn, onTurn }: { turn: LabTurn; onTurn: (turn: LabTurn, action: TurnAction) => void }) {
  const offer = (turn.context.fallback_offer || {}) as Partial<import('../../lib/api').FallbackOffer>;
  const best = offer.options?.[0];
  const asking = turn.state === 'waiting_fallback';
  return <article className="result-card" data-state={turn.state}>
    <header><span className="result-mark" aria-hidden="true">·</span>
      <b>{asking ? 'Waiting for your answer' : `Waiting for ${offer.from?.label || 'the model'}`}</b></header>
    {offer.message && <p className="result-note">{offer.message}</p>}
    <div className="lab-actions">
      {best && <button className="lab-primary" onClick={() => onTurn(turn, 'fallback-continue')}><ArrowRight size={13} /> Continue with {best.label}</button>}
      {asking && <button onClick={() => onTurn(turn, 'fallback-wait')}>Wait</button>}
      <button className={best ? 'lab-quiet' : undefined} onClick={() => onTurn(turn, 'fallback-retry')}><RotateCw size={13} /> Try {offer.from?.label || 'it'} again</button>
    </div>
  </article>;
}

const RESULT_WORD: Record<string, string> = {
  proven: 'Done and proven', unproven: 'Changed, not proven', changed: 'Changed · no proof configured',
  no_changes: 'Nothing changed', failed: 'Stopped by an error', stopped: 'Stopped', undone: 'Put back',
  set_aside: 'Set aside · your folder never changed',
};

function TurnResult({ turn, onInspect, onTurn }: {
  turn: LabTurn; onInspect: (id: string) => void; onTurn: (turn: LabTurn, action: TurnAction) => void;
}) {
  const open = turn.experiment === 'open';
  if (turn.state === 'set_aside') return <p className="turn-chip">{RESULT_WORD.set_aside}</p>;
  const files = turn.changes.files || [];
  const added = files.reduce((n, f) => n + f.added, 0);
  const removed = files.reduce((n, f) => n + f.removed, 0);
  return <article className="result-card" data-state={turn.state} data-experiment={open || undefined}>
    <header><span className="result-mark" aria-hidden="true">{turn.state === 'proven' ? '✓' : turn.state === 'unproven' ? '!' : '·'}</span>
      <b>{open ? (turn.state === 'proven' ? 'Tried and proven in the copy' : `In the copy: ${(RESULT_WORD[turn.state] || turn.state).toLowerCase()}`)
        : turn.experiment === 'kept' ? `Kept · ${(RESULT_WORD[turn.state] || turn.state).toLowerCase()}` : RESULT_WORD[turn.state] || turn.state}</b>
      {files.length > 0 && <small>{files.length} file{files.length === 1 ? '' : 's'} · +{added} −{removed}</small>}</header>
    {files.length > 0 && <ul className="result-files">{files.slice(0, 8).map(f => <li key={f.path}><code>{f.path}</code><small>+{f.added} −{f.removed}</small></li>)}
      {files.length > 8 && <li><small>and {files.length - 8} more</small></li>}</ul>}
    {(turn.proof.results || []).length > 0 && <ul className="result-proof">{turn.proof.results!.map(r =>
      <li key={r.label} data-passed={r.passed}>{r.passed ? '✓' : '✗'} {r.label}<small>{r.timed_out ? 'timed out' : `${r.seconds}s`}</small></li>)}</ul>}
    {turn.proof.note && <p className="result-note">{turn.proof.note}</p>}
    {(turn.changes.repairs || 0) > 0 && <p className="result-note">Proof failed the first time; Verdell went back and {turn.state === 'proven' ? 'fixed it' : 'tried again'}.</p>}
    {turn.state === 'failed' && turn.context.error && <p className="result-note">{turn.context.error}</p>}
    {turn.changes.review && <p className="result-review" data-approved={String(Boolean(turn.changes.review.approved || turn.changes.review.fixed))}>
      {turn.changes.review.skipped ? turn.changes.review.skipped
        : turn.changes.review.fixed ? `Reviewed by ${turn.changes.review.by}: ${turn.changes.review.findings} finding${turn.changes.review.findings === 1 ? '' : 's'} addressed`
        : turn.changes.review.declined ? `Reviewed by ${turn.changes.review.by}: raised ${turn.changes.review.findings} point${turn.changes.review.findings === 1 ? '' : 's'}; the builder judged no change was needed`
        : turn.changes.review.approved ? `Reviewed by ${turn.changes.review.by}: approved`
        : turn.changes.review.verdict ? `Reviewed by ${turn.changes.review.by}: ${turn.changes.review.verdict}` : `${turn.changes.review.by} is reviewing…`}</p>}
    {turn.changes.scope_checked && (turn.changes.outside_scope || []).length === 0 && turn.context.scope &&
      <p className="result-review" data-approved="true">Stayed within the {turn.context.scope.craft_name}'s files</p>}
    {(turn.changes.outside_scope || []).length > 0 && <p className="result-note turn-warn">Changed files outside the {turn.context.scope?.craft_name || 'craft'}: {turn.changes.outside_scope!.join(', ')}. Not brought over unless you say so.
      {open && <button className="lab-quiet" onClick={() => onTurn(turn, 'keep-anyway' as TurnAction)}>Keep it anyway</button>}</p>}
    {turn.context.kept_label && <p className="result-note">Kept {turn.context.kept_label}'s approach; the other was set aside.</p>}
    {(turn.changes.conflicts || []).length > 0 && open && <p className="result-note">Your folder changed in the same places ({turn.changes.conflicts!.join(', ')}). Say “do it here” to redo it on your folder.</p>}
    <div className="lab-actions">
      {!open && turn.checkpoint && turn.state !== 'undone' && files.length > 0 && !turn.parent_id && <button onClick={() => onTurn(turn, 'undo')}><RotateCcw size={13} /> Put it back</button>}
      {turn.state === 'undone' && <button onClick={() => onTurn(turn, 'redo')}><RotateCw size={13} /> Bring it back</button>}
      {turn.state === 'unproven' && <button onClick={() => onTurn(turn, 'prove')}>Prove again</button>}
      {['proven', 'unproven', 'changed'].includes(turn.state) && !turn.parent_id && !open && <button onClick={() => onTurn(turn, 'show')} title="Run it for real and bring back evidence"><Eye size={13} /> Show me</button>}
      <button className="lab-quiet" onClick={() => onInspect(turn.id)}>How this was done <ChevronDown size={13} /></button>
      {(turn.agents || []).length > 0 && <button className="lab-quiet" onClick={() => onTurn(turn, 'room')}>Agent Room</button>}
    </div>
  </article>;
}

/** Two approaches, side by side: what each changed and whether it was proven. Keeping one sets the other aside. */
function ContestCard({ turn, onTurn }: { turn: LabTurn; onTurn: (turn: LabTurn, action: TurnAction, agent?: string) => void }) {
  const ready = turn.state === 'contest_ready';
  return <article className="contest-card">
    <header><span className="eyebrow">TWO APPROACHES</span><small>{ready ? 'Keep the one you prefer; the other is set aside.' : 'Each is working in its own copy…'}</small></header>
    <div className="contest-grid">{(turn.agents || []).map(a => {
      const files = a.outcome.files || [];
      return <section key={a.id} data-state={a.state}>
        <b>{a.model}</b>
        <small>{a.state === 'working' ? 'working…' : a.state === 'proven' ? '✓ proven' : a.state === 'unproven' ? '✗ not proven' : a.state.replace('_', ' ')}{files.length ? ` · ${files.length} file${files.length === 1 ? '' : 's'}` : ''}</small>
        {a.report && <p className="contest-report"><LabInline text={a.report.split('\n').find(l => l.trim()) || ''} /></p>}
        {ready && ['proven', 'unproven', 'changed'].includes(a.state) && <button className="lab-primary" onClick={() => onTurn(turn, 'keep', a.id)}><Check size={13} /> Keep this one</button>}
      </section>;
    })}</div>
    <div className="lab-actions">
      {ready && <button onClick={() => onTurn(turn, 'set-aside')}>Set both aside</button>}
      <button className="lab-quiet" onClick={() => onTurn(turn, 'room')}>Agent Room</button>
    </div>
  </article>;
}

/** The deep view of a team, only when asked for: who took part on which model, what each did and said. */
function AgentRoom({ turnId, onClose, onError }: { turnId: string; onClose: () => void; onError: (e: unknown) => void }) {
  const [room, setRoom] = useState<LabRoom | null>(null);
  const [words, setWords] = useState<Record<string, string>>({});
  const load = useCallback(() => verdellApi.labRoom(turnId).then(setRoom).catch(onError), [turnId, onError]);
  useEffect(() => { void load(); const t = window.setInterval(() => void load(), 3000); return () => window.clearInterval(t); }, [load]);
  if (!room) return null;
  const say = async (agentId: string) => {
    const text = (words[agentId] || '').trim();
    if (!text) return;
    setWords(w => ({ ...w, [agentId]: '' }));
    try { await verdellApi.labSayToAgent(agentId, text); await load(); } catch (e) { onError(e); }
  };
  return <div className="lab-inspect" role="dialog" aria-label="Agent Room" onClick={onClose}>
    <div className="lab-inspect-card" onClick={e => e.stopPropagation()}>
      <button className="lab-drawer-close" aria-label="Close" onClick={onClose}><X size={16} /></button>
      <span className="eyebrow">AGENT ROOM</span>
      <h2>{room.turn.proposal?.title || room.turn.text}</h2>
      {room.team && <p className="lab-rail-note">{TEAM_WORD[room.team.kind]}. Their work reaches you through Verdell; what each said is here.</p>}
      {room.lead && room.team?.kind === 'review' && <section className="room-agent"><header><b>Builder</b><small>{room.lead.model || 'automatic'} · {room.lead.state}</small></header></section>}
      {room.agents.map(a => <section key={a.id} className="room-agent" data-state={a.state}>
        <header><b>{a.role === 'designer' ? a.label : ROLE_WORD[a.role]}</b><small>{a.role === 'designer' ? 'Collective member · read-only in LAB' : `${a.model}${a.account ? ` via ${a.account}` : ''}`} · {a.state.replace('_', ' ')}
          {a.outcome.tools ? ` · ${Object.values(a.outcome.tools).reduce((n, v) => n + v, 0)} tool calls` : ''}</small></header>
        {(a.outcome.rounds || []).length > 1
          ? a.outcome.rounds!.map((r, i) => <div key={i} className="room-round"><span className="eyebrow">{STAGE_WORD[r.stage] || r.stage}</span><LabText text={r.text} /></div>)
          : a.report ? <LabText text={a.report} /> : <p className="lab-rail-note">Working…</p>}
        {(a.outcome.said || []).map((w, i) => <p key={i} className="room-said">You: {w}</p>)}
        {a.diff && <details><summary>Its change</summary><pre className="lab-diff">{a.diff}</pre></details>}
        <form onSubmit={e => { e.preventDefault(); void say(a.id); }}>
          <input aria-label={`Say to ${a.role === 'designer' ? a.label.split(' · ')[0] : a.model}`} value={words[a.id] || ''} onChange={e => setWords(w => ({ ...w, [a.id]: e.target.value }))} placeholder={`Say to ${a.role === 'designer' ? a.label.split(' · ')[0] : a.model}…`} />
          <button aria-label={`Send to ${a.role === 'designer' ? a.label.split(' · ')[0] : a.model}`} disabled={!(words[a.id] || '').trim()}>Send</button></form>
      </section>)}
    </div>
  </div>;
}

function Evidence({ turn, projectId, onInspect, onTurn }: { turn: LabTurn; projectId: string; onInspect: (id: string) => void; onTurn?: (turn: LabTurn, action: TurnAction) => void }) {
  const [enlarged, setEnlarged] = useState('');
  const evidence = turn.evidence;
  const shown = Boolean(evidence?.shown);
  const unknown = evidence?.shown === null;
  const images = (evidence?.artifacts || []).filter(a => a.media_type.startsWith('image/'));
  const others = (evidence?.artifacts || []).filter(a => !a.media_type.startsWith('image/'));
  const url = (id: string) => verdellApi.materialUrl({ urls: { self: '', content: `/v1/materials/${encodeURIComponent(id)}/content?project=${encodeURIComponent(projectId)}`, download: '' } });
  return <article className="evidence-card" data-shown={unknown ? 'unknown' : shown}>
    <header><span className="result-mark" aria-hidden="true">{shown ? '✓' : unknown ? '·' : '✗'}</span>
      <b>{evidence?.verdict || RESULT_WORD[turn.state] || turn.state}</b></header>
    {images.length > 0 && <div className="evidence-images">{images.map(a =>
      <button key={a.id} onClick={() => setEnlarged(a.id)} title={a.title}><img src={url(a.id)} alt={a.title} loading="lazy" /><small>{a.title}</small></button>)}</div>}
    {others.length > 0 && <ul className="result-files">{others.map(a => <li key={a.id}><a href={url(a.id)} target="_blank" rel="noreferrer">{a.title}</a><small>{a.kind}</small></li>)}</ul>}
    {!images.length && !others.length && <p className="result-note">No captures came back{shown ? '' : ' — see the reply above for why'}.</p>}
    {(evidence?.closed || []).length > 0 && <p className="result-note">Verdell closed what it started to show this ({evidence!.closed!.join(', ')}).</p>}
    {turn.state === 'changed_while_showing' && <p className="result-note turn-warn">Showing it changed {(turn.changes.files || []).map(f => f.path).join(', ') || 'files'} in the project; it should not have.</p>}
    <div className="lab-actions">
      {turn.state === 'changed_while_showing' && turn.checkpoint && onTurn && <button onClick={() => onTurn(turn, 'undo')}><RotateCcw size={13} /> Put back what it changed</button>}
      <button className="lab-quiet" onClick={() => onInspect(turn.id)}>How this was shown <ChevronDown size={13} /></button></div>
    {enlarged && <div className="lab-inspect" role="dialog" aria-label="Evidence" onClick={() => setEnlarged('')}>
      <img className="evidence-full" src={url(enlarged)} alt={images.find(a => a.id === enlarged)?.title || 'Evidence'} /></div>}
  </article>;
}

function ExperimentBar({ experiment, busy, onTurn }: { experiment: LabTurn; busy: boolean; onTurn: (turn: LabTurn, action: TurnAction) => void }) {
  if (experiment.context.team?.kind === 'contest') return <div className="experiment-bar" role="status">
    <FlaskConical size={14} aria-hidden="true" />
    <span><b>Two approaches</b> · {experiment.text} · {experiment.state === 'contest_ready' ? 'keep the one you prefer' : 'working'}</span>
    <span className="lab-actions"><button disabled={busy} onClick={() => onTurn(experiment, 'set-aside')}>Set both aside</button></span>
  </div>;
  const status = experiment.state === 'proven' ? 'proven in the copy' : experiment.state === 'unproven' ? 'not proven yet'
    : BUSY_STATES.has(experiment.state) ? 'working' : RESULT_WORD[experiment.state]?.toLowerCase() || experiment.state;
  return <div className="experiment-bar" role="status">
    <FlaskConical size={14} aria-hidden="true" />
    <span><b>Experiment</b> · {experiment.proposal?.title || experiment.text} · {status}</span>
    <span className="lab-actions">
      <button className="lab-primary" disabled={busy} onClick={() => onTurn(experiment, 'keep')}><Check size={13} /> Keep it</button>
      <button disabled={busy} onClick={() => onTurn(experiment, 'show')}><Eye size={13} /> Show me</button>
      <button disabled={busy} onClick={() => onTurn(experiment, 'set-aside')}>Set aside</button>
    </span>
  </div>;
}

// ── composer ─────────────────────────────────────────────────────────────────
function LabComposer({ disabled, working, waiting, experiment, recalled, onSend, onStop, onRemember, onFresh, projectId,
  attachments, uploading, onFiles, onPick, onUnattach, onError }: {
  disabled: boolean; working: LabThread['working']; waiting: boolean; experiment: boolean; recalled: number; projectId: string;
  onSend: (text: string, mode: LabMode | '') => void; onStop: () => void; onRemember: () => void; onFresh?: () => void;
  attachments: Attachment[]; uploading: boolean; onFiles: (files: File[]) => void; onPick: (m: Material) => void;
  onUnattach: (key: string) => void; onError: (e: unknown) => void;
}) {
  const [text, setText] = useState('');
  const [shape, setShape] = useState<{ mode: LabMode; reason: string; to?: string; builds?: boolean } | null>(null);
  const [override, setOverride] = useState<LabMode | ''>('');
  const box = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (!text.trim() || working || waiting) { setShape(null); return; }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      verdellApi.labShape(text, controller.signal, projectId).then(setShape).catch(() => undefined);
    }, 220);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [text, working, waiting]);
  useEffect(() => {
    if (!box.current) return;
    box.current.style.height = 'auto';
    box.current.style.height = `${Math.min(box.current.scrollHeight, 180)}px`;
  }, [text]);
  const mode = override || shape?.mode;
  const submit = () => {
    if (!text.trim() || disabled || uploading) return;
    onSend(text.trim(), override);
    setText(''); setOverride('');
  };
  const hint = working ? 'Anything you send now steers the work in progress.'
    : waiting ? 'Say “go ahead” or “try it”, or say what to change in the proposal.'
    : experiment && mode !== 'think' ? 'This goes into the experiment. Say “keep it” or “set it aside” when you’re done.'
    : shape?.to && !override ? `${shape.reason}.`
    : mode ? MODE_HINT[mode] : '';
  const choices: LabMode[] = experiment ? ['think', 'act', 'show'] : ['think', 'act', 'try', 'propose', ...(shape?.mode === 'show' ? ['show' as LabMode] : [])];
  return <div className="lab-composer">
    {working && <div className="lab-working" role="status"><span className="lab-pulse-dot" />
      <span>{working.mode === 'think' ? 'Thinking' : working.mode === 'show' ? 'Showing' : working.experiment ? 'Working in the experiment' : 'Working'} · {working.activity}</span>
      <button onClick={onStop}><CircleStop size={13} /> Stop</button></div>}
    <AttachTray items={attachments} onRemove={onUnattach} />
    <div className="lab-input">
      <textarea ref={box} rows={1} value={text} disabled={disabled} aria-label="Message Verdell"
        onPaste={e => { const files = Array.from(e.clipboardData.files || []); if (files.length) { e.preventDefault(); onFiles(files); } }}
        placeholder={working ? 'Add direction…' : waiting ? 'Go ahead, or adjust…' : experiment ? 'Keep going, keep it, or set it aside…' : 'Ask, or say what you want built…'}
        onChange={e => setText(e.target.value)}
        onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); submit(); } }} />
      <button className="lab-send" aria-label="Send" disabled={disabled || uploading || !text.trim()} onClick={submit}><ArrowRight size={16} /></button>
    </div>
    <div className="lab-hint">
      <span>{hint}</span>
      {mode && !working && !waiting && !shape?.to && <span className="lab-modes" role="group" aria-label="How to handle this">
        {choices.map(m => <button key={m} aria-pressed={mode === m} onClick={() => setOverride(m === shape?.mode ? '' : m)}>{MODE_WORD[m]}</button>)}
      </span>}
      <span className="lab-hint-actions">
        <AttachControls projectId={projectId} onFiles={onFiles} onPick={onPick} onError={onError} />
        <button className="lab-quiet" onClick={onRemember}>Remember…{recalled ? ` (${recalled})` : ''}</button>
        {onFresh && <button className="lab-quiet" onClick={onFresh} title="Archive this session; what mattered goes to the Brain">Fresh start</button>}
      </span>
    </div>
  </div>;
}

// ── opening a project ────────────────────────────────────────────────────────
function OpenProject({ onOpened, onError, known }: { onOpened: (card: LabProjectCard) => void; onError: (e: unknown) => void; known: LabProjectCard[] }) {
  const [folders, setFolders] = useState<LabFolder[]>([]);
  const [path, setPath] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => { verdellApi.labFolders().then(setFolders).catch(onError); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const open = async (folder: string) => {
    setBusy(true);
    try { onOpened(await verdellApi.labCreateProject(folder)); } catch (e) { onError(e); } finally { setBusy(false); }
  };
  const unknown = folders.filter(f => !f.known);
  return <section className="lab-open-project">
    <span className="eyebrow">LAB</span>
    <h1>Bring a project <em>in.</em></h1>
    <p>Point LAB at a folder you already work in. Verdell reads what it is and how it proves work is done; nothing is copied or moved, and every change it makes is checkpointed.</p>
    <form onSubmit={e => { e.preventDefault(); if (path.trim()) void open(path.trim()); }}>
      <input value={path} onChange={e => setPath(e.target.value)} placeholder="/home/you/Projects/something" aria-label="Project folder" />
      <button className="lab-primary" disabled={busy || !path.trim()}>Open</button>
    </form>
    {unknown.length > 0 && <><span className="eyebrow">FOUND ON THIS MACHINE</span>
      <div className="lab-folder-list">{unknown.slice(0, 18).map(f => <button key={f.folder} disabled={busy} onClick={() => void open(f.folder)}>
        <b>{f.name}</b><small>{shortPath(f.folder)}</small></button>)}</div></>}
    {known.length === 0 && <p className="lab-rail-note">COLLECTIVE is still where creative projects live; LAB is for software and systems.</p>}
  </section>;
}

// ── Brain ────────────────────────────────────────────────────────────────────
/** What the project knows — one Brain, whichever system is showing it. LAB adds how its work is proven and who does it. */
export function BrainView({ projectId, onError, onChanged, inLab = true }: { projectId: string; onError: (e: unknown) => void; onChanged: () => void; inLab?: boolean }) {
  const [brain, setBrain] = useState<LabBrain | null>(null);
  const [adding, setAdding] = useState('');
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);
  const [proofText, setProofText] = useState<string | null>(null);
  const { t } = usePresentation();
  const load = useCallback(() => (inLab ? verdellApi.labBrain(projectId) : verdellApi.projectBrain(projectId)).then(setBrain).catch(onError),
    [projectId, onError, inLab]);
  useEffect(() => { void load(); }, [load]);
  const change = async (fn: () => Promise<unknown>) => { try { await fn(); await load(); onChanged(); } catch (e) { onError(e); } };
  const groups = useMemo(() => {
    const out: Record<string, LabMemory[]> = {};
    brain?.active.forEach(m => { (out[m.kind] = out[m.kind] || []).push(m); });
    return out;
  }, [brain]);
  if (!brain) return <p className="lab-rail-note">Reading…</p>;
  return <div className="brain">
    <span className="eyebrow">PROJECT BRAIN</span>
    <h2>What this project knows</h2>
    <p className="lab-rail-note">One memory for the whole project, whichever system you work in. Kept by Verdell at the end of each session; pinned entries are yours and never rewritten.</p>
    <HistoryView projectId={projectId} onError={onError} onChanged={onChanged} />
    {(brain.canon || []).length > 0 && <section><h3>{t('canon')}</h3>
      {brain.canon!.map(e => <div key={e.id} className="memory" data-pinned="true"><p><b>{e.title}</b>{e.content ? ` — ${e.content}` : ''}</p>
        <div className="memory-meta"><small>Accepted project truth · kept in the Collective's {t('canon')}</small></div></div>)}</section>}
    {!brain.active.length && !(brain.canon || []).length && <p>Nothing yet. It fills as you work, or tell it something below.</p>}
    {Object.entries(groups).map(([kind, items]) => <section key={kind}><h3>{kind}</h3>
      {items.map(m => <div key={m.id} className="memory" data-pinned={m.pinned}>
        {editing?.id === m.id
          ? <form onSubmit={e => { e.preventDefault(); void change(() => verdellApi.labEditMemory(m.id, { text: editing.text })); setEditing(null); }}>
            <textarea value={editing.text} onChange={e => setEditing({ id: m.id, text: e.target.value })} /><button className="lab-primary">Save</button></form>
          : <p>{m.text}</p>}
        {(m.materials || []).length > 0 && <div className="memory-materials">{m.materials!.map(a => <MaterialChip key={a.id} material={a} />)}</div>}
        <div className="memory-meta"><small>{m.why || String(m.source.by || '')}</small>
          <button className="lab-quiet" onClick={() => void change(() => verdellApi.labEditMemory(m.id, { pinned: !m.pinned }))}>{m.pinned ? 'Unpin' : 'Pin'}</button>
          <button className="lab-quiet" onClick={() => setEditing({ id: m.id, text: m.text })}>Correct</button>
          <button className="lab-quiet" onClick={() => void change(() => verdellApi.labEditMemory(m.id, { status: 'demoted' }))}>Set aside</button></div>
      </div>)}</section>)}
    <form className="brain-add" onSubmit={e => { e.preventDefault(); if (adding.trim()) { void change(() => verdellApi.labAddMemory(projectId, adding.trim())); setAdding(''); } }}>
      <input value={adding} onChange={e => setAdding(e.target.value)} placeholder="Tell it something to always know…" /><button>Add</button></form>
    {(brain.practices || []).length > 0 && <section className="practices"><h3>Practices</h3>
      <p className="lab-rail-note">How this project has learned to succeed. Verdell hands the ones that fit to whoever takes on a matching task.</p>
      {brain.practices!.filter(p => !(p.kind === 'avoid' && brain.practices!.some(m => m.id === p.related.replacement))).map(p =>
        <PracticeCard key={p.id} practice={p} donts={brain.practices!.filter(a => a.kind === 'avoid' && a.related.replacement === p.id)}
          onChange={fn => void change(fn)} />)}
    </section>}
    <ReusablePractices projectId={projectId} refreshKey={brain} onChange={fn => void change(fn)} />
    <ScheduledWorkList projectId={projectId} refreshKey={brain} onChange={fn => void change(fn)} />
    {(brain.evidence || []).length > 0 && <section><h3>Shown and proven</h3>
      {brain.evidence!.slice(0, 10).map(e => <div key={e.id} className="memory evidence-line" data-passed={String(e.passed)}>
        <p><span aria-hidden="true">{e.passed === true ? '✓ ' : e.passed === false ? '✗ ' : '· '}</span>{e.title}</p>
        <div className="memory-meta"><small>{e.verdict} · {e.system === 'lab' ? 'LAB' : 'Collective'} · {new Date(e.created_at * 1000).toLocaleDateString()}</small></div></div>)}</section>}
    {(brain.decisions || []).length > 0 && <section><h3>What you decided</h3>
      {brain.decisions!.slice(0, 8).map(d => <div key={d.id} className="memory"><p>{d.title}</p>
        <div className="memory-meta"><small>{d.response} · {new Date(d.at * 1000).toLocaleDateString()}</small></div></div>)}</section>}
    {inLab && <ModelChoice projectId={projectId} onError={onError} />}
    {inLab && brain.proof && <section><h3>How work is proven here</h3>
      {proofText === null
        ? <><ul className="brain-proof">{brain.proof!.map(p => <li key={p.command}><b>{p.label}</b> <code>{p.command}</code></li>)}</ul>
          {!brain.proof!.length && <p>No proof commands. Changes will be marked unverified.</p>}
          <button className="lab-quiet" onClick={() => setProofText(brain.proof!.map(p => `${p.label}: ${p.command}`).join('\n'))}>Change</button></>
        : <form onSubmit={e => {
          e.preventDefault();
          const proof = proofText.split('\n').map(l => l.trim()).filter(Boolean).map(l => {
            const at = l.indexOf(': ');
            return at > 0 ? { label: l.slice(0, at), command: l.slice(at + 2) } : { label: l, command: l };
          });
          void change(() => verdellApi.labSetProof(projectId, proof)); setProofText(null);
        }}><textarea value={proofText} onChange={e => setProofText(e.target.value)} aria-label="Proof commands, one per line as Label: command" />
          <small>One per line: <code>Label: command</code></small><button className="lab-primary">Save</button></form>}
    </section>}
    {brain.sessions.length > 0 && <section><h3>Sessions</h3>{brain.sessions.slice(0, 8).map(s => <details key={s.id}>
      <summary>{s.title}<small>{new Date(s.ended_at * 1000).toLocaleDateString()}</small></summary>
      {s.summary && <p>{s.summary}</p>}
      {(s.consolidation.applied || []).map((a, i) => <p key={i} className="memory-op"><b>{a.op}</b> {a.text}</p>)}
      {s.consolidation.error && <p className="pulse-warn">Could not consolidate: {s.consolidation.error}</p>}
      <button className="lab-quiet" onClick={() => void change(() => verdellApi.labReconsolidate(s.id))}>Read this session again</button>
    </details>)}</section>}
    {brain.history.length > 0 && <details><summary>Earlier knowledge ({brain.history.length})</summary>
      {brain.history.map(m => <div key={m.id} className="memory" data-status={m.status}><p>{m.text}</p>
        <div className="memory-meta"><small>{m.status}</small>
          {m.status === 'demoted' && <button className="lab-quiet" onClick={() => void change(() => verdellApi.labEditMemory(m.id, { status: 'active' }))}>Bring back</button>}</div></div>)}
    </details>}
  </div>;
}

// ── Time Machine ─────────────────────────────────────────────────────────────
const HISTORY_HINTS = ['What happened since yesterday?', 'Why did we change the landing?', 'What did we try before this?'];

/** How the project got here, asked in words. History is read, never rewritten: putting code back is a new event. */
export function HistoryView({ projectId, onError, onChanged }: { projectId: string; onError: (e: unknown) => void; onChanged: () => void }) {
  const [question, setQuestion] = useState('');
  const [answer, setAnswer] = useState<HistoryAnswer | null>(null);
  const [asking, setAsking] = useState(false);
  const [open, setOpen] = useState<HistoryEventDetail | null>(null);
  const [done, setDone] = useState<{ eventId: string; text: string } | null>(null);
  const { t } = usePresentation();
  const ask = async (q: string) => {
    if (!q.trim()) return;
    setAsking(true); setOpen(null); setDone(null);
    try { setAnswer(await verdellApi.historyAsk(projectId, q.trim())); } catch (e) { onError(e); } finally { setAsking(false); }
  };
  const inspect = async (event: HistoryEvent) => { try { setOpen(await verdellApi.historyEvent(event.id)); } catch (e) { onError(e); } };
  const plan = async (eventId: string, which: 'before' | 'after') => {
    try { setAnswer(await verdellApi.historyRestorePlan(projectId, { event_id: eventId, which })); setOpen(null); } catch (e) { onError(e); }
  };
  const confirm = async (restore: HistoryRestorePlan, anyway: boolean) => {
    try {
      const result = await verdellApi.historyRestoreConfirm(restore.plan_id, anyway);
      setDone({ eventId: result.event.id, text: `${result.event.summary}. ${result.proof.passed === true ? 'Proof passed.' : result.proof.passed === false ? 'Proof did not pass.' : result.proof.note || ''}` });
      setAnswer(null); onChanged();
    } catch (e) { onError(e); }
  };
  const choose = async (itemId: string, option: number) => {
    try { const r = await verdellApi.respondAttention(itemId, String(option)) as { restore?: HistoryRestorePlan; reply?: string };
      setAnswer({ answer: r.reply || '', restore: r.restore }); } catch (e) { onError(e); }
  };
  return <section className="history" aria-label="Project history">
    <h3>History</h3>
    <form onSubmit={e => { e.preventDefault(); void ask(question); }}>
      <input value={question} onChange={e => setQuestion(e.target.value)} placeholder="Ask how the project got here…" aria-label="Ask the project's history" />
      <button disabled={asking || !question.trim()}>{asking ? 'Looking…' : 'Ask'}</button>
    </form>
    {!answer && !done && <p className="lab-rail-note">{HISTORY_HINTS.map(h => <button key={h} type="button" className="lab-quiet history-hint" onClick={() => { setQuestion(h); void ask(h); }}>{h}</button>)}</p>}
    {done && <div className="history-answer"><p>{done.text}</p>
      <small>Brain, {t('canon')}, decisions and practices are unchanged.</small>
      <div className="lab-actions"><button className="lab-quiet" onClick={async () => { try { await verdellApi.historyRestoreUndo(done.eventId); setDone({ eventId: '', text: 'Restore undone: the code is back to how it was before it.' }); onChanged(); } catch (e) { onError(e); } }} disabled={!done.eventId}>Undo restore</button></div></div>}
    {answer && <HistoryAnswerCard answer={answer} onInspect={inspect} onConfirm={confirm} onChoose={choose} onAsk={ask} />}
    {open && <HistoryEventCard event={open} onClose={() => setOpen(null)} onPlan={plan} onInspect={inspect} />}
  </section>;
}

function HistoryAnswerCard({ answer, onInspect, onConfirm, onChoose, onAsk }: {
  answer: HistoryAnswer; onInspect: (e: HistoryEvent) => void; onConfirm: (r: HistoryRestorePlan, anyway: boolean) => void;
  onChoose: (itemId: string, option: number) => void; onAsk: (q: string) => void;
}) {
  const events = answer.events || [];
  return <div className="history-answer">
    <p>{answer.answer}</p>
    {answer.next_step && <p className="history-next"><span>Next</span> {answer.next_step}</p>}
    {(answer.versions || []).length > 1 && <ol className="history-versions">{answer.versions!.map(v =>
      <li key={v.id} data-current={v.status === 'active'}><b>{v.title}</b>{v.evidence.length > 0 && <small>{v.evidence.join(' · ')}</small>}</li>)}</ol>}
    {events.length > 0 && <ul className="history-events">{events.map(e => <li key={e.id} data-weight={e.weight}>
      <button className="lab-quiet" onClick={() => onInspect(e)}><small>{e.when}{e.role ? ` · ${e.role}` : ''}</small>{e.summary}</button></li>)}</ul>}
    {(answer.more || 0) > 0 && <small className="lab-rail-note">{answer.more} more, less important.</small>}
    {answer.snapshot && <HistorySnapshotCard snapshot={answer.snapshot} />}
    {answer.clarify && <div className="lab-actions">{answer.clarify.options.map((o, i) =>
      <button key={o} onClick={() => onChoose(answer.clarify!.item_id, i + 1)}>{o}</button>)}</div>}
    {answer.restore && <HistoryRestoreCard restore={answer.restore} onConfirm={onConfirm} />}
    {(answer.caveats || []).length > 0 && <small className="history-caveat">{answer.caveats!.join(' ')}</small>}
    {(answer.provenance || []).length > 0 && <details className="history-how"><summary>How do you know?</summary>
      <ul>{answer.provenance!.map(p => <li key={`${p.kind}:${p.id}`}><small>{p.kind}</small> {p.label}{p.excerpt ? <q>{p.excerpt}</q> : null}</li>)}</ul></details>}
    {answer.intent === 'changed' && events.length > 0 && <button className="lab-quiet" onClick={() => onAsk(`Why did we ${events[events.length - 1].summary.split(': ').slice(1).join(': ').toLowerCase()}?`)}>Why?</button>}
  </div>;
}

function HistorySnapshotCard({ snapshot }: { snapshot: HistorySnapshot }) {
  const { t } = usePresentation();
  return <details className="history-snapshot" open><summary>The project {snapshot.when}</summary>
    {snapshot.code && <p><span>Code</span> {snapshot.code.from}{snapshot.code.restorable ? '' : ' (no longer restorable)'}</p>}
    {snapshot.practices.length > 0 && <p><span>Technique</span> {snapshot.practices.map(p => p.title).join('; ')}</p>}
    {snapshot.decisions.length > 0 && <div><span>Decided</span><ul>{snapshot.decisions.map(d => <li key={d.id}>{d.text}</li>)}</ul></div>}
    {snapshot.canon.length > 0 && <p><span>{t('canon')}</span> {snapshot.canon.map(c => c.title).join('; ')}</p>}
    {snapshot.proof.length > 0 && <p><span>Last proof</span> {snapshot.proof[0].verdict || snapshot.proof[0].title}</p>}
    {snapshot.threads.length > 0 && <p><span>Open</span> {snapshot.threads.map(t => t.text).join('; ')}</p>}
    {snapshot.objective && <p><span>Objective</span> {snapshot.objective.replace(/^Objective: /, '')}</p>}
  </details>;
}

function HistoryRestoreCard({ restore, onConfirm }: { restore: HistoryRestorePlan; onConfirm: (r: HistoryRestorePlan, anyway: boolean) => void }) {
  return <div className="history-restore">
    <span className="eyebrow">PUT THE CODE BACK</span>
    <p><b>{restore.target.label}</b>{restore.target.when ? <small> · {restore.target.when}</small> : null}</p>
    <ul>{restore.files.map(f => <li key={f.path}><code>{f.path}</code> <small>{f.action}</small></li>)}</ul>
    {restore.at_risk.length > 0 && <p className="pulse-warn">Work no checkpoint has seen will be replaced in {restore.at_risk.join(', ')}. It is kept in the checkpoint taken first.</p>}
    <small>{restore.knowledge}</small>
    {restore.proof.length > 0 && <small> Then: {restore.proof.join(', ')}.</small>}
    {restore.diff && <details><summary>Exactly what changes</summary><pre className="lab-diff">{restore.diff}</pre></details>}
    <div className="lab-actions">
      <button className="lab-primary" disabled={restore.running} onClick={() => onConfirm(restore, restore.at_risk.length > 0)}>
        {restore.at_risk.length ? 'Restore anyway' : 'Put it back'}</button>
      {restore.running && <small>Work is running; stop it first.</small>}
    </div>
  </div>;
}

function HistoryEventCard({ event, onClose, onPlan, onInspect }: {
  event: HistoryEventDetail; onClose: () => void; onPlan: (id: string, which: 'before' | 'after') => void; onInspect: (e: HistoryEvent) => void;
}) {
  const record = event.record || {};
  const lines = Object.entries(record).filter(([, v]) => typeof v === 'string' && v).slice(0, 5) as [string, string][];
  return <div className="history-event">
    <button className="lab-quiet lab-drawer-close" aria-label="Close" onClick={onClose}><X size={14} /></button>
    <small>{event.when} · {event.who}{event.precision !== 'exact' ? ' · time approximate' : ''}</small>
    <p><b>{event.summary}</b></p>
    {lines.map(([k, v]) => <p key={k} className="practice-when"><span>{k}</span> {v}</p>)}
    {event.related.length > 0 && <ul className="history-events">{event.related.map(r => <li key={r.id}>
      <button className="lab-quiet" onClick={() => onInspect(r)}><small>{r.when}</small>{r.summary}</button></li>)}</ul>}
    <details className="history-how"><summary>How do you know?</summary>
      <ul>{event.provenance.map(p => <li key={`${p.kind}:${p.id}`}><small>{p.kind}</small> {p.label}</li>)}</ul></details>
    {event.restorable.length > 0 && <div className="lab-actions">{event.restorable.map(r =>
      <button key={r.which} className="lab-quiet" onClick={() => onPlan(r.event_id, r.which)}>Code {r.which} this…</button>)}</div>}
  </div>;
}

const SOURCE_WORD: Record<string, string> = {
  proof: 'a proven LAB change', keep: 'an experiment you kept', acceptance: 'work you accepted', user_statement: 'you, in conversation',
  explicit: 'you asked to remember it', consolidation: 'a session', chris: 'your correction',
  library: 'a reusable technique that worked here',
};

/** One practice: the method first; why, when, what not to do, evidence and history behind a disclosure. */
function PracticeCard({ practice, donts, onChange }: { practice: Practice; donts: Practice[]; onChange: (fn: () => Promise<unknown>) => void }) {
  const [history, setHistory] = useState<Practice[] | null>(null);
  const [correcting, setCorrecting] = useState<string | null>(null);
  const b = practice.body;
  const avoid = [...(b.avoid || []), ...donts.flatMap(d => d.body.avoid || [])].filter((a, i, all) => all.findIndex(x => x.do_not === a.do_not) === i);
  return <details className="memory practice" data-pinned={practice.pinned} onToggle={e => {
    if ((e.target as HTMLDetailsElement).open && history === null) verdellApi.practice(practice.id).then(d => setHistory(d.history || [])).catch(() => setHistory([]));
  }}>
    <summary><b>{practice.title}</b><span className="practice-method">{b.method}</span><small>{practice.strength.join(' · ')}</small></summary>
    {correcting !== null
      ? <form onSubmit={e => { e.preventDefault(); onChange(() => verdellApi.editPractice(practice.id, { correction: { method: correcting } })); setCorrecting(null); }}>
        <textarea value={correcting} onChange={e => setCorrecting(e.target.value)} aria-label="The method" /><button className="lab-primary">Save</button></form>
      : null}
    {b.applies_when && <p className="practice-when"><span>Use when</span> {b.applies_when}</p>}
    {b.why && <p className="practice-when"><span>Why</span> {b.why}</p>}
    {avoid.map(a => <p key={a.do_not} className="practice-dont"><span>Don’t</span> {a.do_not}{a.because ? ` — ${a.because}` : ''}</p>)}
    {(b.proposed_refinements || []).length > 0 && <p className="practice-when"><span>Suggested since</span> {b.proposed_refinements!.slice(-1)[0].method}</p>}
    <div className="practice-evidence">
      {practice.evidence.map((e, i) => <small key={i}>{e.passed === true ? '✓ ' : ''}{e.verdict || e.note || e.kind}</small>)}
      {practice.materials.length > 0 && <div className="memory-materials">{practice.materials.map(m => <MaterialChip key={m.id} material={m} />)}</div>}
      <small>From {SOURCE_WORD[practice.source.by || ''] || 'this project'}{(practice.source.files || []).length ? ` · ${practice.source.files!.join(', ')}` : ''}</small>
    </div>
    {history && history.length > 0 && <div className="practice-history"><small>Earlier versions</small>
      {history.map(h => <p key={h.id}><b>{h.title}</b> — {h.body.method.slice(0, 160)}{h.body.method.length > 160 ? '…' : ''}</p>)}</div>}
    <div className="memory-meta">
      <button className="lab-quiet" onClick={() => onChange(() => verdellApi.editPractice(practice.id, { pinned: !practice.pinned }))}>{practice.pinned ? 'Unpin' : 'Pin'}</button>
      <button className="lab-quiet" onClick={() => setCorrecting(b.method)}>Correct</button>
      <button className="lab-quiet" onClick={() => onChange(() => verdellApi.editPractice(practice.id, { status: 'demoted' }))}>Set aside</button>
      {practice.kind === 'method' && practice.source.by !== 'library' && (practice.reusable
        ? <button className="lab-quiet" onClick={() => onChange(() => verdellApi.keepPracticeLocal(practice.id))}>Keep it here</button>
        : practice.scope !== 'project_only'
          ? <button className="lab-quiet" title="Other projects can use it when a task fits; project specifics are left out"
            onClick={() => onChange(() => verdellApi.promotePractice(practice.id))}>Make reusable</button>
          : <small>Kept in this project</small>)}
    </div>
  </details>;
}

/** Each scheduler keeps its own controls: project intents through /v1/unattended, member schedules through Hermes. */
function scheduleControl(s: ScheduledWork, control: 'pause' | 'resume' | 'cancel'): Promise<unknown> {
  if (s.kind === 'cron') {
    return control === 'cancel' ? verdellApi.deleteSchedule(s.id) : verdellApi.patchSchedule(s.id, { paused: control === 'pause' });
  }
  return verdellApi.changeUnattended(s.id, control);
}

const STATE_WORD: Record<string, string> = { running: 'Running now', waiting_you: 'Waiting for you', paused: 'Paused' };

/** What this project has scheduled: said in words ("run the tests tonight"), inspected and stopped here. Quiet. */
export function ScheduledWorkList({ projectId = '', refreshKey, onChange }: { projectId?: string; refreshKey?: unknown; onChange: (fn: () => Promise<unknown>) => void }) {
  const [items, setItems] = useState<ScheduledWork[]>([]);
  useEffect(() => {
    Promise.resolve().then(() => verdellApi.unattended(projectId)).then(r => setItems(r?.scheduled || [])).catch(() => setItems([]));
  }, [projectId, refreshKey]);
  if (!items.length) return null;
  return <section className="practices scheduled-work"><h3>Scheduled</h3>
    {items.map(s => <details key={s.id} className="memory practice">
      <summary><b>{s.words}</b><small>{STATE_WORD[s.state] || (s.waiting_on ? s.waiting_on : `Next: ${s.next || s.when}`)}{!projectId ? ` · ${s.project.name}` : ''}</small></summary>
      <p className="practice-when"><span>Action</span> {s.scope}</p>
      <p className="practice-when"><span>Repeats</span> {s.repeats || 'No'}</p>
      <p className="practice-when"><span>If it fails</span> {s.if_it_fails}</p>
      {s.last_result && <p className="practice-when"><span>Last time</span> {s.last_result}</p>}
      <div className="memory-meta">
        {(s.controls || []).map(c => <button key={c} className="lab-quiet" onClick={() => onChange(() => scheduleControl(s, c))}>
          {c === 'cancel' ? 'Cancel' : c === 'pause' ? 'Pause' : 'Resume'}</button>)}
      </div>
    </details>)}
  </section>;
}

/** Reusable techniques: what Verdell learned here that other projects may use, and everything else it knows. Quiet:
 *  nothing to curate unless Chris wants to. */
function ReusablePractices({ projectId, refreshKey, onChange }: { projectId: string; refreshKey: unknown; onChange: (fn: () => Promise<unknown>) => void }) {
  const [here, setHere] = useState<LibraryPractice[]>([]);
  const [all, setAll] = useState<LibraryPractice[]>([]);
  useEffect(() => {
    // Quiet by design: a client without the library (or a failed call) simply shows nothing here.
    Promise.resolve().then(() => verdellApi.practiceLibrary({ projectId })).then(r => setHere(r?.practices || [])).catch(() => setHere([]));
    Promise.resolve().then(() => verdellApi.practiceLibrary()).then(r => setAll(r?.practices || [])).catch(() => setAll([]));
  }, [projectId, refreshKey]);
  if (!here.length && !all.length) return null;
  const others = all.filter(a => !here.some(h => h.id === a.id));
  const card = (p: LibraryPractice) => <details key={p.id} className="memory practice" data-pinned={p.pinned}>
    <summary><b>{p.title}</b><span className="practice-method">{p.body.method}</span><small>{p.strength.join(' · ')}</small></summary>
    {p.body.applies_when && <p className="practice-when"><span>Use when</span> {p.body.applies_when}</p>}
    {[...(p.body.not_when ? [p.body.not_when] : []), ...p.not_for].map(n => <p key={n} className="practice-dont"><span>Not for</span> {n}</p>)}
    <div className="practice-evidence">
      <small>Learned on {p.learned_from.join(', ') || 'a project'}</small>
      {p.reused_in.length > 0 && <small>Worked again in {p.reused_in.join(', ')}</small>}
      {p.failed_in.length > 0 && <small>Didn’t fit in {p.failed_in.join(', ')}</small>}
    </div>
    <div className="memory-meta">
      <button className="lab-quiet" onClick={() => onChange(() => verdellApi.editLibraryPractice(p.id, { pinned: !p.pinned }))}>{p.pinned ? 'Unpin' : 'Pin'}</button>
      <button className="lab-quiet" onClick={() => onChange(() => verdellApi.editLibraryPractice(p.id, { status: 'retired' }))}>Retire</button>
    </div>
  </details>;
  return <section className="practices reusable-practices"><h3>Reusable techniques</h3>
    <p className="lab-rail-note">Methods that work beyond one project. Offered as advice when a task clearly fits; this project’s own practices come first.</p>
    {here.length > 0 && <><small className="eyebrow">LEARNED HERE</small>{here.map(card)}</>}
    {others.length > 0 && <details className="style-more"><summary>All reusable techniques ({others.length})</summary>{others.map(card)}</details>}
  </section>;
}

/** The advanced layer for who does the work. Automatic is the default; words in the composer ("use Claude",
 *  "from now on use DeepSeek", "back to automatic") do the same thing without opening this. */
function ModelChoice({ projectId, onError }: { projectId: string; onError: (e: unknown) => void }) {
  const [settings, setSettings] = useState<LabModelSettings | null>(null);
  const [open, setOpen] = useState(false);
  const load = useCallback(() => verdellApi.labModel(projectId).then(setSettings).catch(onError), [projectId, onError]);
  useEffect(() => { void load(); }, [load]);
  if (!settings) return null;
  const set = async (value: string) => {
    const [account, ...model] = value.split('|');
    try { await verdellApi.labSetModel(projectId, account, model.join('|')); await load(); } catch (e) { onError(e); }
  };
  const current = settings.chosen ? `${settings.chosen.account}|${settings.chosen.model}` : '';
  return <section><h3>Who does the work</h3>
    <p>{settings.chosen ? <>Always <b>{settings.chosen.label}</b> in this project.</>
      : <>Automatic{settings.automatic.model ? <> — usually <b>{settings.automatic.model}</b></> : null}.</>}</p>
    <p className="lab-rail-note">Say “use Claude for this”, “from now on use DeepSeek” or “back to automatic” in the conversation.</p>
    {!open ? <button className="lab-quiet" onClick={() => setOpen(true)}>Choose</button>
      : <select aria-label="Who does the work in this project" value={current} onChange={e => void set(e.target.value)}>
        <option value="">Automatic</option>
        {settings.options.map(o => <optgroup key={o.account} label={o.label}>{o.models.map(m =>
          <option key={m} value={`${o.account}|${m}`}>{m}</option>)}</optgroup>)}
      </select>}
  </section>;
}

// ── Remember ─────────────────────────────────────────────────────────────────
export function RememberView({ projectId, onError, onChanged }: { projectId: string; onError: (e: unknown) => void; onChanged: () => void }) {
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<LabRecall[] | null>(null);
  const [found, setFound] = useState<RecalledMaterial[]>([]);
  const [practices, setPractices] = useState<Practice[]>([]);
  const [used, setUsed] = useState<Set<string>>(new Set());
  const [kept, setKept] = useState<Set<string>>(new Set());
  const search = useCallback(async (q: string) => {
    try { const hit = await verdellApi.labRemember(projectId, q); setResults(hit.results); setFound(hit.materials || []); setPractices(hit.practices || []); if (!q) setQuery(''); } catch (e) { onError(e); }
  }, [projectId, onError]);
  useEffect(() => { void search(''); }, [search]);
  return <div className="remember">
    <span className="eyebrow">REMEMBER</span>
    <h2>From earlier sessions</h2>
    <p className="lab-rail-note">Searched with what you are talking about now. Bring a piece into this session, or keep it in the Brain for good.</p>
    <form onSubmit={e => { e.preventDefault(); void search(query); }}>
      <input value={query} onChange={e => setQuery(e.target.value)} placeholder="Or search for something specific…" /><button>Search</button></form>
    {practices.length > 0 && <section className="recall-practices"><h3>Practices</h3>{practices.map(p => <article key={p.id} className="recall">
      <small>{p.strength.join(' · ')}</small>
      <p><b>{p.title}</b> — {p.body.method.length > 320 ? `${p.body.method.slice(0, 320)}…` : p.body.method}</p>
      <div className="lab-actions"><button disabled={used.has(p.id)} onClick={async () => {
        try { await verdellApi.labUseRecalled(projectId, [`Proven practice “${p.title}”: ${p.body.method}`]); setUsed(s => new Set(s).add(p.id)); onChanged(); } catch (e) { onError(e); }
      }}>{used.has(p.id) ? 'In this session' : 'Use now'}</button></div>
    </article>)}</section>}
    {found.length > 0 && <section className="recall-materials"><h3>Files</h3>{found.map(m => <article key={m.id} className="recall">
      <MaterialChip material={m} />
      {m.memories[0] && <p>{m.memories[0]}</p>}
      <div className="lab-actions"><button disabled={used.has(m.id)} onClick={async () => {
        try { await verdellApi.labUseRecalled(projectId, [], [m.id]); setUsed(s => new Set(s).add(m.id)); onChanged(); } catch (e) { onError(e); }
      }}>{used.has(m.id) ? 'Handed to whoever answers next' : 'Bring it into this session'}</button></div>
    </article>)}</section>}
    {results && !results.length && !found.length && !practices.length && <p>Nothing in the archive matches. Sessions are archived when you start fresh.</p>}
    {results?.map(r => <article key={r.message_id} className="recall">
      <small>{r.session} · {new Date(r.at * 1000).toLocaleDateString()} · {r.role === 'user' ? 'you' : 'Verdell'}</small>
      <p>{r.text.length > 420 ? `${r.text.slice(0, 420)}…` : r.text}</p>
      <div className="lab-actions">
        <button disabled={used.has(r.message_id)} onClick={async () => {
          try { await verdellApi.labUseRecalled(projectId, [r.text]); setUsed(s => new Set(s).add(r.message_id)); onChanged(); } catch (e) { onError(e); }
        }}>{used.has(r.message_id) ? 'In this session' : 'Use now'}</button>
        <button disabled={kept.has(r.message_id)} onClick={async () => {
          try { await verdellApi.labKeepRecalled(projectId, { text: r.text.slice(0, 600), session_id: r.session_id, message_id: r.message_id }); setKept(s => new Set(s).add(r.message_id)); onChanged(); } catch (e) { onError(e); }
        }}>{kept.has(r.message_id) ? 'Kept' : 'Keep in Brain'}</button>
      </div>
    </article>)}
  </div>;
}

// ── inspecting a turn ────────────────────────────────────────────────────────
function Inspect({ turnId, onClose, onError }: { turnId: string; onClose: () => void; onError: (e: unknown) => void }) {
  const [turn, setTurn] = useState<(LabTurn & { diff: string }) | null>(null);
  useEffect(() => { verdellApi.labTurn(turnId).then(setTurn).catch(onError); }, [turnId]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);
  if (!turn) return null;
  const tools = Object.entries(turn.context.tools || {});
  return <div className="lab-inspect" role="dialog" aria-label="How this was done" onClick={onClose}>
    <div className="lab-inspect-card" onClick={e => e.stopPropagation()}>
      <button className="lab-drawer-close" aria-label="Close" onClick={onClose}><X size={16} /></button>
      <span className="eyebrow">HOW THIS WAS DONE</span>
      <h2>{turn.proposal?.title || turn.text}</h2>
      <dl className="inspect-facts">
        <dt>Handled as</dt><dd>{MODE_WORD[turn.mode]} · {turn.shaped_by === 'you' ? 'your call' : turn.context.reason || 'Verdell chose'}</dd>
        {turn.context.route_plan && <><dt>Route</dt><dd>{turn.context.route_plan.label} · {turn.context.route_plan.reason}</dd></>}
        {turn.context.model && <><dt>Model</dt><dd>{turn.context.model}{turn.context.provider ? ` via ${turn.context.provider}` : ''} · {turn.context.routed === 'you chose' ? 'you chose it' : 'chosen automatically'}</dd></>}
        {turn.context.choice_note && <><dt>Your choice</dt><dd>{turn.context.choice_note}</dd></>}
        {turn.context.fallback && <><dt>Fallback</dt><dd>Preferred: {turn.context.fallback.from?.label} · {turn.context.fallback.failure?.summary}
          <br />Continued with {turn.context.fallback.label} · {turn.context.fallback.reason}{turn.context.fallback.by === 'you' ? ' · you chose it' : turn.context.fallback.by === 'rule' ? ' · your standing rule' : ' · automatic'}</dd></>}
        {!turn.context.fallback && turn.context.provider_failure && <><dt>Provider</dt><dd>{turn.context.provider_failure.summary}</dd></>}
        {turn.context.workspace && <><dt>Folder</dt><dd><code>{turn.context.workspace}</code></dd></>}
        <dt>Checkpoint</dt><dd>{turn.checkpoint ? 'Taken before any change' : 'None (not a git repository)'}</dd>
        {tools.length > 0 && <><dt>Tools</dt><dd>{tools.map(([t, n]) => `${t}${n > 1 ? ` ×${n}` : ''}`).join(', ')}</dd></>}
        {(turn.context.grant || []).length > 0 && <><dt>Allowed</dt><dd>{turn.context.grant!.join(', ')}</dd></>}
        <dt>Project memory</dt><dd>{(turn.context.memories_used || []).length} entries{turn.context.recalled_used ? `, ${turn.context.recalled_used} recalled` : ''}</dd>
      </dl>
      {(turn.context.memories_used || []).length > 0 && <details><summary>Memory it worked with</summary><ul>{turn.context.memories_used!.map((m, i) => <li key={i}>{m}</li>)}</ul></details>}
      {(turn.proof.results || []).map(r => <details key={r.label} open={!r.passed}><summary>{r.passed ? '✓' : '✗'} {r.label} <code>{r.command}</code> · exit {String(r.exit_code)} · {r.seconds}s</summary><pre className="lab-code">{r.output || '(no output)'}</pre></details>)}
      {turn.diff && <details open><summary>The change</summary><pre className="lab-diff">{turn.diff.split('\n').map((line, i) =>
        <span key={i} data-line={line.startsWith('+') && !line.startsWith('+++') ? 'add' : line.startsWith('-') && !line.startsWith('---') ? 'del' : line.startsWith('@@') ? 'hunk' : undefined}>{line}{'\n'}</span>)}</pre></details>}
    </div>
  </div>;
}
