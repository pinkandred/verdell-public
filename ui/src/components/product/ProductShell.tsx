import { Brand } from '../layout/Brand';
import { ThemeControl } from '../layout/ThemeControl';
/** The conversational shell over Verdell's existing runtime and presentation components. */
import { Component, ReactNode, useCallback, useEffect, useRef, useState } from 'react';
import { Settings, X, Library, Sparkles, BookOpen, PackageCheck, ChevronRight, ArrowUpRight, Search, Plus } from 'lucide-react';
import { Message, AutonomySettings, DEFAULT_AUTONOMY_SETTINGS } from '../../data/mockData';
import { verdellApi, VerdellApiError, ProductProject, ProductProposal, ProductMember, ProductAttention, ProductFile, ProductReply, ProductIdea, PrimeArtifact, AestheticDirection, PaletteSwatch, BriefConstraint, ConfiguredRoute, EffectiveRoute, IntegrationDescription, ROUTE_ROLES, RouteRole, ProductStudio, ProductActivity, ProductSchedule, ProductWorkPiece, ArtifactVersion, ProductionState, Crystallizing, ConceptPhase, ConceptCandidate, ProviderModel, FocusView } from '../../lib/api';
import type { ModelsStatus } from '../../lib/models';
import { ConversationView } from '../conversation/ConversationView';
import { Composer } from '../composer/Composer';
import { CouncilThread } from './CouncilThread';
import { AttachControls, AttachTray, useAttachments } from '../materials/Materials';
import { usePresentation } from '../../services/presentation';
import { SettingsView } from '../views/SettingsView';
import { MemberModel } from '../settings/MemberModel';
import { StudioControls } from '../settings/StudioControls';
import { useBackend } from '../../hooks/useBackend';
import { BrainView, FocusStrip, RememberView, SystemSwitch, type System } from '../lab/LabShell';
import './product.css';

/** The round a follow-up continues: the newest one, whatever order the daemon listed them in. */
const latestCouncil = <T extends { created_at: number }>(rounds: T[]) =>
  rounds.reduce<T | undefined>((last, round) => (!last || round.created_at >= last.created_at ? round : last), undefined);

type View = 'VERDELL' | 'COLLECTIVE' | 'WORKSHOP' | 'COUNCIL';
/** Ways into what Verdell has already filed for a project. Every one is real data,
 *  and every label comes from the lexicon rather than being written in here. */
const PATHWAYS: Array<{ id: string; key: string; label?: string; count: (p: ProductProject) => number }> = [
  { id: 'library', key: 'library.title', count: p => p.files.length },
  { id: 'artifacts', key: 'prime.plural', count: p => (p.artifacts || []).length },
  { id: 'canon', key: 'canon', count: p => (p.canon || []).length },
  { id: 'deliverables', key: 'deliverables', label: 'Deliverables', count: p => p.deliverables.length },
];
const pathwayIcons = [Library, Sparkles, BookOpen, PackageCheck];
/** One word each, because "Connecting…" for all four states is what made a dead
 *  daemon indistinguishable from a slow one. `disconnected` is the state that
 *  has to be unmistakable: nothing is running, and no amount of waiting fixes it. */
const CONNECTION_LABEL: Record<string, string> = {
  connecting: 'Connecting…',
  connected: 'Connected',
  disconnected: 'Backend offline',
  unauthorized: 'Not authorised',
};

const marks: Record<string, string> = { active: '● Active', needs_user: '! Needs You', complete: '✓ Completed', blocked: '× Stopped', queued: '○ Queued', idle: '○ Idle', paused: '○ Paused' };
/** Words for the answers an attention item accepts. */
const OPTION_LABEL: Record<string, string> = { approve: 'Approve', reject: 'Decline', retry: 'Try again', dismiss: 'Dismiss', confirm: 'Confirm completion', reroll: 'Re-roll with direction', vary: 'Variations', combine: 'Combine', redirect: 'Redirect', 'try again': 'Try again', accept: 'Accept as it is', stop: 'Stop' };

/** Schedules as Chris would say them, with the controls a person needs and nothing else. */
export function ScheduleList({ schedules, busy, onChange }: { schedules: ProductSchedule[]; busy: boolean; onChange: (action: () => Promise<unknown>) => void }) {
  if (!schedules.length) return <p>Nothing scheduled. Ask Verdell — “every morning at 8, check the repo” — and it will appear here.</p>;
  return <ul className="product-schedules">{schedules.map(item => <li key={item.id} data-status={item.status}>
    <div><b>{item.title}</b><span>{item.when}{item.member && item.member !== 'Verdell' ? ` · ${item.member}` : ''}</span>
      <small>{item.running ? 'Running now' : item.status === 'paused' ? 'Paused' : item.status === 'completed' ? 'Finished' : item.next_run ? `Next: ${item.next_run}` : ''}
        {item.last_run ? ` · Last: ${item.last_run}${item.last_status ? ` (${item.last_status})` : ''}` : ''}</small>
      {item.last_result && <details><summary>Last result</summary><pre>{item.last_result}</pre></details>}
    </div>
    <div className="schedule-actions">
      {item.status === 'active' && <button disabled={busy} onClick={() => onChange(() => verdellApi.runSchedule(item.id))}>Run now</button>}
      {item.status === 'active' && <button disabled={busy} onClick={() => onChange(() => verdellApi.patchSchedule(item.id, { paused: true }))}>Pause</button>}
      {item.status === 'paused' && <button disabled={busy} onClick={() => onChange(() => verdellApi.patchSchedule(item.id, { paused: false }))}>Resume</button>}
      <button disabled={busy} aria-label={`Delete ${item.title}`} onClick={() => onChange(() => verdellApi.deleteSchedule(item.id))}>Delete</button>
    </div>
  </li>)}</ul>;
}
const message = (role: string, content: string, name = 'Verdell'): Message => ({
  id: crypto.randomUUID(), sender: role === 'user' ? 'You' : name,
  role: role === 'user' ? 'user' : 'assistant', content, timestamp: '',
});

// Only the prose dimensions. `swatches` is rendered as colour, not as a row.
type AestheticProse = Exclude<keyof AestheticDirection, 'swatches'>;
const AESTHETIC_ROWS: Array<[AestheticProse, string]> = [
  ['palette', 'Palette'], ['shape', 'Shape language'], ['silhouette', 'Silhouette'], ['texture', 'Texture'],
  ['composition', 'Composition'], ['lighting', 'Light'], ['motion', 'Motion'], ['camera', 'Camera'],
  ['environment', 'Environment'], ['typography', 'Typography'], ['density', 'Density and contrast'],
  ['motifs', 'Motifs'], ['atmosphere', 'Atmosphere'], ['avoid', 'Avoid'],
];

const STAGES: Record<string, string> = {
  reading: 'Reading the idea', researching: 'Researching', searching: 'Deciding what to look for',
  looking: 'Looking at references', synthesizing: 'Finding the direction', casting: 'Proposing a Collective',
};

/** Verdell away thinking. A seed is answered with a read at once; this is the research that follows it. */
export function ResearchProgress({ run, onStop }: { run: Crystallizing; onStop?: () => void }) {
  const heading = run.mode === 'reroll' ? 'FINDING ANOTHER WAY IN' : run.mode === 'direction' ? 'REWORKING THE DIRECTION' : 'SHAPING YOUR IDEA';
  return <section className="research-progress" role="status" aria-label="Verdell is researching">
    <span className="eyebrow">{heading}</span>
    <h3>{STAGES[run.stage] || 'Thinking'}<span className="research-dots" aria-hidden="true">…</span></h3>
    {run.detail && <p className="research-detail">{run.detail}</p>}
    {run.direction && <p className="research-direction">Your direction: {run.direction}</p>}
    {Boolean(run.queries?.length) && <ul className="research-queries" aria-label="Google Images searches">
      {run.queries.map(q => <li key={q}>{q}</li>)}
    </ul>}
    {(run.looked_at > 0 || run.found > 0) && <p className="research-counts">
      {run.looked_at} result grids looked at · {run.found} references kept so far</p>}
    {onStop && <button className="research-stop" onClick={onStop}>Stop</button>}
  </section>;
}

const DIRECTION_HINTS = ['Make it stranger', 'Those references are too obvious', 'Keep the idea, change the visual language'];

/** The proposed palette, as colours rather than as hex strings inside a sentence.
 *  A person approving a direction should be able to see what they are approving. */
export function PaletteStrip({ swatches }: { swatches?: PaletteSwatch[] }) {
  if (!swatches?.length) return null;
  return <ul className="palette-strip" aria-label="Proposed palette">
    {swatches.map(swatch => <li key={`${swatch.name}-${swatch.hex}`}>
      <span className="palette-chip" style={{ backgroundColor: swatch.hex }}
        aria-label={`${swatch.name} ${swatch.hex}${swatch.role ? `, ${swatch.role}` : ''}`} />
      <b>{swatch.name}</b><code>{swatch.hex}</code>
      {swatch.role && <small>{swatch.role}</small>}
    </li>)}
  </ul>;
}

/** What a reference's provenance line says, including when there is barely any.
 *
 *  Google Images prints a source label for some results and nothing readable for
 *  others. Verdell records the second case as `original_page_unresolved` rather
 *  than inventing an attribution, and this says that out loud instead of showing
 *  an empty line. Resolving the original page is deliberately not attempted. */
export function provenanceLine(artifact: {
  creator?: string; date?: string; domain?: string; culture?: string; source?: string;
  provenance?: { original_page_unresolved?: boolean };
}): string {
  const parts = [artifact.creator, artifact.date, artifact.domain, artifact.culture].filter(Boolean);
  if (parts.length) return parts.join(' · ');
  if (artifact.provenance?.original_page_unresolved) {
    return `Discovered via ${artifact.source || 'search'} — original source unresolved`;
  }
  return 'Provenance as recorded by the source';
}

/** The references laid on the table: look, expand, keep, drop, or add your own.
 *  Everything shown here came from a real source; the link goes back to it. */
export function Constellation({ artifacts, relationship, aesthetic, constraints, stale, conflict, busy, picture, settled, onKeep, onRemove, onAdd }: {
  artifacts: PrimeArtifact[]; relationship?: string; aesthetic?: AestheticDirection; busy: boolean;
  constraints?: BriefConstraint[]; stale?: boolean; conflict?: string;
  picture: (artifact: PrimeArtifact) => string; settled?: boolean;
  onKeep?: (artifact: PrimeArtifact) => void; onRemove?: (artifact: PrimeArtifact) => void;
  onAdd?: (file: File) => void;
}) {
  const { t } = usePresentation();
  const [open, setOpen] = useState<string | null>(null);
  const [landscapes, setLandscapes] = useState<string[]>([]);
  // A source that will not serve its picture is a missing picture, not a
  // missing reference: the provenance still stands and the card still works.
  const [unavailable, setUnavailable] = useState<string[]>([]);
  const picker = useRef<HTMLInputElement>(null);
  const detail = useRef<HTMLDivElement>(null);
  useEffect(() => { if (open) detail.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); }, [open]);
  const shown = artifacts.find(a => a.id === open) || null;
  // Prime Artifacts are Verdell's judgement about a few of these; older drafts called every reference Prime.
  const primeCount = artifacts.filter(a => a.prime).length;
  const rows = AESTHETIC_ROWS.filter(([key]) => aesthetic?.[key]);
  return <section className="constellation" aria-label="References">
    <div className="constellation-heading">
      <div><span className="eyebrow">{settled ? 'CREATIVE DNA' : 'REFERENCE DISCOVERY'}</span>
        <h3>{primeCount ? 'References' : t('prime.plural')}<span className="reference-count">{String(artifacts.length).padStart(2, '0')}</span></h3>
        {primeCount > 0 && <small className="prime-count">{primeCount} {t(primeCount === 1 ? 'prime' : 'primes')}</small>}
      </div>
      {!settled && <button className="artifact-add" disabled={busy} onClick={() => picker.current?.click()}><Plus size={14} /> Add your own</button>}
    </div>
    {Boolean(constraints?.length) && <ul className="constraints" aria-label="What I am holding to">
      {constraints!.map(c => <li key={c.text} className={c.kind}>
        <b>{c.kind === 'avoid' ? 'Not' : 'Must'}</b> {c.text}
        {c.origin !== 'brief' && <small> · from a later instruction</small>}
      </li>)}
    </ul>}
    {stale && <p className="constellation-stale" role="status">These references changed and I have not
        re-read them together yet. Ask me to look again before trusting the direction below.</p>}
    {conflict && <p className="constellation-conflict">Pulling against the brief: {conflict}</p>}
    <div className="constellation-grid">
      {artifacts.map(artifact => <div key={artifact.id} data-orientation={landscapes.includes(artifact.id) ? 'landscape' : 'portrait'} className={`artifact${artifact.kept ? ' kept' : ''}${open === artifact.id ? ' open' : ''}`}>
        <button className="artifact-open" aria-label={`Look closer at ${artifact.title}`} aria-expanded={open === artifact.id} onClick={() => setOpen(open === artifact.id ? null : artifact.id)}>
          {picture(artifact) && !unavailable.includes(artifact.id)
            ? <img src={picture(artifact)} alt={artifact.title}
                onLoad={e => { const img = e.currentTarget; if (img.naturalWidth / img.naturalHeight > 1.2) setLandscapes(ids => ids.includes(artifact.id) ? ids : [...ids, artifact.id]); }}
                onError={() => setUnavailable(ids => ids.includes(artifact.id) ? ids : [...ids, artifact.id])} />
            : <span className="artifact-blank">Picture unavailable · {artifact.medium}</span>}
          {artifact.prime && <span className="prime-badge" title={artifact.prime_reason || t('prime')}>PRIME</span>}
          <b>{artifact.title}</b><small>{artifact.contribution}</small>
        </button>
        {!settled && <div className="artifact-actions">
          <button disabled={busy} aria-label={`${artifact.kept ? 'Release' : 'Keep'} ${artifact.title}`} onClick={() => onKeep?.(artifact)}>{artifact.kept ? '★ Kept' : '☆ Keep'}</button>
          <button disabled={busy} aria-label={`Remove ${artifact.title}`} onClick={() => onRemove?.(artifact)}>Remove</button>
        </div>}
      </div>)}
      {!settled && <input ref={picker} type="file" accept="image/*" hidden onChange={e => {
        const picked = Array.from(e.target.files || []); e.target.value = '';
        if (picked[0]) onAdd?.(picked[0]);
      }} />}
    </div>
    {shown && <div ref={detail} className="artifact-detail" aria-label={`About ${shown.title}`}>
      <button className="artifact-detail-close" aria-label="Close reference detail" onClick={() => setOpen(null)}><X size={16} /></button>
      {picture(shown) && !unavailable.includes(shown.id) && <img src={picture(shown)} alt={shown.title} />}
      <div>
        <span className="eyebrow">A CLOSER LOOK</span><h4>{shown.title}</h4>
        <p className="artifact-provenance">{provenanceLine(shown)}</p>
        <p className="artifact-contribution"><b>Contributes:</b> {shown.contribution}</p>
        {shown.prime && <p className="artifact-prime"><b>{t('prime')}</b> {shown.prime_reason}</p>}
        {Boolean(shown.provenance?.query) && <p className="artifact-found">Found searching Google Images for “{String(shown.provenance?.query)}”
          {shown.seeking ? ` · looking for ${shown.seeking}` : ''}{shown.bridge ? ` — ${shown.bridge}` : ''}</p>}
        {(shown.grounding || shown.description) &&
          <p className="artifact-recorded"><b>Grounding <span> / Recorded</span></b> {shown.grounding || shown.description}</p>}
        {(shown.interpretation || shown.rationale) &&
          <p className="artifact-reading"><b>Interpretation <span> / I read it as</span></b> {shown.interpretation || shown.rationale}</p>}
        {(shown.hypothesis || shown.relevance) &&
          <p className="artifact-hypothesis"><b>Hypothesis <span> / What it suggests</span></b> {shown.hypothesis || shown.relevance}</p>}
        <p className="artifact-source">{shown.source}{shown.licence ? ` · ${shown.licence}` : ''}
          {shown.source_url && <> · <a href={shown.source_url} target="_blank" rel="noreferrer">View the source</a></>}
        </p>
      </div>
    </div>}
    {!stale && relationship && <div className="constellation-reading">
      <h4>Read together</h4><p className="constellation-relationship">{relationship}</p>
    </div>}
    {rows.length > 0 && <div className="aesthetic">
      <h4>The direction this suggests</h4>
      {aesthetic?.summary && <p>{aesthetic.summary}</p>}
      <PaletteStrip swatches={aesthetic?.swatches} />
      <dl>{rows.map(([key, label]) => <div key={key}><dt>{label}</dt><dd>{aesthetic?.[key]}</dd></div>)}</dl>
    </div>}
  </section>;
}

export interface Command { id: string; label: string; group: string; run: () => void }

/** Everything reachable by name. Cmd/Ctrl+K is reserved for this and nothing else. */
export function CommandPalette({ commands, onClose }: { commands: Command[]; onClose: () => void }) {
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const results = useRef<HTMLUListElement>(null);
  useEffect(() => { results.current?.querySelector('[aria-current]')?.scrollIntoView({ block: 'nearest' }); }, [active]);
  const needle = query.trim().toLowerCase();
  const matches = commands.filter(c =>
    !needle || `${c.group} ${c.label}`.toLowerCase().includes(needle)).slice(0, 12);
  const choose = (command?: Command) => { if (command) { command.run(); onClose(); } };
  return <div className="palette-scrim" onClick={onClose}>
    <div className="palette" role="dialog" aria-label="Command palette" onClick={e => e.stopPropagation()}>
      <div className="palette-heading"><span className="eyebrow">FIND YOUR WAY</span><button onClick={onClose} aria-label="Close command palette">Esc <X size={14} /></button></div>
      <input autoFocus aria-label="What do you want to do?" placeholder="What do you want to do?"
        value={query}
        onChange={e => { setQuery(e.target.value); setActive(0); }}
        onKeyDown={e => {
          if (e.key === 'ArrowDown') { e.preventDefault(); setActive(i => Math.min(i + 1, matches.length - 1)); }
          if (e.key === 'ArrowUp') { e.preventDefault(); setActive(i => Math.max(i - 1, 0)); }
          if (e.key === 'Enter') { e.preventDefault(); choose(matches[active]); }
          if (e.key === 'Escape') { e.preventDefault(); onClose(); }
        }} />
      <ul ref={results}>
        {matches.map((command, index) => <li key={command.id}>
          <button aria-current={index === active ? 'true' : undefined}
            onMouseEnter={() => setActive(index)} onClick={() => choose(command)}>
            <span>{command.label}</span><small>{command.group}</small>
          </button>
        </li>)}
        {!matches.length && <li className="palette-empty">Nothing by that name.</li>}
      </ul>
      <div className="palette-footer">↑ ↓ to explore <span>↵ to open</span></div>
    </div>
  </div>;
}

export function ProposalCard({ proposal, session, busy, researching, onApprove, onReroll, onDefer, onKeep, onRemove, onAdd }: {
  proposal: ProductProposal; session: string; busy: boolean; researching?: boolean;
  onApprove: () => void; onReroll: (direction?: string) => void; onDefer: () => void;
  onKeep?: (artifact: PrimeArtifact) => void; onRemove?: (artifact: PrimeArtifact) => void;
  onAdd?: (file: File) => void;
}) {
  const { t } = usePresentation();
  const [steering, setSteering] = useState(false);
  const [direction, setDirection] = useState('');
  const steps = proposal.approach_steps?.length
    ? proposal.approach_steps
    : proposal.phases.map(p => p.outcome || p.title);
  const research = proposal.research;
  const locked = busy || Boolean(researching);
  const steer = (text: string) => {
    const words = text.trim();
    if (!words) return;
    onReroll(words); setDirection(''); setSteering(false);
  };
  return <article className="product-proposal" aria-label="Project proposal">
    <span className="eyebrow">PROJECT PROPOSAL</span><h2>{proposal.name}</h2>
    {proposal.proposition && <p className="proposal-proposition">{proposal.proposition}</p>}
    <p>{proposal.objective}</p>
    {proposal.direction && <p className="proposal-direction">{proposal.direction}</p>}
    {proposal.delivery && <p className="proposal-delivery">{proposal.delivery}</p>}
    {research && (research.references > 0 || research.note) && <p className="proposal-research">
      {research.references > 0
        ? <>Built from {research.references} references{research.primes ? ` (${research.primes} ${t('primes')})` : ''} found by searching Google Images
            {research.queries.length ? <> for {research.queries.slice(-4).map(q => `“${q}”`).join(', ')}</> : null}.</>
        : research.note}
      {research.web_sources.length > 0 && <> Open-web research: {research.web_sources.slice(0, 3).map((source, index) =>
        <span key={source.url}>{index ? ', ' : ''}<a href={source.url} target="_blank" rel="noreferrer">{source.title || 'source'}</a></span>)}.</>}
    </p>}
    <section className="proposal-section" aria-label="Collective">
      <h3>Collective</h3>
      <div className="proposal-members">{proposal.collective.map((m) => <div key={m.name}>
        <b>{m.name}</b><span>{m.role}</span>
        {m.specialty && <p className="member-specialty">{m.specialty}</p>}
        {m.personality && <p>{m.personality}</p>}
        <small>Why: {m.reason}</small>
        {m.tension && <small className="member-tension">Will push back: {m.tension}</small>}
      </div>)}</div>
    </section>
    {proposal.first_objective && <section className="proposal-section" aria-label="First objective">
      <h3>First objective</h3>
      <p className="proposal-first"><b>{proposal.first_objective.title}</b> {proposal.first_objective.outcome}</p>
    </section>}
    {Boolean(steps.length) && <section className="proposal-section" aria-label="First move">
      <h3>First move</h3>
      <ol>{steps.map(step => <li key={step}>{step}</li>)}</ol>
    </section>}
    {Boolean(proposal.production?.length) && <section className="proposal-section" aria-label="How it gets made">
      <h3>How it gets made</h3>
      <ul>{proposal.production!.map(line => <li key={line}>{line}</li>)}</ul>
    </section>}
    <div className="proposal-actions primary-row">
      <button className="primary" disabled={locked} onClick={onApprove}>Approve</button>
      <button disabled={locked} onClick={() => onReroll()}>Reroll</button>
      <button disabled={locked} aria-expanded={steering} onClick={() => setSteering(open => !open)}>Reroll with direction…</button>
      <button disabled={locked} onClick={onDefer}>Keep talking</button>
    </div>
    {steering && <form className="proposal-steer" aria-label="Reroll with direction"
      onSubmit={e => { e.preventDefault(); steer(direction); }}>
      <input autoFocus aria-label="What should change?" placeholder="More 60s acid poster, less DMT geometry…"
        value={direction} onChange={e => setDirection(e.target.value)} disabled={locked} />
      <button className="primary" type="submit" disabled={locked || !direction.trim()}>Rework it</button>
      <div className="steer-hints">{DIRECTION_HINTS.map(hint =>
        <button type="button" key={hint} disabled={locked} onClick={() => steer(hint)}>{hint}</button>)}</div>
    </form>}
    {Boolean(proposal.artifacts?.length) && <Constellation
      artifacts={proposal.artifacts!} relationship={proposal.relationship} aesthetic={proposal.aesthetic}
      constraints={proposal.constraints} stale={proposal.synthesis_stale}
      conflict={proposal.constraint_conflict}
      busy={locked} picture={a => verdellApi.referenceImageUrl(proposal.session || session, a.id)}
      onKeep={onKeep} onRemove={onRemove} onAdd={onAdd} />}
  </article>;
}

const CONCEPT_HINTS = ['Keep the silhouette, change the palette', 'Less polished, more handmade', 'Concept B is closest'];

/** Concepts after an approved proposal: experience the direction before production. */
export function ConceptCard({ concept, projectId, busy, onDecide }: {
  concept: ConceptPhase; projectId: string; busy: boolean;
  onDecide: (action: string, extra?: { direction?: string; retain?: string; candidate_ids?: string[] }) => void;
}) {
  const [steering, setSteering] = useState('');
  const [direction, setDirection] = useState('');
  const [picked, setPicked] = useState<string[]>([]);
  const working = concept.status === 'exploring' || concept.status === 'iterating';
  const ready = concept.status === 'presenting' && concept.candidates.length > 0;
  const steer = (action: string) => {
    const words = direction.trim();
    onDecide(action, { direction: words, candidate_ids: picked });
    setDirection(''); setSteering('');
  };
  return <article className="product-proposal" aria-label="Concept Phase">
    <span className="eyebrow">CONCEPT PHASE</span>
    <h2>{working ? 'What does this actually become?' : concept.status === 'failed' ? 'Concepting needs another approach' : 'Here are the concepts. What do you think?'}</h2>
    {concept.exploring && <p className="proposal-proposition">{concept.exploring}</p>}
    {concept.rationale && <p>{concept.rationale}</p>}
    {working && <p className="research-detail" role="status">Making inexpensive concepts you can react to before production.</p>}
    {concept.status === 'failed' && <p>The project is still here. Tell Verdell to try again — this is not a stop for you unless a credential is missing.</p>}
    {ready && <ul className="concept-list">{concept.candidates.map(c =>
      <ConceptPiece key={c.id} candidate={c} projectId={projectId} selected={picked.includes(c.id)}
        onToggle={() => setPicked(cur => cur.includes(c.id) ? cur.filter(id => id !== c.id) : [...cur, c.id])} />)}</ul>}
    {Boolean(concept.accepted?.length) && concept.status === 'established' && <p>
      Direction established from {concept.accepted.map(c => c.title).join(', ')}.
    </p>}
    {ready && <div className="proposal-actions primary-row">
      <button className="primary" disabled={busy} onClick={() => onDecide('approve', { candidate_ids: picked })}>Approve</button>
      <button disabled={busy} aria-expanded={steering === 'reroll'} onClick={() => setSteering(s => s === 'reroll' ? '' : 'reroll')}>Re-roll with direction…</button>
      <button disabled={busy} aria-expanded={steering === 'vary'} onClick={() => setSteering(s => s === 'vary' ? '' : 'vary')}>Variations…</button>
      <button disabled={busy || picked.length < 2} onClick={() => setSteering('combine')}>Combine</button>
      <button disabled={busy} aria-expanded={steering === 'redirect'} onClick={() => setSteering(s => s === 'redirect' ? '' : 'redirect')}>Redirect…</button>
    </div>}
    {ready && steering && <form className="proposal-steer" aria-label="Concept direction"
      onSubmit={e => { e.preventDefault(); steer(steering); }}>
      <input autoFocus aria-label="What should change?" placeholder={steering === 'redirect' ? 'A substantially different direction…' : 'Keep the silhouette, change the palette…'}
        value={direction} onChange={e => setDirection(e.target.value)} disabled={busy} />
      <button className="primary" type="submit" disabled={busy || (steering === 'redirect' && !direction.trim())}>
        {steering === 'reroll' ? 'Rework it' : steering === 'vary' ? 'Explore that' : steering === 'combine' ? 'Synthesize' : 'Redirect'}
      </button>
      {steering === 'reroll' && <div className="steer-hints">{CONCEPT_HINTS.map(hint =>
        <button type="button" key={hint} disabled={busy} onClick={() => { setDirection(hint); }}>{hint}</button>)}</div>}
    </form>}
  </article>;
}

function ConceptPiece({ candidate, projectId, selected, onToggle }: {
  candidate: ConceptCandidate; projectId: string; selected: boolean; onToggle: () => void;
}) {
  const file = candidate.file;
  const image = file?.kind === 'image' || (file?.mime_type || '').startsWith('image/');
  return <li className="concept-piece" data-selected={selected || undefined}>
    <button type="button" onClick={onToggle} aria-pressed={selected}>
      {candidate.label && <span className="concept-label">{candidate.label}</span>}
      <b>{candidate.title}</b>
      <small>{candidate.kind}{candidate.medium ? ` · ${candidate.medium}` : ''}</small>
      {candidate.purpose && <p>{candidate.purpose}</p>}
      {candidate.fidelity_note && <p className="research-detail">{candidate.fidelity_note}</p>}
    </button>
    {image && file && <img alt="" src={verdellApi.libraryContentUrl(projectId, file.id)} />}
    {!image && file && <pre className="concept-text">{file.name}</pre>}
  </li>;
}

/** A new idea gets a session of its own, so beginning one never writes over
 *  the last. A first visit begins in an empty studio rather than in whatever
 *  conversation this machine happened to hold. */
const newIdea = () => `idea-${crypto.randomUUID().slice(0, 8)}`;

/** One broken panel is a broken panel, not a blank studio.
 *
 *  Without this, a render error anywhere below unmounts the whole tree and the
 *  window goes dark with no way back except a reload — which is exactly what a
 *  partially-stored settings record used to do. The failure is now contained,
 *  named, and recoverable in place. */
export class StudioBoundary extends Component<
  { children: ReactNode; label: string },
  { failure: string }
> {
  state = { failure: '' };
  static getDerivedStateFromError(error: unknown) {
    return { failure: error instanceof Error ? error.message : String(error) };
  }
  render() {
    if (!this.state.failure) return this.props.children;
    return <div className="product-broken" role="alert">
      <h2>{this.props.label} could not be shown.</h2>
      <p>The rest of Verdell is unaffected, and nothing you have done was lost.</p>
      <pre>{this.state.failure}</pre>
      <button onClick={() => this.setState({ failure: '' })}>Try again</button>
    </div>;
  }
}

/** What the daemon stored, laid over the defaults.
 *
 *  A stored policy is a partial record — it holds whatever an earlier release
 *  chose to write, so `spendingLimits` can arrive with `daily` and `perJob`
 *  and nothing else. A shallow spread would replace the whole nested object
 *  and leave `monthly` undefined, which is how a saved preference used to take
 *  the entire studio down when Settings tried to render it. Merge one level
 *  deeper, and keep only numbers the daemon actually sent. */
export function mergeAutonomy(stored: Record<string, unknown>, profile: string): AutonomySettings {
  const limits = (stored.spendingLimits || stored.spending_limits) as
    Partial<AutonomySettings['spendingLimits']> | undefined;
  const numbers = Object.fromEntries(
    Object.entries(limits || {}).filter(([key, value]) =>
      key === 'currency' ? typeof value === 'string' : Number.isFinite(value as number))
  );
  return {
    ...DEFAULT_AUTONOMY_SETTINGS,
    ...stored,
    globalProfile: profile as AutonomySettings['globalProfile'],
    spendingLimits: { ...DEFAULT_AUTONOMY_SETTINGS.spendingLimits, ...numbers },
  };
}

export function ProductShell({ system, onSystem, onMove, onHome }: { system?: System; onSystem?: (s: System) => void; onMove?: (s: System, projectId: string) => void; onHome?: () => void } = {}) {
  const backend = useBackend();
  const { t } = usePresentation();
  const [projects, setProjects] = useState<ProductProject[]>([]);
  const [projectId, setProjectId] = useState(() => localStorage.getItem('verdell-product-project') || '');
  const [view, setView] = useState<View>('VERDELL');
  const [proposal, setProposal] = useState<ProductProposal | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [member, setMember] = useState<ProductMember | null>(null);
  const [memberMessages, setMemberMessages] = useState<Message[]>([]);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  // What has actually reached the daemon. Verdell persists as it goes; without
  // saying so, the user has no way to know that and no Save button to reach for.
  const [kept, setKept] = useState<'idle' | 'saving' | 'saved'>('idle');
  const [rerollBusy, setRerollBusy] = useState(false);
  const [files, setFiles] = useState<File[]>([]);
  const [palette, setPalette] = useState(false);
  const [expanded, setExpanded] = useState(true);
  const [focused, setFocused] = useState('');
  const [drafts, setDrafts] = useState<ProductIdea[]>([]);
  const [preview, setPreview] = useState<ProductFile | null>(null);
  const [settings, setSettings] = useState(false);
  // Routing state, loaded when Settings opens rather than on the three-second
  // project poll: it is configuration nobody is watching change.
  const [routes, setRoutes] = useState<ConfiguredRoute[]>([]);
  const [effective, setEffective] = useState<Partial<Record<RouteRole, EffectiveRoute>>>({});
  const [projectEffective, setProjectEffective] =
    useState<Partial<Record<RouteRole, EffectiveRoute>>>({});
  const [integrations, setIntegrations] = useState<IntegrationDescription[]>([]);
  const [models, setModels] = useState<Record<string, ProviderModel[]>>({});
  const [modelStatuses, setModelStatuses] = useState<Record<string, ModelsStatus>>({});
  const modelRequests = useRef(new Set<string>());
  const loadedModelAccounts = useRef(new Set<string>());
  // Each member's own route and what actually answers for it, keyed by agent id.
  const [memberRoutes, setMemberRoutes] = useState<Record<string, EffectiveRoute>>({});
  const [autonomySettings, setAutonomySettings] = useState<AutonomySettings>(DEFAULT_AUTONOMY_SETTINGS);
  const [attention, setAttention] = useState<ProductAttention | null>(null);
  // What is happening with no project selected: general work, schedules, attention.
  const [studio, setStudio] = useState<ProductStudio | null>(null);
  // A front-door turn still working in the runtime (tools, research). Sending now steers it.
  const [working, setWorking] = useState<{ work_id: string; activity: string } | null>(null);
  // Verdell researching and shaping a proposal in the background (seed, reroll, direction).
  const [crystallizing, setCrystallizing] = useState<Crystallizing | null>(null);
  const [memberWorking, setMemberWorking] = useState(false);
  const [guiding, setGuiding] = useState('');
  const [guideText, setGuideText] = useState('');
  const [reviewNote, setReviewNote] = useState('');
  const [answer, setAnswer] = useState('');
  const [previewText, setPreviewText] = useState('');
  // Takes and revisions of the piece of work being previewed, and the one held beside it for comparison.
  const [versions, setVersions] = useState<ArtifactVersion[]>([]);
  const [compareId, setCompareId] = useState('');
  // Godot for the current project, read live when the Workshop is open.
  const [production, setProduction] = useState<ProductionState | null>(null);
  const [godotPath, setGodotPath] = useState('');
  // The project's one memory (shared with LAB), and choosing the folder when a project first goes to LAB.
  const [memory, setMemory] = useState<'' | 'brain' | 'remember'>('');
  const [toLab, setToLab] = useState<{ folders: { folder: string; why: string }[]; path: string; busy: boolean } | null>(null);
  // The session a new idea just opened, held only so that beginning one is
  // something a person can see happen. Cleared as soon as the idea is spoken.
  const [ideaReady, setIdeaReady] = useState('');
  const fileInput = useRef<HTMLInputElement>(null);
  const turnLock = useRef(false);
  const conversations = useRef<Record<string, string>>({});
  const memberRequest = useRef(0);
  const current = projects.find(p => p.id === projectId);
  const [pathway, setPathway] = useState('');
  const attentionCouncil = current?.councils.find(c => c.id === attention?.council_id);
  // NEEDS YOU means a person is needed. The daemon says which items those are;
  // an older daemon that does not send `needs_user` is read the way it always
  // was, so nothing regresses when the two versions differ.
  const proposalAttention: ProductAttention[] = proposal && ['draft', 'awaiting_user'].includes(proposal.status)
    ? [{ id: proposal.id, kind: 'proposal', title: `Approve ${proposal.name}`, detail: proposal.objective || proposal.direction || '', needs_user: true, category: 'decision_required' }]
    : [];
  const attentionItems = [...proposalAttention, ...((current ? current.needs_you : studio?.needs_you) || [])];
  const activeRows: ProductActivity[] = (current ? current.active : studio?.active) || [];
  const recentRows = (current ? current.recent : studio?.recent) || [];
  const asksYou = attentionItems.filter(n => n.needs_user !== false);
  const stopped = attentionItems.filter(n => n.needs_user === false);
  // One draft per idea. Starting a new conversation mints a new session rather
  // than writing over the last idea, and every open one stays reachable above.
  const [doorSession, setSession] = useState(
    () => localStorage.getItem('verdell-product-session') || newIdea());
  const session = projectId || doorSession;
  useEffect(() => { localStorage.setItem('verdell-product-session', doorSession); }, [doorSession]);

  /** Report a failure once, in both places a person looks.
   *
   *  A call that dies at the transport layer is evidence about the daemon, not
   *  just about this one request, so it goes to the connection lamp too --
   *  otherwise a dead daemon stays reported as "Connected" until the ten-second
   *  health poll happens to notice. And `VerdellApiError` already writes a line
   *  that says what to do about it; showing `e.message` threw that away and put
   *  the browser's "Failed to fetch" in front of the user instead. */
  const fail = (e: unknown) => {
    if (e instanceof VerdellApiError) {
      backend.reportFailure(e);
      setError(e.humanMessage);
      return;
    }
    setError(e instanceof Error ? e.message : String(e));
  };
  // A project's files are project materials: the same attach, paste and pick as LAB (and the phone).
  const attachments = useAttachments(projectId || '', 'collective', fail);
  /** Everything routing, re-read together so the panels cannot disagree. */
  const loadRouting = useCallback(async () => {
    try {
      const [configured, listed] = await Promise.all([
        verdellApi.listRoutes(),
        verdellApi.listIntegrations(),
      ]);
      setRoutes(configured);
      setIntegrations(listed);
      const global = await Promise.all(
        ROUTE_ROLES.map(role => verdellApi.effectiveRoute(role).catch(() => null))
      );
      setEffective(Object.fromEntries(
        ROUTE_ROLES.map((role, index) => [role, global[index]]).filter(([, value]) => value)
      ));
      if (projectId) {
        const scoped = await Promise.all(
          ROUTE_ROLES.map(role =>
            verdellApi.effectiveRoute(role, { projectId }).catch(() => null))
        );
        setProjectEffective(Object.fromEntries(
          ROUTE_ROLES.map((role, index) => [role, scoped[index]]).filter(([, value]) => value)
        ));
      } else {
        setProjectEffective({});
      }
    } catch (e) { fail(e); }
  }, [projectId]);

  /** Model catalogs are fetched only when a picker is used, then retained per account. */
  const loadModels = useCallback(async (account: string) => {
    if (!account || modelRequests.current.has(account) || loadedModelAccounts.current.has(account)) return;
    modelRequests.current.add(account);
    setModelStatuses((current) => ({ ...current, [account]: 'loading' }));
    try {
      const listed = await verdellApi.listProviderModels(account);
      setModels((current) => ({ ...current, [account]: listed }));
      setModelStatuses((current) => ({ ...current, [account]: 'ready' }));
    } catch {
      setModels((current) => ({ ...current, [account]: [] }));
      setModelStatuses((current) => ({ ...current, [account]: 'error' }));
    } finally {
      loadedModelAccounts.current.add(account);
      modelRequests.current.delete(account);
    }
  }, []);

  useEffect(() => {
    if (!settings) return;
    void loadRouting();
  }, [settings, loadRouting]);

  const saveSettings = async (save: () => Promise<unknown>) => {
    try { await save(); backend.refresh(); await loadRouting(); }
    catch (e) { fail(e); }
  };

  /** What actually answers for one member, and the route written on them. */
  const loadMemberRoute = useCallback(async (agentId: string) => {
    try {
      const route = await verdellApi.effectiveRoute('worker', { agentId, projectId });
      setMemberRoutes(current => ({ ...current, [agentId]: route }));
    } catch (e) { fail(e); }
  }, [projectId]);

  /**
   * Change which model a member speaks through, and nothing else about them.
   *
   * Two empty strings clear the member's own route, which is how the daemon
   * spells inheritance: the resolver then falls to the project, then the
   * installation, then a refusal. The PATCH carries a provider account and a
   * model and no other field, so identity, memory, grants and membership are
   * not merely preserved — they are never sent.
   */
  const setMemberModel = async (agentId: string, account: string, model: string) => {
    try {
      await verdellApi.updateAgent(agentId, { providerAccount: account, model });
      backend.refresh();
      await loadMemberRoute(agentId);
    } catch (e) { fail(e); }
  };
  useEffect(() => {
    const profile = backend.globalAutonomyProfile;
    if (['guided', 'balanced', 'high', 'custom'].includes(profile)) {
      setAutonomySettings(mergeAutonomy(backend.globalAutonomyCustom, profile));
    }
  }, [backend.globalAutonomyProfile, backend.globalAutonomyCustom]);
  const refresh = useCallback(async () => {
    const [next, general] = await Promise.all([verdellApi.productProjects(), verdellApi.productStudio()]);
    setProjects(next); setStudio(general);
    return next;
  }, []);
  useEffect(() => {
    let alive = true;
    const controller = new AbortController();
    const poll = async () => {
      try {
        const [next, general] = await Promise.all([
          verdellApi.productProjects(controller.signal), verdellApi.productStudio(controller.signal)]);
        if (alive) { setProjects(next); setStudio(general); }
      }
      catch (e) { if (alive) fail(e); }
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 3000);
    return () => { alive = false; controller.abort(); window.clearInterval(timer); };
  }, []);
  useEffect(() => {
    localStorage.setItem('verdell-product-project', projectId);
    let alive = true;
    setMember(null); setFiles([]); setAttention(null); setProposal(null); setCrystallizing(null);
    setMessages([]);
    void verdellApi.productSession(session).then(s => {
      if (!alive) return;
      setProposal(s.proposal && ['draft', 'awaiting_user'].includes(s.proposal.status) ? s.proposal : null);
      setMessages(s.messages.map(m => message(m.role, m.content, m.author || 'Verdell')));
      setWorking(s.working ? { work_id: s.work_id || '', activity: s.activity || '' } : null);
      setCrystallizing(s.crystallizing || null);
    }).catch(e => { if (alive) fail(e); });
    return () => { alive = false; };
  }, [session, projectId]);
  // Attention mode: the one next thing for the open project, from its own state (no model call).
  const [focus, setFocus] = useState<FocusView | null>(null);
  useEffect(() => {
    setFocus(null);
    if (!projectId) return;
    let alive = true;
    const load = () => verdellApi.projectFocus(projectId).then(f => { if (alive) setFocus(f.adhd_mode ? f : null); }).catch(() => undefined);
    void load();
    const timer = window.setInterval(() => void load(), 6000);
    return () => { alive = false; window.clearInterval(timer); };
  }, [projectId, messages.length]);
  // While Verdell researches, follow it: stages, searches, then the proposal when it lands.
  useEffect(() => {
    if (!crystallizing) return;
    let alive = true;
    const timer = window.setInterval(() => {
      void verdellApi.productSession(session).then(s => {
        if (!alive) return;
        setMessages(s.messages.map(m => message(m.role, m.content, m.author || 'Verdell')));
        setCrystallizing(s.crystallizing || null);
        if (!s.crystallizing) {
          setProposal(s.proposal && ['draft', 'awaiting_user'].includes(s.proposal.status) ? s.proposal : null);
          setKept('saved'); void verdellApi.productDrafts().then(setDrafts).catch(() => undefined);
        }
      }).catch(() => undefined);
    }, 2500);
    return () => { alive = false; window.clearInterval(timer); };
  }, [Boolean(crystallizing), session]);
  // While a turn works in the runtime, follow it: activity, then the reply when it lands.
  useEffect(() => {
    if (!working) return;
    let alive = true;
    const timer = window.setInterval(() => {
      void verdellApi.productSession(session).then(s => {
        if (!alive) return;
        setMessages(s.messages.map(m => message(m.role, m.content, m.author || 'Verdell')));
        if (s.proposal && ['draft', 'awaiting_user'].includes(s.proposal.status)) setProposal(s.proposal);
        setWorking(s.working ? { work_id: s.work_id || '', activity: s.activity || '' } : null);
        if (!s.working) { setKept('saved'); void refresh(); }
      }).catch(() => undefined);
    }, 1500);
    return () => { alive = false; window.clearInterval(timer); };
  }, [Boolean(working), session]);
  useEffect(() => { memberRequest.current += 1; }, [projectId, view]);
  useEffect(() => { setPathway(''); }, [projectId]);
  useEffect(() => {
    const open = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        setPalette(current => !current);
      }
    };
    window.addEventListener('keydown', open);
    return () => window.removeEventListener('keydown', open);
  }, []);
  useEffect(() => {
    void verdellApi.productDrafts().then(setDrafts).catch(() => undefined);
  }, [proposal, projectId]);
  useEffect(() => {
    if (!focused) return;
    setPathway(focused);
    const target = document.getElementById(`workshop-${focused}`);
    target?.scrollIntoView({ block: 'start' });
    const timer = window.setTimeout(() => setFocused(''), 2200);
    return () => window.clearTimeout(timer);
  }, [focused, view]);
  useEffect(() => {
    if (!attention && !preview && !settings && !memory) return;
    const close = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { setAttention(null); setPreview(null); setSettings(false); setMemory(''); }
    };
    window.addEventListener('keydown', close);
    return () => window.removeEventListener('keydown', close);
  }, [attention, preview, settings, memory]);
  useEffect(() => {
    setPreviewText('');
    if (!preview || ['image', 'video', 'audio'].includes(preview.kind)) return;
    const controller = new AbortController();
    void fetch(verdellApi.libraryContentUrl(current?.id || 'studio', preview.id), { signal: controller.signal })
      .then(r => { if (!r.ok) throw new Error('This file could not be opened.'); return r.text(); })
      .then(setPreviewText).catch(e => { if (!controller.signal.aborted) fail(e); });
    return () => controller.abort();
  }, [preview, current?.id]);

  useEffect(() => {
    setVersions([]); setCompareId('');
    if (!preview || preview.source !== 'made') return;
    let live = true;
    void verdellApi.artifactVersions(preview.id).then(rows => { if (live) setVersions(rows); }).catch(() => undefined);
    return () => { live = false; };
  }, [preview]);
  const loadProduction = async () => {
    if (!current) { setProduction(null); return; }
    try {
      const state = await verdellApi.production(current.id);
      if (!state) { setProduction(null); return; }
      const known = state.godot?.project_path || '';
      setProduction(state); setGodotPath(path => path || known);
    }
    catch { setProduction(null); }
  };
  useEffect(() => {
    setGodotPath('');
    if (view !== 'WORKSHOP' || !current) return;
    void loadProduction();
    const timer = window.setInterval(() => void loadProduction(), 8000);
    return () => window.clearInterval(timer);
  }, [view, current?.id]);

  const upload = async (pid: string) => {
    const ids: string[] = [];
    for (const file of files) {
      const kind = file.type.startsWith('image/') ? 'image' : file.type.startsWith('video/') ? 'video' : file.type.startsWith('audio/') ? 'audio' : 'doc';
      const saved = await verdellApi.uploadLibraryFile(pid, file, kind);
      ids.push(String(saved.id));
    }
    return ids;
  };
  const council = async (text: string, pid = projectId) => {
    const project = (await refresh()).find(p => p.id === pid);
    if (!project || project.collective.length < 2) throw new Error('Approve a Collective first so its members can deliberate.');
    setView('COUNCIL'); setBusy(t('council.considering'));
    await verdellApi.createCouncil({ project_id: pid, question: text, agent_ids: project.collective.map(m => m.id), previous_session_id: latestCouncil(project.councils)?.id });
    await refresh();
  };
  const receive = async (reply: ProductReply) => {
    if (reply.pending) { setWorking(current => current || { work_id: '', activity: '' }); return; }
    if (reply.crystallizing) setCrystallizing(reply.crystallizing);
    if (reply.proposal) setProposal(reply.proposal);
    else if (reply.deferred || reply.project_id) setProposal(null);
    if (reply.reply) setMessages(m => [...m, message('assistant', reply.reply, reply.member_name || 'Verdell')]);
    if (reply.project_id) { await refresh(); if (reply.project_id !== projectId) setProjectId(reply.project_id); }
    if (reply.council_question) await council(reply.council_question, reply.project_id);
  };
  /** A reference attached before any project exists enters the draft the same
   *  way “Add your own” does: the bytes are stored, the origin is recorded as
   *  Chris's, and it moves into the project when the proposal is approved. */
  const fileReferences = async (items: File[], into: string) => {
    for (const file of items) {
      setProposal((await verdellApi.contributeReference(into, file)).proposal);
      setFiles(rest => rest.filter(item => item !== file));
    }
  };

  const send = async (text: string) => {
    if (turnLock.current) return;
    turnLock.current = true; if (!working) setBusy('Verdell is considering your message…');
    setError(''); setIdeaReady(''); setKept('saving');
    setMessages(m => [...m, message('user', text)]);
    try {
      const attached = [...files];
      const ids = projectId ? [...attachments.ready, ...await upload(projectId)] : [];
      const reply = await verdellApi.productMessage(session, text, projectId, ids);
      await receive(reply);
      if (projectId) { setFiles([]); attachments.clear(); }
      else if (attached.length && reply.project_id) {
        // The turn resolved into a project, so the files belong in its Library.
        const filed = await upload(reply.project_id);
        await verdellApi.productMessage(reply.project_id, 'Use the attached reference files for the approved objective.', reply.project_id, filed);
        setFiles([]);
      } else if (attached.length && reply.proposal) {
        setBusy('Adding your references…');
        await fileReferences(attached, session);
      }
      // Anything still attached had nowhere truthful to go yet; it stays
      // attached for the next turn rather than being silently dropped.
      setKept('saved');
    } catch (e) { fail(e); setKept('idle'); }
    finally { setBusy(''); setRerollBusy(false); turnLock.current = false; }
  };
  /** Beginning an idea has to be visible even from a studio that already looks
   *  empty. On its own the click changed a session identifier that is rendered
   *  nowhere, so to a person nothing happened at all. */
  const beginNewIdea = () => {
    const next = newIdea();
    setProjectId(''); setSession(next); setView('VERDELL');
    setError(''); setKept('idle'); setIdeaReady(next);
  };
  const commands = (): Command[] => {
    const list: Command[] = [
      { id: 'nav-verdell', group: 'Go', label: 'Go to Verdell', run: () => setView('VERDELL') },
      { id: 'nav-collective', group: 'Go', label: 'Go to Collective', run: () => setView('COLLECTIVE') },
      { id: 'nav-workshop', group: 'Go', label: 'Go to Workshop', run: () => setView('WORKSHOP') },
      { id: 'nav-council', group: 'Go', label: `Go to ${t('council')}`, run: () => setView('COUNCIL') },
    ];
    if (current) {
      list.push({ id: 'project-memory', group: current.name, label: 'Project memory', run: () => setMemory('brain') });
      if (onMove) list.push({ id: 'open-in-lab', group: current.name, label: 'Open in LAB', run: () => void openInLab() });
      for (const path of PATHWAYS) {
        list.push({
          id: `open-${path.id}`, group: current.name, label: `Open ${t(path.key, path.label)}`,
          run: () => { setView('WORKSHOP'); setFocused(path.id); },
        });
      }
      for (const member of current.collective) {
        list.push({
          id: `talk-${member.id}`, group: 'Collective', label: `Talk to ${member.name}`,
          run: () => { setView('COLLECTIVE'); void openMember(member); },
        });
      }
      if (current.needs_you.length) {
        list.push({
          id: 'needs-you', group: 'Attention',
          label: `Show what needs me (${current.needs_you.length})`,
          run: () => { setView('WORKSHOP'); setAttention(current.needs_you[0]); },
        });
      }
    }
    for (const project of projects) {
      list.push({
        id: `switch-${project.id}`, group: 'Switch to', label: project.name,
        run: () => { setProjectId(project.id); setView('WORKSHOP'); },
      });
    }
    for (const idea of drafts) {
      list.push({
        id: `idea-${idea.session}`, group: 'Ideas', label: idea.name || 'Untitled idea',
        run: () => { setProjectId(''); setSession(idea.session); setView('VERDELL'); },
      });
    }
    list.push({
      id: 'new-idea', group: 'Make', label: 'Start a new idea',
      run: beginNewIdea,
    });
    return list;
  };
  const reference = async (artifactId: string, action: 'keep' | 'release' | 'remove') => {
    setError(''); setKept('saving');
    try {
      setProposal((await verdellApi.productReference(session, artifactId, action)).proposal);
      setKept('saved');
    } catch (e) { fail(e); setKept('idle'); }
  };
  const contribute = async (file: File) => {
    setBusy('Adding your reference…'); setError(''); setKept('saving');
    try {
      setProposal((await verdellApi.contributeReference(session, file)).proposal);
      setKept('saved');
    } catch (e) { fail(e); setKept('idle'); }
    finally { setBusy(''); }
  };
  const approve = async () => {
    if (!proposal || turnLock.current) return;
    turnLock.current = true; setBusy('Creating the project and Collective…'); setError('');
    try {
      const reply = await verdellApi.approveProduct(session, proposal.id);
      if (reply.project_id && files.length) {
        const ids = await upload(reply.project_id);
        await verdellApi.productMessage(reply.project_id, 'Use the attached reference files for the approved objective.', reply.project_id, ids);
      }
      setProposal(null); setFiles([]); await receive(reply); setKept('saved');
    } catch (e) { fail(e); setKept('idle'); }
    finally { setBusy(''); turnLock.current = false; }
  };
  const reroll = async (direction = '') => {
    if (!proposal || turnLock.current) return;
    turnLock.current = true; setRerollBusy(true); setBusy(direction ? 'Taking your direction…' : 'Considering another approach…'); setError('');
    if (direction) setMessages(m => [...m, message('user', direction)]);
    try {
      await receive(await verdellApi.rerollProduct(session, proposal.id, direction));
      setKept('saved');
    } catch (e) { fail(e); setKept('idle'); }
    finally { setBusy(''); setRerollBusy(false); turnLock.current = false; }
  };
  const stopResearch = async () => {
    try { const result = await verdellApi.cancelCrystallization(session); setCrystallizing(result.crystallizing || null); }
    catch (e) { fail(e); }
  };
  const decideConcept = async (action: string, extra: { direction?: string; retain?: string; candidate_ids?: string[] } = {}) => {
    if (!projectId || turnLock.current) return;
    turnLock.current = true;
    setBusy(action === 'approve' ? 'Establishing the direction…' : 'Working from your direction…');
    setError('');
    if (extra.direction) setMessages(m => [...m, message('user', extra.direction!)]);
    try {
      await receive(await verdellApi.decideConcept(projectId, action, extra));
      await refresh();
      setKept('saved');
    } catch (e) { fail(e); setKept('idle'); }
    finally { setBusy(''); turnLock.current = false; }
  };
  const defer = async () => {
    if (!proposal || turnLock.current) return;
    turnLock.current = true; setBusy('Continuing the conversation…'); setError('');
    try {
      await receive(await verdellApi.deferProduct(session, proposal.id));
      setProposal(null); setKept('saved');
    } catch (e) { fail(e); setKept('idle'); }
    finally { setBusy(''); turnLock.current = false; }
  };
  const openMember = async (selected: ProductMember) => {
    const request = ++memberRequest.current;
    setMember(selected); setMemberMessages([]); setError('');
    try {
      const key = `${projectId}-${selected.id}`;
      const started = await verdellApi.startConversation({ sessionId: key, agentId: selected.id,
        projectContext: JSON.stringify({ objective: current?.objective, workbench: current?.workbench, decisions: current?.councils.map(c => c.recommendation) }) });
      conversations.current[key] = started.conversation_id;
      const history = await verdellApi.listMessages(started.conversation_id);
      if (request === memberRequest.current) setMemberMessages(history.map(m => message(m.role, m.content, selected.name)));
    } catch (e) { if (request === memberRequest.current) fail(e); }
  };
  const sendMember = async (text: string) => {
    if (!member || turnLock.current) return;
    const id = conversations.current[`${projectId}-${member.id}`];
    if (!id) { setError('The conversation is still opening. Please try again.'); return; }
    turnLock.current = true; setBusy(`${member.name} is responding…`);
    setMemberMessages(m => [...m, message('user', text)]);
    try {
      const reply = await verdellApi.sendTurn(id, text);
      if (reply) setMemberMessages(m => [...m, message('assistant', reply, member.name)]);
      else setMemberWorking(true);
    }
    catch (e) { fail(e); } finally { setBusy(''); turnLock.current = false; }
  };
  useEffect(() => {
    if (!memberWorking || !member) return;
    let alive = true;
    const id = conversations.current[`${projectId}-${member.id}`];
    const timer = window.setInterval(() => {
      if (!id) return;
      void verdellApi.listMessages(id).then(history => {
        if (!alive) return;
        setMemberMessages(history.map(m => message(m.role, m.content, member.name)));
        const last = history[history.length - 1];
        if (last && last.role === 'assistant') setMemberWorking(false);
      }).catch(() => undefined);
    }, 1500);
    return () => { alive = false; window.clearInterval(timer); };
  }, [memberWorking, member?.id, projectId]);
  const decide = async (response: string) => {
    if (!attention) return;
    setBusy('Recording your decision…'); setError(''); setKept('saving');
    try {
      await verdellApi.respondAttention(attention.id, response);
      setAttention(null); setAnswer(''); setKept('saved'); await refresh();
    } catch (e) { fail(e); setKept('idle'); } finally { setBusy(''); }
  };
  /** One control action on real work; the snapshot is re-read so the UI shows what the runtime did. */
  const act = async (action: () => Promise<unknown>) => {
    setError('');
    try { await action(); await refresh(); } catch (e) { fail(e); }
  };
  /** The same project in LAB: straight there when it has a folder, otherwise choose where its code lives first. */
  const openInLab = async () => {
    if (!current || !onMove) return;
    if (current.lab) { onMove('LAB', current.id); return; }
    try {
      const found = await verdellApi.projectLabFolders(current.id);
      setToLab({ folders: found.folders, path: found.folders[0]?.folder || '', busy: false });
    } catch (e) { fail(e); }
  };
  const attachFolder = async (folder: string) => {
    if (!current || !onMove || !folder.trim()) return;
    setToLab(t => t && { ...t, busy: true });
    try { await verdellApi.labCreateProject(folder.trim(), '', current.id); setToLab(null); onMove('LAB', current.id); }
    catch (e) { fail(e); setToLab(t => t && { ...t, busy: false }); }
  };
  const runPiece = (piece: ProductWorkPiece) => current && act(() => verdellApi.runPiece(current.id, piece.id));
  const stopWorking = () => working?.work_id && act(() => verdellApi.stopWork(working.work_id));
  const openFile = (file: ProductFile) => setPreview(file);
  // Companion outputs (a poster or frame data) travel with their main piece instead of crowding the list.
  const fileCards = (items: ProductFile[]) => <div className="product-files">{items.filter(f => !f.companion_of).map(f => <button key={f.id} onClick={() => openFile(f)}>
    {f.kind === 'image' && f.has_bytes && <img src={verdellApi.libraryContentUrl(projectId || 'studio', f.id)} alt={f.name} />}
    <span>{f.name}</span><small>{f.made_by ? `${f.made_by} · ` : ''}{f.version && f.version !== 'only version' ? `${f.version} · ` : ''}{f.status === 'accepted' ? 'Accepted' : f.status === 'revision_requested' ? 'Revision asked' : `Open ${f.kind}`}</small>
  </button>)}</div>;
  const fileUrl = (id: string) => verdellApi.libraryContentUrl(current?.id || 'studio', id);
  const allFiles = current?.files || studio?.files || [];
  const compared = versions.find(v => v.artifact_id === compareId);

  return <div className="product-shell" data-view={view.toLowerCase()}>
    <header className="product-header"><div className="product-brand"><Brand />{system && onSystem ? <SystemSwitch system={system} onChange={onSystem} onHome={onHome} /> : <span className="product-motto">STRANGE IDEAS.<br />BRIGHTER WORLDS.</span>}</div>
      <nav aria-label="Primary">{(['VERDELL', 'COLLECTIVE', 'WORKSHOP', 'COUNCIL'] as View[]).map(v => <button key={v} aria-current={view === v ? 'page' : undefined} onClick={() => { setView(v); setMember(null); setPathway(''); }}>{v}</button>)}</nav>
      <div className="product-header-tools"><ThemeControl /><span className="product-connection" data-testid="connection-state" data-state={backend.connection} data-connected={backend.connection === 'connected'}>{CONNECTION_LABEL[backend.connection] ?? 'Connecting…'}</span></div>
    </header>
    <div className="product-layout">
      <aside className="product-projects" aria-label="Projects">
        <div className="project-index">
        <button className="new-conversation" disabled={Boolean(busy)}
          onClick={beginNewIdea}>
          <Plus size={15} /> Start a new idea
        </button>
        <div className="projects-heading">
          <h2>PROJECTS</h2>
          <button className="disclosure" aria-expanded={expanded}
            aria-label={expanded ? 'Hide project contents' : 'Show project contents'}
            onClick={() => setExpanded(open => !open)}>{expanded ? '⌄' : '›'}</button>
        </div>
        {!projects.length && <p>Your first project starts with a conversation.</p>}
        {[...projects].sort((a, b) => Number(b.id === projectId) - Number(a.id === projectId)).map(p => <div key={p.id} className={`project-entry${p.id === projectId ? ' current-project' : ''}`}>
          {p.id === projectId && <span className="current-project-label">CURRENT PROJECT</span>}
          <button title={`${p.name} · ${marks[p.status] || marks.idle}`} disabled={Boolean(busy)} aria-current={p.id === projectId ? 'true' : undefined} onClick={() => setProjectId(p.id)}>
            <span className="project-status" data-status={p.status} aria-label={marks[p.status] || marks.idle} /><b>{p.name}</b><ChevronRight className="project-arrow" size={14} />
          </button>
          {expanded && p.id === projectId && <ul className="project-paths" aria-label={`Inside ${p.name}`}>
            {PATHWAYS.map((path, index) => { const Icon = pathwayIcons[index]; return <li key={path.id}>
              <button aria-current={view === 'WORKSHOP' && pathway === path.id ? 'location' : undefined} onClick={() => { setView('WORKSHOP'); setFocused(path.id); }}>
                <Icon size={15} /><span>{t(path.key, path.label)}</span><small>{path.count(p)}</small>
              </button>
            </li>; })}
          </ul>}
        </div>)}
        {Boolean(drafts.length) && <div className="project-ideas">
          <h3>IDEAS <span>{drafts.length}</span></h3>
          {drafts.map(d => <button key={d.session} title={d.name || 'Untitled idea'} disabled={Boolean(busy)}
            aria-current={!projectId && session === d.session ? 'true' : undefined}
            onClick={() => { setProjectId(''); setSession(d.session); setView('VERDELL'); }}>
            <b>{d.name || 'Untitled idea'}</b>
            <small>{d.unproposed ? 'Just started' : `${d.references} references`}</small>
          </button>)}
        </div>}
        </div>
        <div className="project-footer">
        <button className="product-settings" aria-label="Settings" onClick={() => setSettings(true)}><Settings size={18} /><span>Settings</span></button></div>
      </aside>
      <main className="product-center" onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); if (!busy) { const dropped = Array.from(e.dataTransfer.files); if (projectId) attachments.addFiles(dropped); else setFiles(f => [...f, ...dropped]); setView('VERDELL'); } }}>
        <div className="workspace-heading"><span title={current?.name || proposal?.name || 'Your studio'}>{current?.name || proposal?.name || 'Your studio'}</span><span className="workspace-destination">{view === 'WORKSHOP' && pathway ? PATHWAYS.find(p => p.id === pathway)?.label || t(PATHWAYS.find(p => p.id === pathway)?.key || '') : view}</span>{kept !== 'idle' && <span className="workspace-kept" role="status" data-state={kept}
          aria-label={kept === 'saving' ? 'Saving your work' : 'Your work is saved'}>{kept === 'saving' ? 'Saving…' : 'Saved'}</span>}{current && <button className="heading-action" title="What this project knows: the same memory in the Collective and LAB" onClick={() => setMemory(m => m ? '' : 'brain')}>Project memory</button>}{current && view === 'VERDELL' && messages.length > 0 && !working && <button className="heading-action" title="Archive this session for the whole project; what mattered goes to Project memory" onClick={() => void act(async () => { await verdellApi.projectCloseSession(current.id); setMessages([]); })}>Fresh start</button>}{current && onMove && <button className="heading-action" title="Build, run and prove this project's code in LAB: the same project, memory and history" onClick={() => void openInLab()}>Open in LAB <ArrowUpRight size={13} /></button>}<button aria-label="Open command palette" title="Command palette · Ctrl/⌘ K" onClick={() => setPalette(true)}><Search size={14} /><kbd>⌘ K</kbd></button></div>
        {error && <div role="alert" className="product-error">{error}<button aria-label="Dismiss error" onClick={() => setError('')}><X size={16} /></button></div>}
        {view === 'VERDELL' && <>
          <ConversationView showHeader={false} scrollToLatest={!proposal} messages={messages} onOpenViewer={() => undefined}>
            {!messages.length && !proposal && <div className="studio-welcome"><span className="eyebrow">A PLACE TO BEGIN</span><h1>What’s on<br /><em>your mind?</em></h1><p>A seed of an idea. A world you want to build.<br />Something you can’t quite put into words yet.</p><span className="studio-invitation">Describe it below — a sentence is enough. I’ll research it, look for references, find a direction, and propose a Collective and a first move. It becomes your project when you approve it.</span><span className="studio-reassurance">Everything here is kept as you go — there is nothing to save.</span></div>}
            {crystallizing && <ResearchProgress run={crystallizing} onStop={() => void stopResearch()} />}
            {proposal && <ProposalCard proposal={proposal} session={session} busy={Boolean(busy) || rerollBusy}
              researching={Boolean(crystallizing)}
              onApprove={() => void approve()} onReroll={(direction) => void reroll(direction)} onDefer={() => void defer()}
              onKeep={a => void reference(a.id, a.kept ? 'release' : 'keep')}
              onRemove={a => void reference(a.id, 'remove')}
              onAdd={file => void contribute(file)} />}
            {current?.concept && current.concept.status !== 'established' &&
              <ConceptCard concept={current.concept} projectId={current.id} busy={Boolean(busy)}
                onDecide={(action, extra) => void decideConcept(action, extra)} />}
          </ConversationView>
          {projectId && <AttachTray items={attachments.items} onRemove={attachments.remove} />}
          {files.length > 0 && <div className="attached-files">{files.map((f, i) => <span key={`${f.name}-${i}`}>{f.name}<button aria-label={`Remove ${f.name}`} onClick={() => setFiles(items => items.filter((_, n) => n !== i))}>×</button></span>)}</div>}
          {ideaReady === session && <p role="status" className="studio-new-idea">
            <b>New idea started.</b> This one is separate from the last — describe it below.
          </p>}
          {working && <div role="status" className="product-working">
            <span>● Verdell is working{working.activity ? ` · ${working.activity}` : ''}</span>
            <small>Send a message to add guidance.</small>
            {working.work_id && <button onClick={() => void stopWorking()}>Stop</button>}
          </div>}
          <div onPaste={e => { const pasted = Array.from(e.clipboardData.files || []); if (projectId && pasted.length) { e.preventDefault(); attachments.addFiles(pasted); } }}>
            <Composer key={session} simple focusSignal={ideaReady} disabled={Boolean(busy) || attachments.uploading} onSendMessage={text => void send(text)} onOpenFileModal={() => fileInput.current?.click()} />
          </div>
          {projectId && <div className="collective-attach"><AttachControls projectId={projectId} onFiles={attachments.addFiles} onPick={attachments.addMaterial} onError={fail} /></div>}
        </>}
        {view === 'COLLECTIVE' && (member ? <>
          <button className="back" onClick={() => setMember(null)}>← Meet the Collective</button>
          <ConversationView showHeader={false} messages={memberMessages} activeConversationTitle={member.name} onOpenViewer={() => undefined} />
          {memberWorking && <div role="status" className="product-working"><span>● {member.name} is working</span></div>}
          <Composer simple disabled={Boolean(busy) || memberWorking} targetName={member.name} onSendMessage={text => void sendMember(text)} />
        </> : <div className="product-page"><span className="eyebrow">YOUR COLLECTIVE</span><h1>People for the purpose.</h1><p>Distinct perspectives, working toward the same objective.</p>
          {!current?.collective.length && <p>Describe your objective to Verdell to meet your proposed collaborators.</p>}
          <div className="product-members">{current?.collective.map((m, i) => <article key={m.id}>
            <div className={`member-avatar avatar-${i % 4}`} aria-hidden="true">{m.name.slice(0, 1)}</div><h2>{m.name}</h2><b>{m.role}</b>
            {m.crafts?.map(c => <small key={c.id} className="member-craft">{c.name}{c.when ? ` · ${c.when}` : ''}</small>)}
            <p>{m.specialty}</p><p>{m.personality}</p>
            <small>{marks[m.status || 'queued']}{m.activity && !marks[m.status || 'queued'].toLowerCase().endsWith(m.activity.toLowerCase()) ? ` · ${m.activity}` : ''}</small><button onClick={() => void openMember(m)}>Talk to {m.name}</button>
            {/* A member's model belongs with the member, not in a settings
                console. Closed by default: most people never change it. */}
            <details className="member-model" onToggle={event => {
              if ((event.currentTarget as HTMLDetailsElement).open) {
                void loadMemberRoute(m.id);
                void loadModels(backend.agents.find((agent) => agent.id === m.id)?.provider?.id || '');
              }
            }}>
              <summary>Model</summary>
              <label className="member-craft-choice">Craft
                <select aria-label={`Craft backing ${m.name}`}
                  value={m.crafts?.find(c => c.how === 'assignment')?.id || ''}
                  onChange={e => void act(() => verdellApi.setMemberCraft(m.id, e.target.value, current?.id || ''))}>
                  <option value="">None</option>
                  <option value="godot_2d_gameplay_engineer">Godot 2D Gameplay Engineer</option>
                </select>
              </label>
              <MemberModel
                member={{ id: m.id, name: m.name }}
                providers={backend.providers}
                configured={(() => {
                  const agent = backend.agents.find(a => a.id === m.id);
                  const account = agent?.provider?.id || '';
                  return account ? { account, model: agent?.model || '' } : null;
                })()}
                effective={memberRoutes[m.id] || null}
                projectName={current?.name}
                modelsFor={account => models[account] || []}
                modelCatalogFor={account => models[account] || []}
                modelStatusFor={account => modelStatuses[account] || 'idle'}
                onNeedModels={(account) => void loadModels(account)}
                onChoose={(account, model) => setMemberModel(m.id, account, model)}
              />
            </details>
          </article>)}</div>
        </div>)}
        {view === 'WORKSHOP' && <div className="product-page" data-focused={focused || undefined}><span className="eyebrow">CURRENT OBJECTIVE</span>
          {current?.concept && current.concept.status !== 'established' &&
            <ConceptCard concept={current.concept} projectId={current.id} busy={Boolean(busy)}
              onDecide={(action, extra) => void decideConcept(action, extra)} />}
          {current?.current_objective ? <>
            <h1>{current.current_objective.title}</h1>
            <p>{current.current_objective.intent}</p>
            {current.current_objective.status === 'active' && <div className="objective-drive">
              <span>{current.current_objective.handed_over ? 'The Collective is carrying this forward.' : 'You are steering. Start pieces when you are ready.'}</span>
              <button onClick={() => void act(() => verdellApi.handOver(current.id, !current.current_objective!.handed_over))}>
                {current.current_objective.handed_over ? 'Take the wheel back' : 'Let the Collective take it from here'}
              </button>
            </div>}
            {Boolean(current.current_objective.completion_criteria?.length) && <>
              <h2>Done when</h2>
              <ul className="product-criteria">{current.current_objective.completion_criteria.map(item => <li key={item}>{item}</li>)}</ul>
            </>}
          </> : current?.concept && current.concept.status !== 'established' ? null : <>
            <h1>What will we make?</h1>
            <p>{current?.planning?.status === 'failed'
              ? 'Planning is unavailable just now. The project is still here.'
              : (current?.objective || 'Approve a proposal and the work will take shape here.')}</p>
          </>}
          <h2>Workbench</h2><div className="product-workbench">{current?.workbench.length ? current.workbench.map(w => <details key={w.id} open={w.status === 'active' || undefined}>
            <summary><b>{w.title}</b><span>{marks[w.status] || w.status}</span><small>{w.owner || w.collaborators.map(id => current.collective.find(m => m.id === id)?.name).filter(Boolean).join(' + ')}</small></summary>
            <p>{w.description}</p>
            {Boolean(w.depends_on?.length) && <p className="product-deps">After {w.depends_on!.map(d => d.title).join(', ')}</p>}
            {w.activity && <p className="product-activity">● {w.activity}</p>}
            {w.result ? <pre>{w.result}</pre> : w.artifact_expectation && <p className="product-expectation">Makes: {w.artifact_expectation}</p>}
            {fileCards(current.files.filter(f => w.file_ids.includes(f.id)))}
            <div className="piece-actions">
              {w.can_run && <button onClick={() => void runPiece(w)}>{w.status === 'queued' ? `Start${w.owner ? ` with ${w.owner}` : ''}` : 'Try again'}</button>}
              {w.work_id && <button onClick={() => void act(() => verdellApi.stopWork(w.work_id!))}>Stop</button>}
              {w.status === 'complete' && <button onClick={() => { setMember(null); setView('VERDELL'); }}>Talk about it</button>}
            </div>
          </details>) : <p>No work pieces yet.</p>}</div>
          {Boolean(current?.gameplay?.length) && <section id="workshop-gameplay" aria-labelledby="gameplay-heading">
            <h2 id="gameplay-heading">Playable</h2>
            {current!.gameplay!.map(g => <article key={g.id} className="gameplay-work">
              <header><b>{g.title}</b><small>{g.member ? `${g.member} · ` : ''}{g.specialist}</small>
                <span>{g.status === 'handed_off' ? 'Ready to play' : g.status === 'blocked' ? 'Blocked'
                  : g.status === 'awaiting_craft' ? 'Waiting on another craft' : g.status === 'abandoned' ? 'Set aside'
                  : 'In progress'}</span></header>
              {g.intent && <p className="gameplay-intent">“{g.intent}”</p>}
              {fileCards(current!.files.filter(f => g.evidence.includes(f.id)))}
              <p className="gameplay-tests">{g.tests.pass} holding · {g.tests.fail} failing · {g.tests.judge} to judge by playing
                · {g.tests.rendered} of {g.tests.runs} test runs captured from the running game</p>
              {Boolean(g.failing.length) && <p className="gameplay-failing">Not yet: {g.failing.join(', ')}</p>}
              {g.visual?.verdict && <p className="gameplay-looking" data-verdict={g.visual.verdict}>
                {g.visual.verdict === 'passed' ? 'Looked at the frames: everything reads.'
                  : g.visual.verdict === 'failed' ? `Looked at the frames: ${g.visual.failed.join(' ')}`
                  : `Looked at the frames; unsure: ${g.visual.uncertain.join(' ')}`}</p>}
              {g.cross_handoffs?.map(c => <p key={c.issue} className="gameplay-cross">
                <b>{c.outcome || c.issue}</b>
                <small>{c.owner ? `${c.craft} · ${c.owner} · ${c.status === 'queued' ? 'queued in the Workbench'
                  : c.status}` : `${c.craft} · ${c.pending || 'waiting'}`}</small>
              </p>)}
              {Boolean(Object.keys(g.accepted).length) && <dl className="gameplay-accepted">{Object.entries(g.accepted).slice(0, 8).map(([k, v]) =>
                <div key={k}><dt>{k.split('.').pop()!.replace(/_/g, ' ')}</dt><dd>{String(v)}</dd></div>)}</dl>}
            </article>)}
          </section>}
          <section id="workshop-artifacts" className={focused === 'artifacts' ? 'focused' : undefined}>
          {current?.proposition && <div className="workshop-proposition"><span className="eyebrow">THE IDEA WE APPROVED</span>
            <p>{current.proposition}</p>{current.brief && <small>From your words: “{current.brief}”</small>}</div>}
          {Boolean(current?.artifacts?.length) && <Constellation
            artifacts={current!.artifacts!} relationship={current!.relationship}
            aesthetic={current!.aesthetic} constraints={current!.constraints}
            busy={Boolean(busy)} settled
            picture={a => (a.file_id ? verdellApi.libraryContentUrl(current!.id, a.file_id) : '')} />}
          {!current?.artifacts?.length && <><h2>{t('prime.plural')}</h2><p>The references that shape this project will gather here.</p></>}
          </section>
          <section id="workshop-canon" className={focused === 'canon' ? 'focused' : undefined}>
            <h2>{t('canon')}</h2>
            <p>What has been decided for this project, and holds until you change it.</p>
            <dl className="product-canon">{(current?.canon || []).map(entry => <div key={entry.id}>
              <dt>{entry.title}<small>{entry.category}</small></dt>
              <dd>{entry.content.length > 600 ? `${entry.content.slice(0, 600)}…` : entry.content}</dd>
            </div>)}</dl>
            {!current?.canon?.length && <p>No decisions filed yet.</p>}
          </section>
          {current && <section id="workshop-production" aria-labelledby="production-heading">
            <h2 id="production-heading">Production</h2>
            <p>Godot is where the game is built.</p>
            <div className="production-grid">
              <div>
                <h3>Godot</h3>
                <form onSubmit={e => { e.preventDefault(); if (!godotPath.trim()) return; void act(() => verdellApi.setProduction(current.id, { godot_project_path: godotPath.trim() })).then(() => loadProduction()); }}>
                  <input aria-label="Godot project folder" placeholder="/path/to/godot/project" value={godotPath} onChange={e => setGodotPath(e.target.value)} />
                  <button disabled={Boolean(busy) || !godotPath.trim() || godotPath.trim() === production?.godot.project_path}>Use this project</button>
                </form>
                {production?.godot.project_path && <p className="godot-status">
                  {production.godot.editor_open ? (production.godot.opened_by_verdell ? `Editor open${production.godot.display === 'studio' ? ' off-screen' : ''}` : 'An editor is open') : 'Editor closed'}
                  {' · '}{production.godot.mcp === 'connected' ? `tools connected (${production.godot.mcp_tools})` : `tools ${production.godot.mcp}`}
                  {production.godot.editor_open && production.godot.opened_by_verdell
                    ? <button disabled={Boolean(busy)} onClick={() => void act(() => verdellApi.godotEditor(current.id, 'close')).then(() => loadProduction())}>Close editor</button>
                    : !production.godot.editor_open && <button disabled={Boolean(busy)} onClick={() => void act(() => verdellApi.godotEditor(current.id, 'open')).then(() => loadProduction())}>Open editor</button>}
                </p>}
              </div>
            </div>
          </section>}
          <section id="workshop-deliverables" className={focused === 'deliverables' ? 'focused' : undefined}>
          <h2>Deliverables</h2>{current?.deliverables.length ? fileCards(current.deliverables) : <p>Finished output will appear here as the Collective completes its work.</p>}
          </section>
          {current && <section id="workshop-schedules"><h2>Scheduled</h2>
            <ScheduleList schedules={current.schedules || []} busy={Boolean(busy)} onChange={action => void act(action)} />
          </section>}
          {!current && <section id="workshop-studio"><h2>Studio work</h2>
            <p>Work that belongs to no project: research, reports, scheduled checks.</p>
            {studio?.files.length ? fileCards(studio.files) : <p>Nothing made outside a project yet.</p>}
            <h2>Scheduled</h2>
            <ScheduleList schedules={studio?.schedules || []} busy={Boolean(busy)} onChange={action => void act(action)} />
          </section>}
          <section id="workshop-library" className={focused === 'library' ? 'focused' : undefined}>
            <h2>Library</h2>
            <p>Everything gathered for this project: what you brought, what was found, what was made.</p>
            {current?.files.length ? fileCards(current.files) : <p>Nothing filed yet.</p>}
          </section>
        </div>}
        {view === 'COUNCIL' && <CouncilThread councils={current?.councils || []} members={current?.collective || []}
          blocked={!current ? t('council.no_project') : current.collective.length < 2 ? 'Approve a Collective first so its members can deliberate.' : ''}
          onSend={async text => { setError(''); try { await council(text); } catch (e) { fail(e); throw e; } finally { setBusy(''); } }} />}
        {palette && <CommandPalette commands={commands()} onClose={() => setPalette(false)} />}
        {busy && <div role="status" className="product-busy">● {busy}</div>}
        {/* Read the chosen files before clearing the input: the state updater runs
            after this handler returns, when the input has already been reset. */}
        <input ref={fileInput} type="file" multiple hidden onChange={e => { const picked = Array.from(e.target.files || []); e.target.value = ''; if (projectId) attachments.addFiles(picked); else setFiles(f => [...f, ...picked]); }} />
      </main>
      <aside className="product-awareness" aria-label="Current activity">{focus && <section className="awareness-focus"><FocusStrip focus={focus} /></section>}<section className="awareness-active"><h2>ACTIVE</h2>
        {activeRows.length ? activeRows.map((a, i) => <div className="active-row" key={a.id || i}>
          <p><b>● {a.name}</b><span>{a.detail}</span>{Boolean(a.helpers) && <small>{a.helpers} helper{a.helpers === 1 ? '' : 's'}</small>}</p>
          {a.id && a.live && a.kind !== 'conversation' && <div className="active-controls">
            <button aria-label={`Guide ${a.name}`} onClick={() => { setGuiding(guiding === a.id ? '' : a.id!); setGuideText(''); }}>Guide</button>
            <button aria-label={`Stop ${a.name}`} onClick={() => void act(() => verdellApi.stopWork(a.id!))}>Stop</button>
          </div>}
          {guiding === a.id && <form className="active-guide" onSubmit={e => { e.preventDefault(); const text = guideText.trim(); if (!text) return; setGuiding(''); void act(() => verdellApi.guideWork(a.id!, text)); }}>
            <input autoFocus aria-label={`Guidance for ${a.name}`} value={guideText} onChange={e => setGuideText(e.target.value)} placeholder="Add guidance…" />
            <button disabled={!guideText.trim()}>Send</button>
          </form>}
        </div>) : <p>{busy || 'Ready when you are.'}</p>}
      </section><section className="awareness-attention" data-attention={Boolean(asksYou.length)}><h2>NEEDS YOU <span>{asksYou.length || ''}</span></h2>
        {asksYou.length ? asksYou.map(n => <div className="attention-card" key={n.id}><details><summary>{n.title}</summary><p>{n.detail}</p></details><button onClick={() => {
          if (n.kind === 'proposal') {
            setView('VERDELL'); setAttention(null);
            window.requestAnimationFrame(() => document.querySelector('.product-proposal')?.scrollIntoView({ block: 'start' }));
            return;
          }
          setAttention(n); setAnswer('');
        }}>Review <ArrowUpRight size={13} /></button></div>) : <p>Nothing right now.{activeRows.length ? ' Verdell is continuing autonomously.' : ''}</p>}
      </section>
      {/* Work that stopped for a reason nobody is waiting on. It has to be
          visible — six invisible blockers is what made the Saltmarsh run
          impossible to investigate — but it is not a request, and putting it
          under NEEDS YOU made the user the project manager the moment autonomy
          started. */}
      {Boolean(stopped.length) && <section className="awareness-stopped"><h2>STOPPED <span>{stopped.length}</span></h2>
        {stopped.map(n => <div className="attention-card" key={n.id}><details><summary>{n.title}</summary><p>{n.detail}</p></details><button onClick={() => { setAttention(n); setAnswer(''); }}>Review <ArrowUpRight size={13} /></button></div>)}
      </section>}
      <section className="awareness-recent"><h2>RECENT</h2>{recentRows.length ? recentRows.slice().reverse().slice(0, 8).map((r, i) => <details key={r.id || i}><summary title={r.title}><span className="recent-title">{r.title}</span></summary>{r.summary && <p>{r.summary}</p>}</details>) : <p>Meaningful outcomes will appear here.</p>}
        {Boolean(recentRows.length) && <button onClick={() => setView('WORKSHOP')}>View in Workshop</button>}
      </section></aside>
    </div>
    {attention && <div className="product-overlay"><section role="dialog" aria-modal="true" aria-label={attention.title}><button className="close" onClick={() => setAttention(null)} aria-label="Close decision"><X /></button><h2>{attention.title}</h2>{attention.kind === 'canon' ? <pre>{attention.detail}</pre> : <p>{attention.detail}</p>}
      {attention.kind !== 'completion' && attention.kind !== 'canon' && <><button onClick={() => { setAttention(null); setView('WORKSHOP'); }}>Review supporting work</button>{attentionCouncil?.recommendation && <details><summary>Collective recommendation</summary><p>{attentionCouncil.recommendation}</p></details>}</>}
      {attention.kind === 'completion' ? <><div>{current?.recent.map((r, i) => <details key={i}><summary>{r.title}</summary><pre>{r.summary}</pre></details>)}</div><button onClick={() => { setAttention(null); setView('WORKSHOP'); }}>Review deliverables</button><button disabled={Boolean(busy)} onClick={() => void decide('confirm')}>Confirm completion</button><button onClick={() => { setAttention(null); setView('VERDELL'); }}>Continue with a new objective</button></>
        : attention.kind === 'canon' ? <><button disabled={Boolean(busy)} onClick={() => void decide('accept')}>Accept as {t('canon')}</button><button disabled={Boolean(busy)} onClick={() => void decide('reject')}>Do not accept</button></>
        : attention.options?.length ? <div className="attention-options">{attention.options.map(option => <button key={option} disabled={Boolean(busy)} onClick={() => void decide(option)}>{OPTION_LABEL[option] || option}</button>)}</div>
        : attention.kind === 'decision' ? <><button disabled={Boolean(busy)} onClick={() => void decide('approve')}>Approve</button><button disabled={Boolean(busy)} onClick={() => void decide('reject')}>Reject</button></>
        : <><textarea aria-label="Your decision" value={answer} onChange={e => setAnswer(e.target.value)} /><button disabled={Boolean(busy) || !answer.trim()} onClick={() => void decide(answer)}>Continue with this direction</button></>}
    </section></div>}
    {preview && <div className="product-overlay"><section role="dialog" aria-modal="true" aria-label={preview.name}><button className="close" onClick={() => setPreview(null)} aria-label="Close preview"><X /></button><h2>{preview.name}</h2>
      {preview.made_by && <p className="preview-provenance">Made by {preview.made_by}{preview.directed_by ? `, directed by ${preview.directed_by}` : ''}{preview.made_with ? ` · ${preview.made_with}` : ''}{preview.version && preview.version !== 'only version' ? ` · ${preview.version}` : ''}</p>}
      <div className={compared ? 'preview-compare' : undefined}>
        {preview.kind === 'image' ? <img alt={preview.name} src={fileUrl(preview.id)} /> : preview.kind === 'video' ? <video controls src={fileUrl(preview.id)} /> : preview.kind === 'audio' ? <audio controls src={fileUrl(preview.id)} /> : <pre>{previewText || 'Loading…'}</pre>}
        {compared && <figure>{compared.media_type.startsWith('image/') ? <img alt={compared.title} src={fileUrl(compared.artifact_id)} /> : compared.media_type.startsWith('video/') ? <video controls src={fileUrl(compared.artifact_id)} /> : <p>{compared.title}</p>}<figcaption>Version {compared.version}: {compared.title}</figcaption></figure>}
      </div>
      {versions.length > 1 && <div className="preview-versions" aria-label="Versions">
        <h3>Versions</h3>
        <ol>{versions.map(v => <li key={v.artifact_id} data-current={v.artifact_id === preview.id || undefined}>
          <button disabled={v.artifact_id === preview.id} aria-pressed={v.artifact_id === compareId} onClick={() => setCompareId(id => id === v.artifact_id ? '' : v.artifact_id)}>
            {v.media_type.startsWith('image/') && <img alt="" src={fileUrl(v.artifact_id)} />}
            <span>Version {v.version}{v.status === 'accepted' ? ' · accepted' : ''}</span>
            <small>{v.how.production ? `${String(v.how.production).replace('.', ' ')}` : v.made_by}{v.how.seed ? ` · seed ${v.how.seed}` : ''}</small>
          </button>
        </li>)}</ol>
        {compared && <button onClick={() => { const file = allFiles.find(f => f.id === compared.artifact_id); if (file) { setPreview(file); } }}>Open version {compared.version}</button>}
      </div>}
      {allFiles.some(f => f.companion_of === preview.id) && <p className="preview-companions">With: {allFiles.filter(f => f.companion_of === preview.id).map(f => <button key={f.id} onClick={() => setPreview(f)}>{f.name}</button>)}</p>}
      {preview.source === 'made' && <div className="preview-review">
        <textarea aria-label="Note for the maker" placeholder="What should change? (for a revision)" value={reviewNote} onChange={e => setReviewNote(e.target.value)} />
        <div>
          <button disabled={preview.status === 'accepted'} onClick={() => void act(() => verdellApi.reviewArtifact(preview.id, 'accept', reviewNote)).then(() => { setPreview(null); setReviewNote(''); })}>Accept</button>
          <button disabled={!reviewNote.trim()} onClick={() => void act(() => verdellApi.reviewArtifact(preview.id, 'revise', reviewNote)).then(() => { setPreview(null); setReviewNote(''); })}>Ask for a revision</button>
          <button onClick={() => void act(() => verdellApi.reviewArtifact(preview.id, 'reject', reviewNote)).then(() => { setPreview(null); setReviewNote(''); })}>Reject</button>
          {current && <button onClick={() => void act(() => verdellApi.markArtifact(preview.id, 'prime'))}>Keep as {t('prime')}</button>}
          {current && preview.kind === 'doc' && <button onClick={() => void act(() => verdellApi.addProjectCanon(current.id, { title: preview.name, source_artifact_id: preview.id }))}>Make this {t('canon')}</button>}
        </div>
      </div>}
      <a href={verdellApi.libraryContentUrl(current?.id || 'studio', preview.id)} download={preview.name}>Download</a>
    </section></div>}
    {memory && current && <div className="product-overlay" onClick={() => setMemory('')}><section className="memory-dialog" role="dialog" aria-modal="true" aria-label="Project memory" onClick={e => e.stopPropagation()}>
      <button className="close" aria-label="Close project memory" onClick={() => setMemory('')}><X /></button>
      <div className="memory-tabs" role="tablist">
        <button role="tab" aria-selected={memory === 'brain'} onClick={() => setMemory('brain')}>What it knows</button>
        <button role="tab" aria-selected={memory === 'remember'} onClick={() => setMemory('remember')}>Remember</button></div>
      <div className="lab-shell lab-embed">
        {memory === 'brain'
          ? <BrainView projectId={current.id} inLab={false} onError={fail} onChanged={() => void refresh()} />
          : <RememberView projectId={current.id} onError={fail} onChanged={() => void refresh()} />}
      </div>
    </section></div>}
    {toLab && current && <div className="product-overlay"><section className="memory-dialog" role="dialog" aria-modal="true" aria-label="Open in LAB">
      <button className="close" aria-label="Close" onClick={() => setToLab(null)}><X /></button>
      <span className="eyebrow">OPEN IN LAB</span>
      <h2>Where does {current.name}'s code live?</h2>
      <p>LAB builds, runs and proves it there. It stays one project: the same memory, {t('canon')} and conversation.</p>
      {toLab.folders.map(f => <button key={f.folder} className="lab-folder-choice" disabled={toLab.busy} onClick={() => void attachFolder(f.folder)}>
        <b>{f.why}</b><small>{f.folder}</small></button>)}
      <form onSubmit={e => { e.preventDefault(); void attachFolder(toLab.path); }}>
        <input aria-label="Project folder" value={toLab.path} onChange={e => setToLab({ ...toLab, path: e.target.value })} placeholder="/home/you/Projects/its-code" />
        <button disabled={toLab.busy || !toLab.path.trim()}>Open in LAB</button></form>
    </section></div>}
    {settings && <div className="product-overlay"><section className="settings-dialog" role="dialog" aria-modal="true" aria-label="Settings"><button className="close" aria-label="Close settings" onClick={() => setSettings(false)}><X /></button>
      <StudioBoundary label="Settings">
      <SettingsView canonicalPalette providers={backend.providers} agents={backend.agents} planningAgent={backend.planningAgent} maxOutputTokens={backend.maxOutputTokens} executiveBackend={backend.executiveBackend} claudeStatus={backend.claudeStatus} codexStatus={backend.codexStatus} error={error}
        routes={routes} effective={effective} projectEffective={projectEffective}
        project={current ? { id: current.id, name: current.name } : null}
        integrations={integrations}
        modelsFor={account => models[account] || []}
        modelCatalogFor={account => models[account] || []}
        modelStatusFor={account => modelStatuses[account] || 'idle'}
        onNeedModels={(account) => void loadModels(account)}
        onSetRoute={(scope, scopeId, role, body) =>
          saveSettings(() => verdellApi.setRoute(scope, scopeId, role, body))}
        onClearRoute={(scope, scopeId, role) =>
          saveSettings(() => verdellApi.clearRoute(scope, scopeId, role))}
        onUpdateProvider={(id, patch) => saveSettings(() => verdellApi.updateProvider(id, patch))}
        onPutIntegrationCredential={(id, secret) =>
          saveSettings(() => verdellApi.putIntegrationCredential(id, secret))}
        onClearIntegrationCredential={id =>
          saveSettings(() => verdellApi.deleteIntegrationCredential(id))}
        settings={autonomySettings} onUpdateSettings={next => { setAutonomySettings(next); void saveSettings(() => verdellApi.putAutonomy(next.globalProfile, { ...next, spending_limits: next.spendingLimits })); }}
        onCreateProvider={input => saveSettings(() => verdellApi.createProvider(input))}
        onPutCredential={(id, secret) => saveSettings(() => verdellApi.putProviderCredential(id, secret))}
        onDeleteCredential={id => saveSettings(() => verdellApi.deleteProviderCredential(id))}
        onDeleteProvider={id => saveSettings(() => verdellApi.deleteProvider(id))}
        onSetExecutiveBackend={(executive_backend) => saveSettings(() => verdellApi.patchSettings({ orchestration: { executive_backend } }))} />
      <StudioControls agents={backend.agents} schedules={studio?.schedules || []} onScheduleChange={action => void act(action)} onError={fail} />
      </StudioBoundary>
    </section></div>}
  </div>;
}
